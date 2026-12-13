# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Replace a single verified file in a local copy of the J13 misc FAT16 volume."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import struct
import tempfile

import package


VOLUME_BYTES = package.BOARD["storage"]["observed_sizes_kib"]["actb"] * 1024
NAMES = {b"BOOT    IMG": "boot.img", b"BOOT_PICBIN": "boot_pic.bin"}


def _check_long_name(row, short, name):
    # The two stock names fit into one VFAT record. Alternatively mformat
    # encodes a lowercase spelling in the short entry without any VFAT row.
    if not row or row[0] == 0xe5 or row[11] != 15:
        return
    checksum = 0
    for byte in short:
        checksum = (((checksum & 1) << 7) + (checksum >> 1) + byte) & 0xff
    text = (row[1:11] + row[14:26] + row[28:32]).decode("utf-16-le")
    if row[0] != 0x41 or row[13] != checksum or text.split("\0", 1)[0].lower() != name:
        raise ValueError("unexpected J13 misc long name for " + name)


class _Volume:
    """Bound all cluster access by both the actual FAT and the data area."""

    def __init__(self, data: bytes | bytearray):
        if len(data) != VOLUME_BYTES or data[510:512] != b"\x55\xaa":
            raise ValueError("invalid J13 misc boot sector or image length")
        sector, spc, reserved, copies, entries, small, media, sectors = struct.unpack_from(
            "<HBHBHHBH", data, 11)
        total, = struct.unpack_from("<I", data, 32)
        if ((sector, spc, copies, entries, small, media, total) != (512, 4, 2, 512, 0, 0xf8, 98304)
                or not reserved or not sectors):
            raise ValueError("unexpected J13 misc FAT16 geometry")
        self.data = data
        self.cluster_bytes = sector * spc
        self.fat_start = reserved * sector
        self.fat_bytes = sectors * sector
        self.root = self.fat_start + copies * self.fat_bytes
        self.start = self.root + entries * 32
        if self.start >= len(data):
            raise ValueError("J13 misc FAT extends past the volume")
        # The factory BPB has no CHS and describes 202 more clusters than
        # the two 95-sector FATs can address. Leave the untracked tail intact.
        end = 2 + (len(data) - self.start) // self.cluster_bytes
        if end > self.fat_bytes // 2 and (reserved, sectors) != (2, 95):
            raise ValueError("undersized FAT for J13 misc volume")
        self.limit = min(end, self.fat_bytes // 2)
        fat = data[self.fat_start:self.fat_start + self.fat_bytes]
        if (self.limit < 4087 or fat[:4] != b"\xf8\xff\xff\xff"
                or fat != data[self.fat_start + self.fat_bytes:self.root]):
            raise ValueError("invalid or mismatched J13 FAT16 copies")
        self.table = list(struct.unpack_from(f"<{self.limit}H", fat))
        self.used = set()
        self.files = {}
        self._index()

    def _offset(self, cluster: int) -> int:
        return self.start + (cluster - 2) * self.cluster_bytes

    def _chain(self, first: int) -> list[int]:
        chain = []
        cluster = first
        while True:
            if cluster < 2 or cluster >= self.limit or cluster in self.used:
                raise ValueError("invalid or cross-linked J13 misc cluster chain")
            self.used.add(cluster)
            chain.append(cluster)
            cluster = self.table[cluster]
            if cluster >= 0xfff8:
                return chain

    def _index(self):
        # Claim all live files and subdirectories before changing anything.
        # A corrupt sibling must never be mistaken for free space.
        directories = [(self.root, self.start)]
        while directories:
            start, end = directories.pop()
            for pos in range(start, end, 32):
                row = self.data[pos:pos + 32]
                if row[0] == 0:
                    break
                short = bytes(row[:11])
                if row[0] == 0xe5 or row[11] & 8 or short in (b".          ", b"..         "):
                    continue  # Deleted, volume label, long name, or directory links.
                first, size = struct.unpack_from("<HI", row, 26)
                chain = self._chain(first) if first else []
                if row[11] & 16:
                    if not chain or size:
                        raise ValueError("invalid J13 misc directory")
                    for cluster in chain:
                        base = self._offset(cluster)
                        directories.append((base, base + self.cluster_bytes))
                    continue
                if len(chain) != (size + self.cluster_bytes - 1) // self.cluster_bytes:
                    raise ValueError("J13 misc file size disagrees with its FAT chain")
                if start == self.root and short in NAMES:
                    name = NAMES[short]
                    if name in self.files or not size:
                        raise ValueError("empty or duplicate J13 misc file " + name)
                    previous = self.data[pos - 32:pos] if pos > start else None
                    _check_long_name(previous, short, name)
                    self.files[name] = (pos, size, chain)
        if set(self.files) != set(NAMES.values()):
            raise ValueError("missing J13 misc boot image or splash")
        if any(self.table[c] not in (0, 0xfff7) and c not in self.used for c in range(2, self.limit)):
            raise ValueError("orphaned J13 misc allocation")

    def check(self, expected):
        for name, digest in expected.items():
            _, size, chain = self.files[name]
            sha = hashlib.sha256()
            for i, cluster in enumerate(chain):
                start = self._offset(cluster)
                length = min(size - i * self.cluster_bytes, self.cluster_bytes)
                sha.update(self.data[start:start + length])
            if sha.hexdigest() != digest:
                raise ValueError("unexpected J13 misc file hash for " + name)

    def siblings(self, name):
        """Hash all other root metadata, directory trees and allocated file data."""
        pos, _, chain = self.files[name]
        sha = hashlib.sha256(self.data[:self.fat_start])
        sha.update(self.data[self.root:pos + 26])
        sha.update(self.data[pos + 32:self.start])
        for cluster in sorted(self.used.difference(chain)):
            sha.update(struct.pack("<HH", cluster, self.table[cluster]))
            start = self._offset(cluster)
            sha.update(self.data[start:start + self.cluster_bytes])
        sha.update(self.data[self._offset(self.limit):])
        return sha.digest()

    def replace(self, name, payload):
        pos, _, old = self.files[name]
        needed = (len(payload) + self.cluster_bytes - 1) // self.cluster_bytes
        if not needed:
            raise ValueError("empty J13 misc replacement")
        chosen = old[:needed]
        if needed > len(old):
            # Prefer a contiguous run for the larger boot image. Only FAT
            # entries marked free can supplement the file's own clusters.
            free = []
            run = 0
            for c in range(2, self.limit):
                if self.table[c]:
                    run = 0
                    continue
                free.append(c)
                run += 1
                if run == needed:
                    chosen = free[-needed:]
                    break
            else:
                chosen += free[:needed - len(old)]
            if len(chosen) != needed:
                raise ValueError("not enough addressable free space in J13 misc")
        for c in old:
            self.table[c] = 0
        for i, c in enumerate(chosen):
            self.table[c] = chosen[i + 1] if i + 1 < needed else 0xffff
            start = self._offset(c)
            chunk = payload[i * self.cluster_bytes:(i + 1) * self.cluster_bytes]
            self.data[start:start + self.cluster_bytes] = chunk.ljust(self.cluster_bytes, b"\0")
        for base in (self.fat_start, self.fat_start + self.fat_bytes):
            struct.pack_into(f"<{self.limit}H", self.data, base, *self.table)
        struct.pack_into("<HI", self.data, pos + 26, chosen[0], len(payload))


def misc_copy(directory, component, release, source, output):
    """Create a new local FAT16 image. Never open the stock volume for writing."""
    directory, source, output = map(Path, (directory, source, output))
    if source.is_symlink() or not source.is_file() or source.stat().st_size != VOLUME_BYTES:
        raise ValueError("expected a regular 48 MiB J13 stock misc filesystem backup")
    if output.is_symlink() or output.exists():
        raise ValueError("choose a new output file to preserve the original backup")
    if component not in ("diamond", "splash"):
        raise ValueError("only boot and splash belong in the J13 misc filesystem")
    record = release["images"][component]
    filename, target = package.FILES[component]
    if (record["filename"], record["target_path"]) != (filename, target):
        raise ValueError("unexpected J13 misc replacement path")
    replacement = directory / filename
    if (replacement.is_symlink() or not replacement.is_file()
            or not 0 < replacement.stat().st_size == record["size_bytes"] <= VOLUME_BYTES):
        raise ValueError("invalid J13 misc replacement file")
    payload = replacement.read_bytes()
    if hashlib.sha256(payload).hexdigest() != record["sha256"]:
        raise ValueError("J13 misc replacement checksum mismatch")
    stock = {"boot.img": release["stock_boot_sha256"], "boot_pic.bin": release["stock_splash_sha256"]}
    name = Path(target).name
    image = bytearray(VOLUME_BYTES)
    with source.open("rb") as original:
        if original.readinto(image) != VOLUME_BYTES or original.read(1):
            raise ValueError("J13 misc source changed while reading")
    volume = _Volume(image)
    volume.check(stock)
    siblings = volume.siblings(name)
    volume.replace(name, payload)
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".j13-misc-") as staged:
        staged.write(image)
        staged.seek(0)
        updated = _Volume(staged.read())
        updated.check({**stock, name: record["sha256"]})
        if updated.siblings(name) != siblings:
            raise ValueError("unrelated J13 misc files changed")
        os.link(staged.name, output)
