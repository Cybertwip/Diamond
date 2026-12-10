#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Board-labeled local delta archives. No raw device I/O or USB operations."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import zipfile

from image_manifest import BLOCK, BOARDS, BOARD_ALIASES, ROLES, image_manifest, compare, validate_manifest

MAX_GROUP = 64 * BLOCK
MAX_METADATA = 32 * BLOCK


def regular(path):
    path = Path(path)
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError('Expected a regular, non-symlink local file')
    return path


def publish(output, writer):
    output = Path(output)
    if output.exists() or output.is_symlink() or not output.parent.is_dir():
        raise ValueError('Output must be a new file in an existing directory')
    with tempfile.TemporaryDirectory(prefix='.diamond-delta-', dir=output.parent) as temp:
        staged = Path(temp) / 'output'
        result = writer(staged)
        staged.chmod(0o600)
        os.link(staged, output)  # atomic no-clobber publication
    return result


def member(index):
    return f'blocks/{index:012d}.bin'


def plan_files(new, old, board, role, block=BLOCK, group=MAX_GROUP):
    return compare(image_manifest(regular(new), block), image_manifest(regular(old), block),
                   group, board=board, role=role)


def create_bundle(new, old, output, board, role, block=BLOCK, group=MAX_GROUP):
    new, old = regular(new), regular(old)
    desired, baseline = image_manifest(new, block), image_manifest(old, block)
    plan = compare(desired, baseline, group, board=board, role=role)
    metadata = json.dumps({'plan': plan, 'desired': desired}, sort_keys=True, separators=(',', ':')).encode()
    if len(metadata) > MAX_METADATA:
        raise ValueError('Manifest too large; use a larger block size')
    def write(staged):
        with zipfile.ZipFile(staged, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive, new.open('rb') as source:
            archive.writestr('manifest.json', metadata)
            for index, (wanted, previous) in enumerate(zip(desired['chunks'], baseline['chunks'], strict=True)):
                if wanted == previous:
                    continue
                source.seek(index * block)
                data = source.read(min(block, desired['bytes'] - index * block))
                if hashlib.sha256(data).hexdigest() != wanted:
                    raise ValueError('New image changed during bundle creation')
                archive.writestr(member(index), data)
        if image_manifest(new, block) != desired or image_manifest(old, block) != baseline:
            raise ValueError('Input changed during bundle creation')
        return plan
    return publish(output, write)


def bounded_read(archive, name, limit):
    info = archive.getinfo(name)
    if info.file_size > limit:
        raise ValueError('Oversized delta member')
    with archive.open(info) as data:
        value = data.read(limit + 1)
        if len(value) != info.file_size or len(value) > limit:
            raise ValueError('Invalid delta member length')
        return value


def apply_bundle(old, bundle, output, board, role):
    old, bundle = regular(old), regular(bundle)
    with zipfile.ZipFile(bundle) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names) or 'manifest.json' not in names:
            raise ValueError('Missing manifest or duplicate delta members')
        metadata = json.loads(bounded_read(archive, 'manifest.json', MAX_METADATA))
        desired, plan = metadata['desired'], metadata['plan']
        validate_manifest(desired)
        block = desired['block_bytes']
        baseline = image_manifest(old, block)
        expected = compare(desired, baseline, plan['max_group_bytes'], board=board, role=role)
        if expected != plan:
            raise ValueError('Delta does not match baseline, board, role or plan digest')
        changes = {i for i,(a,b) in enumerate(zip(desired['chunks'], baseline['chunks'], strict=True)) if a != b}
        if set(names) != {'manifest.json'} | {member(i) for i in changes}:
            raise ValueError('Missing or unexpected delta member')
        def write(staged):
            with old.open('rb') as source, staged.open('xb') as target:
                for i, digest in enumerate(desired['chunks']):
                    length = min(block, desired['bytes'] - i*block)
                    original = source.read(length)
                    if len(original) != length or hashlib.sha256(original).hexdigest() != baseline['chunks'][i]:
                        raise ValueError('Baseline changed during reconstruction')
                    data = bounded_read(archive, member(i), length) if i in changes else original
                    if len(data) != length or hashlib.sha256(data).hexdigest() != digest:
                        raise ValueError('Invalid delta block')
                    target.write(data)
                if source.read(1):
                    raise ValueError('Baseline grew during reconstruction')
            if image_manifest(staged, block) != desired:
                raise ValueError('Reconstructed image does not match desired SHA-256')
            return {'board':plan['board'], 'image_role':role, 'sha256':desired['sha256'],
                    'bytes':desired['bytes'], 'changed_bytes':plan['changed_bytes'],
                    'local_image_verified':True, 'device_write_performed':False}
        return publish(output, write)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('board', choices=sorted(BOARDS | set(BOARD_ALIASES)))
    parser.add_argument('command', choices=('plan', 'delta', 'apply-delta'))
    parser.add_argument('role', choices=sorted(ROLES))
    parser.add_argument('first', type=Path, help='new image (plan/delta) or local baseline (apply-delta)')
    parser.add_argument('second', type=Path, help='local baseline (plan/delta) or delta ZIP (apply-delta)')
    parser.add_argument('--output', '-o', type=Path)
    parser.add_argument('--block-bytes', type=int, default=BLOCK)
    parser.add_argument('--group-bytes', type=int, default=MAX_GROUP)
    args = parser.parse_args(argv)
    try:
        if args.command == 'plan':
            if args.output is not None:
                parser.error('plan emits JSON to stdout; redirect to a file')
            result = plan_files(args.first, args.second, args.board, args.role, args.block_bytes, args.group_bytes)
        else:
            if args.output is None:
                parser.error('--output is required')
            if args.command == 'delta':
                result = create_bundle(args.first,args.second,args.output,args.board,args.role,args.block_bytes,args.group_bytes)
            else:
                result = apply_bundle(args.first,args.second,args.output,args.board,args.role)
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, RuntimeError) as e:
        parser.exit(1, f'Local delta operation stopped: {e}\n')


if __name__ == '__main__':
    main()
