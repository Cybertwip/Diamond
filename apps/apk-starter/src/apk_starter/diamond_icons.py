# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read launcher artwork without running a package or unpacking it on the card."""
from functools import lru_cache
from io import BytesIO
import os
from pathlib import Path
import stat
import struct
import zipfile
import zlib

from .icons import MAX_ICON, MAX_ICON_EDGE, png_size

# Power Engine uses the same PNG limits for the cover and the Linux player.
VIRTUA_ICON_BYTES = 4 * 1024 * 1024
VIRTUA_ICON_EDGE = 2048


def player_icon(program: Path) -> bytes | None:
    """Read only the first, stored icon of a self-contained Power Engine ELF."""
    try:
        fd = os.open(program, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or not 128 <= info.st_size <= 512 << 20:
                return None
            # Most programs have no archive. Avoid a ZIP scan or an unbounded
            # central directory allocation on every catalog refresh.
            file.seek(-22, os.SEEK_END)
            end = file.read(22)
            if (len(end) != 22 or end[:4] != b"PK\x05\x06" or end[20:] != b"\0\0"
                    or int.from_bytes(end[12:16], "little") > 4 << 20):
                return None
            with zipfile.ZipFile(file) as archive:
                first = next(iter(archive.infolist()), None)
                if (not first or first.filename != "icon.png" or first.compress_type != zipfile.ZIP_STORED
                        or first.file_size != first.compress_size or not 0 < first.file_size <= VIRTUA_ICON_BYTES):
                    return None
                data = archive.read(first)
                size = png_size(data)
                if size and all(0 < n <= VIRTUA_ICON_EDGE for n in size):
                    return data
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile):
        pass
    return None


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


def _rgba_png(width, height, rows):
    def chunk(name, payload):
        body = name + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
            chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b""))


