#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Plan incremental updates of ordinary local image files.

A baseline must be a fresh verified readback from a supported updater. A
previous build or cached manifest is not proof of installed bytes. This tool
never opens a raw device, resolves a physical address, or performs flash I/O.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat

SCHEMA = 'diamond.image-chunks.v1'
BLOCK = 1024 * 1024
MAX_BLOCK = 8 * BLOCK
DEFAULT_GROUP = 16 * BLOCK
BOARDS = {"alcatel-pixi7", "j36-ultra", "joinet-j13"}
BOARD_ALIASES = {"alcatel-9006w": "alcatel-pixi7"}
ROLES = {"apps", "diamond", "splash", "diagnostic", "local-image"}


def valid_block_size(value):
    return type(value) is int and 4096 <= value <= MAX_BLOCK and not value & (value - 1)


def valid_digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def image_manifest(path, block_size=BLOCK):
    if not valid_block_size(block_size):
        raise ValueError('Block size must be a power of two from 4 KiB to 8 MiB')
    path = Path(path)
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError('Expected a regular image file')
    with path.open('rb') as f:
        before = os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size <= 0:
            raise ValueError('Expected a nonempty regular image file')
        digest = hashlib.sha256()
        chunks = []
        total = 0
        while data := f.read(block_size):
            digest.update(data)
            chunks.append(hashlib.sha256(data).hexdigest())
            total += len(data)
        after = os.fstat(f.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns) or total != before.st_size:
            raise ValueError('Image changed during hashing; retry with an immutable copy')
    return {'schema': SCHEMA, 'bytes': total, 'block_bytes': block_size,
            'sha256': digest.hexdigest(), 'chunks': chunks}


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or manifest.get('schema') != SCHEMA:
        raise ValueError('Unsupported image manifest')
    size, block = manifest.get('bytes'), manifest.get('block_bytes')
    if type(size) is not int or size <= 0 or not valid_block_size(block):
        raise ValueError('Invalid image geometry')
    chunks = manifest.get('chunks')
    if not isinstance(chunks, list) or len(chunks) != (size + block - 1) // block:
        raise ValueError('Invalid chunk count')
    if not valid_digest(manifest.get('sha256')) or not all(map(valid_digest, chunks)):
        raise ValueError('Invalid SHA-256 digest')


def compare(desired, baseline, max_group=DEFAULT_GROUP, *, board=None, role=None):
    if (board is None) != (role is None):
        raise ValueError("Supply both board and role, or neither")
    if board is not None:
        board = BOARD_ALIASES.get(board, board)
        if board not in BOARDS or role not in ROLES:
            raise ValueError("Unknown board or image role")
    validate_manifest(desired)
    validate_manifest(baseline)
    if desired['bytes'] != baseline['bytes'] or desired['block_bytes'] != baseline['block_bytes']:
        raise ValueError('Image lengths or chunk sizes differ; no incremental plan')
    block = desired['block_bytes']
    if type(max_group) is not int or not block <= max_group <= 64 * BLOCK or max_group % block:
        raise ValueError('Group size must be a multiple of the block size, at most 64 MiB')
    groups = []
    changed = 0
    changed_blocks = 0
    for index, (a, b) in enumerate(zip(desired['chunks'], baseline['chunks'], strict=True)):
        if a == b:
            continue
        offset = index * block
        length = min(block, desired['bytes'] - offset)
        changed += length
        changed_blocks += 1
        if groups and groups[-1]['image_offset'] + groups[-1]['bytes'] == offset and groups[-1]['bytes'] + length <= max_group:
            groups[-1]['bytes'] += length
            groups[-1]['sha256_blocks'].append(a)
            groups[-1]['expected_previous_sha256_blocks'].append(b)
        else:
            groups.append({'image_offset': offset, 'bytes': length, 'first_block': index,
                           'sha256_blocks': [a], 'expected_previous_sha256_blocks': [b]})
    # A valid plan never includes unchanged bytes except the changed block itself.
    # Do not trust an inconsistent manifest, even when passed by a library caller.
    if not groups and desired['sha256'] != baseline['sha256']:
        raise ValueError('Inconsistent whole-image and block hashes')
    plan = {'schema': 'diamond.image-delta-plan.v2', 'planning_only': True,
            'offset_basis': 'start of logical image; not an absolute device address',
            'baseline_sha256': baseline['sha256'], 'desired_sha256': desired['sha256'],
            'block_bytes': block, 'max_group_bytes': max_group, 'image_bytes': desired['bytes'],
            'changed_blocks': changed_blocks, 'changed_bytes': changed,
            'unchanged_bytes': desired['bytes'] - changed, 'range_count': len(groups), 'ranges': groups,
            'warning': 'Local comparison only; not a device identity check or permission to write.'}
    if board is not None:
        # Labels bind the local plan to a declared target, not a detected unit.
        # No raw address or transport permission is inferred from these labels.
        plan.update(board=board, image_role=role, target_verified=False)
    plan['plan_sha256'] = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return plan


def verified_manifest(desired, readback):
    """Return a new manifest only after the entire readback matches the image."""
    validate_manifest(desired)
    validate_manifest(readback)
    if desired != readback:
        raise ValueError('Readback differs; do not commit the new manifest')
    return {'schema': 'diamond.image-verification.v1', 'verified_local_readback': True,
            'manifest': desired, 'warning': 'File verification only; device identity and provenance are external.'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    for name in ('manifest', 'compare', 'verify'):
        q = sub.add_parser(name)
        q.add_argument('image', type=Path)
        q.add_argument('--block-bytes', type=int, default=BLOCK)
        if name != 'manifest':
            q.add_argument('readback', type=Path)
        if name == 'compare':
            q.add_argument('--group-bytes', type=int, default=DEFAULT_GROUP)
            q.add_argument('--board', choices=sorted(BOARDS | set(BOARD_ALIASES)))
            q.add_argument('--role', choices=sorted(ROLES))
    a = p.parse_args()
    try:
        desired = image_manifest(a.image, a.block_bytes)
        if a.command == 'manifest':
            result = desired
        else:
            baseline = image_manifest(a.readback, a.block_bytes)
            result = compare(desired, baseline, a.group_bytes, board=a.board, role=a.role) if a.command == 'compare' else verified_manifest(desired, baseline)
        print(json.dumps(result, indent=2))
    except (ValueError, OSError) as exc:
        p.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
