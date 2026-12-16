# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read launcher artwork without running a package or unpacking it on the card."""
from io import BytesIO
from pathlib import Path
import struct
import zipfile
import zlib

from .icons import MAX_ICON, MAX_ICON_EDGE, png_size


def _png(data):
    size = png_size(data)
    if size and 0 < size[0] <= MAX_ICON_EDGE and 0 < size[1] <= MAX_ICON_EDGE:
        return data
    return None


def android_icon(parts: list[Path]) -> bytes | None:
    from .apkinfo import read_icon
    from .errors import ApkError
    from .splits import MAX_PARTS, read_part

    if not parts:
        return None
    base = parts[0]
    if base.suffix.lower() == ".apk":
        if len(parts) > MAX_PARTS:
            return None
        if len(parts) > 1:
            try:
                base = next(p for p in parts if read_part(p)[1] is None)
            except (ApkError, StopIteration):
                return None
        return read_icon(base, [p for p in parts if p != base])
    try:
        with zipfile.ZipFile(base) as archive:
            files = {Path(item.filename).name.lower(): item for item in archive.infolist()}
            icon = files.get("icon.png")
            if icon and icon.file_size <= MAX_ICON:
                data = _png(archive.read(icon))
                if data:
                    return data
            # APKS archives commonly put the primary APK in splits/base-master.apk.
            # Never expand a full game bundle just to decorate its installer.
            inner = files.get("base.apk") or files.get("base-master.apk") or files.get("universal.apk")
            if inner and inner.file_size <= 8 * 1024 * 1024:
                return read_icon(BytesIO(archive.read(inner)), [])
    except (OSError, zipfile.BadZipFile, ValueError, RuntimeError, EOFError, zlib.error):
        pass
    return None


def _resource_image(data: bytes) -> bytes | None:
    png = _png(data)
    if png:
        return png
    if len(data) < 40:
        return None
    header, w, h, planes, bits = struct.unpack_from("<IiiHH", data)
    # Icon bitmaps contain both the color plane and a transparency mask.
    if (header not in (40, 108, 124) or not 0 < w <= 256 or h != w * 2 or planes != 1 or
            bits not in (1, 4, 8, 16, 24, 32)):
        return None
    ico = struct.pack("<HHHBBBBHHII", 0, 1, 1, w % 256, w % 256, 0, 0, planes, bits, len(data), 22) + data
    # The small tablet image may omit the optional GdkPixbuf ICO loader.
    try:
        from PIL import Image
        with Image.open(BytesIO(ico), formats=["ICO"]) as icon:
            out = BytesIO()
            icon.save(out, format="PNG")
            return out.getvalue()
    except (ImportError, OSError, ValueError, IndexError, struct.error):
        return ico


def _best(entries):
    # Prefer the smallest native frame at or above the tile's displayed size.
    return sorted(entries, key=lambda item: (item[0] < 64, abs(item[0] - 64), -item[1]))


def _ico(data: bytes) -> bytes | None:
    if not data.startswith(b"\0\0\1\0"):
        return None
    count, = struct.unpack_from("<H", data, 4)
    if not 0 < count <= 128:
        return None
    entries = []
    for i in range(count):
        width, _, _, _, _, bits, length, offset = struct.unpack_from("<BBBBHHII", data, 6 + i * 16)
        if offset + length <= len(data):
            entries.append((width or 256, bits, offset, length))
    for _, _, offset, length in _best(entries):
        if image := _resource_image(data[offset:offset + length]):
            return image
    return None


def _pe(stream) -> bytes | None:
    """Follow PE32/PE32+ resource RVAs to the main group and its RT_ICON."""
    def read(offset, length):
        stream.seek(offset)
        data = stream.read(length)
        if len(data) != length:
            raise ValueError("short icon resource")
        return data

    pe, = struct.unpack("<I", read(60, 4))
    header = read(pe, 24)
    if not header.startswith(b"PE\0\0"):
        return None
    count, optional = struct.unpack_from("<H12xH", header, 6)
    if not 0 < count <= 96 or not 120 <= optional <= 512:
        return None
    opts = read(pe + 24, optional)
    magic, = struct.unpack_from("<H", opts)
    if magic not in (0x10b, 0x20b):
        return None
    root, extent = struct.unpack_from("<II", opts, 112 if magic == 0x10b else 128)
    if not root or not extent:
        return None
    sections = read(pe + 24 + optional, count * 40)

    def at(rva, size):
        for i in range(count):
            start, length, file_offset = struct.unpack_from("<III", sections, i * 40 + 12)
            if start <= rva and rva + size <= start + length:
                return read(file_offset + rva - start, size)
        raise ValueError("resource outside section")

    def resource(offset, size):
        if offset + size > extent:
            raise ValueError("resource outside directory")
        return at(root + offset, size)

    def directory(offset):
        if not offset & 0x80000000:
            raise ValueError("expected resource directory")
        start = offset & 0x7fffffff
        n = min(sum(struct.unpack("<HH", resource(start + 12, 4))), 1024)
        return dict(struct.iter_unpack("<II", resource(start + 16, n * 8)))

    def payload(offset):
        # Only the first resource language is relevant to the app icon.
        leaf = next(iter(directory(offset).values()))
        rva, size = struct.unpack("<II", resource(leaf, 8))
        return at(rva, size) if 0 < size <= MAX_ICON else b""

    resources = directory(0x80000000)
    icons = directory(resources[3])
    if 14 in resources:
        group = payload(next(iter(directory(resources[14]).values())))
        if group.startswith(b"\0\0\1\0"):
            frames = []
            for i in range(min(struct.unpack_from("<H", group, 4)[0], 128)):
                width, bits, icon_id = struct.unpack_from("<B5xH4xH", group, 6 + 14 * i)
                if icon_id in icons:
                    frames.append((width or 256, bits, icon_id))
            for _, _, icon_id in _best(frames)[:4]:
                if image := _resource_image(payload(icons[icon_id])):
                    return image
    return _resource_image(payload(next(iter(icons.values()))))


def windows_icon(path: Path) -> bytes | None:
    """Use the executable's own icon, or matching artwork beside the EXE/MSI."""
    if path.suffix.lower() == ".exe":
        try:
            with path.open("rb") as stream:
                if stream.read(2) == b"MZ" and (image := _pe(stream)):
                    return image
        except (OSError, ValueError, StopIteration, KeyError, struct.error):
            pass
    for file in (path.with_suffix(".ico"), path.with_suffix(".png"),
                 path.with_name("icon.ico"), path.with_name("icon.png")):
        try:
            if not file.is_symlink() and file.is_file() and file.stat().st_size <= MAX_ICON:
                data = file.read_bytes()
                if image := _png(data) or _ico(data):
                    return image
        except (OSError, ValueError, struct.error):
            continue
    return None