def _resource_image(data: bytes) -> bytes | None:
    """Decode an ICO frame or RT_ICON without Pillow or an ICO pixbuf loader."""
    if png := _png(data):
        return png
    if len(data) < 12:
        return None
    header, = struct.unpack_from("<I", data)
    if header == 12:  # BITMAPCOREHEADER has three-byte palette entries.
        w, h, planes, bits = struct.unpack_from("<4H", data, 4)
        compression = colors = 0
    elif header in (40, 52, 56, 108, 124) and header <= len(data):
        w, h, planes, bits, compression, colors = struct.unpack_from("<iiHHI12xI", data, 4)
    else:
        return None
    # The DIB height includes the XOR color plane and the 1-bit AND mask.
    height = abs(h) // 2
    if (not 0 < w <= 256 or not 0 < height <= 256 or h % 2 or planes != 1 or
            bits not in (1, 4, 8, 16, 24, 32) or compression not in (0, 3, 6)):
        return None
    offset = header
    masks = ()
    if compression:  # BI_BITFIELDS / BI_ALPHABITFIELDS
        count = 4 if compression == 6 or header >= 56 else 3
        end = 40 + 4 * count
        if bits not in (16, 32) or len(data) < end or (header != 40 and header < end):
            return None
        masks = struct.unpack_from("<" + "I" * count, data, 40)
        offset = max(offset, end)
    elif bits == 16:
        masks = (0x7c00, 0x03e0, 0x001f)
    channels = []
    used = 0
    for i, mask in enumerate(masks):
        if i == 3 and not mask and compression != 6:
            break
        if not mask or mask >> bits or mask & used:
            return None
        shift = (mask & -mask).bit_length() - 1
        maximum = mask >> shift
        if maximum & (maximum + 1):
            return None
        channels.append((shift, maximum))
        used |= mask

    if bits <= 8:
        colors = colors or 1 << bits
        if colors > 1 << bits:
            return None
    entry_size = 3 if header == 12 else 4
    pixels = offset + colors * entry_size
    stride = ((w * bits + 31) // 32) * 4
    mask_start = pixels + height * stride
    mask_stride = ((w + 31) // 32) * 4
    has_mask = mask_start + height * mask_stride <= len(data)
    if mask_start > len(data) or (not has_mask and (bits != 32 or mask_start != len(data))):
        return None
    # Legacy 32-bit icons reserve the high byte and leave it zero. Only
    # prefer per-pixel alpha when the icon actually supplies some alpha.
    alpha = False
    if bits == 32 and not channels:
        alpha = any(data[pixels + 3:mask_start:4])
    palette = [data[i:i + 3][::-1] for i in range(offset, pixels, entry_size)] if bits <= 8 else []
    rows = bytearray()
    for y in range(height):
        row = height - 1 - y if h > 0 else y
        start = pixels + row * stride
        mask = mask_start + row * mask_stride
        rows.append(0)  # PNG filter None
        for x in range(w):
            pos = start + (x * bits // 8)
            a = 0 if has_mask and data[mask + x // 8] & (128 >> (x % 8)) else 255
            if bits <= 8:
                index = (data[pos] >> (8 - bits - x * bits % 8)) & ((1 << bits) - 1)
                if index >= len(palette):
                    return None
                rows.extend(palette[index])
            elif channels:
                value = int.from_bytes(data[pos:pos + bits // 8], "little")
                samples = [((value >> shift) & maximum) * 255 // maximum for shift, maximum in channels]
                rows.extend(samples[:3])
                if len(samples) == 4:
                    a = samples[3]
            else:
                rows.extend(data[pos:pos + 3][::-1])
                if alpha:
                    a = data[pos + 3]
            rows.append(a)
    return _rgba_png(w, height, rows)


def _best(entries):
    # Prefer the smallest native frame at or above the tile's displayed size.
    return sorted(entries, key=lambda item: (item[0] < 64, abs(item[0] - 64), -item[1]))


def _ico(data: bytes) -> bytes | None:
    if len(data) < 6 or len(data) > MAX_ICON or not data.startswith(b"\0\0\1\0"):
        return None
    count, = struct.unpack_from("<H", data, 4)
    table_end = 6 + count * 16
    if not 0 < count <= 128 or table_end > len(data):
        return None
    entries = []
    for i in range(count):
        width, _, _, _, _, bits, length, offset = struct.unpack_from("<BBBBHHII", data, 6 + i * 16)
        if offset >= table_end and 0 < length <= len(data) - offset:
            entries.append((width or 256, bits, offset, length))
    for _, _, offset, length in _best(entries):
        if image := _resource_image(data[offset:offset + length]):
            return image
    return None


def _pe_resources(stream):
    """Resolve PE32/PE32+ resource entries without mapping or executing the image."""
    def read(offset, length):
        stream.seek(offset)
        data = stream.read(length)
        if len(data) != length:
            raise ValueError("short PE resource")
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

    def data(leaf, limit):
        rva, size = struct.unpack("<II", resource(leaf, 8))
        return at(rva, size) if 0 < size <= limit else b""

    return directory(0x80000000), directory, data


def _version_title(blob):
    """Read VS_VERSION_INFO. Lengths are bytes except for UTF-16 text values."""
    def block(start, limit):
        size, count, kind = struct.unpack_from("<HHH", blob, start)
        end = start + size
        if size < 8 or end > limit or kind > 1:
            raise ValueError("invalid version block")
        pos = start + 6
        while pos + 2 <= end and blob[pos:pos + 2] != b"\0\0":
            pos += 2
        if pos + 2 > end:
            raise ValueError("unterminated version key")
        name = blob[start + 6:pos].decode("utf-16le")
        value = (pos + 5) & ~3
        after = value + count * (2 if kind else 1)
        if count and after > end:
            raise ValueError("truncated version value")
        return name, blob[value:after] if kind else b"", (after + 3) & ~3, end

    def children(parent):
        _, _, pos, end = parent
        while pos + 8 <= end:
            child = block(pos, end)
            yield child
            pos = (child[3] + 3) & ~3

    root = block(0, len(blob))
    if root[0] != "VS_VERSION_INFO":
        return None
    product = None
    for group in children(root):
        if group[0] != "StringFileInfo":
            continue
        for table in children(group):
            for key, raw, _, _ in children(table):
                if key not in ("FileDescription", "ProductName") or not raw:
                    continue
                try:
                    value = raw.decode("utf-16le").split("\0", 1)[0]
                except UnicodeDecodeError:
                    continue
                value = " ".join(value.split())
                if not value or not value.isprintable() or len(value) > 160:
                    continue
                if key == "FileDescription":
                    return value
                product = product or value
    return product


def _read_title(path):
    with open(path, "rb", opener=_open_exe) as stream:
        if stream.read(2) != b"MZ" or not (tree := _pe_resources(stream)):
            return None
        resources, directory, data = tree
        versions = directory(resources[16])  # RT_VERSION
        entry = versions[1] if 1 in versions else next(iter(versions.values()))
        for leaf in list(directory(entry).values())[:8]:
            try:
                if title := _version_title(data(leaf, 65536)):
                    return title
            except (ValueError, struct.error):
                continue
    return None


@lru_cache(maxsize=512)
def _cached_title(path, stamp):
    return _read_title(path)


def _open_exe(path, flags):
    return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)


def windows_title(path: Path) -> str | None:
    """A display name only. File selection and tile order still use the original path."""
    if path.suffix.lower() == ".exe":
        try:
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                # Tiny launch stubs can be rewritten in a single filesystem
                # clock tick without changing inode, timestamp or size.
                if info.st_size <= 16384:
                    return _read_title(path)
                stamp = info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size
                return _cached_title(path, stamp)
        except (OSError, ValueError, StopIteration, KeyError, struct.error):
            pass
    return None


def _pe(stream) -> bytes | None:
    if not (tree := _pe_resources(stream)):
        return None
    resources, directory, data = tree

    def payload(offset):
        return data(next(iter(directory(offset).values())), MAX_ICON)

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
