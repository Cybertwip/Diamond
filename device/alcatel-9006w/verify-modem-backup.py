#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Verify and compare Diamond RMTFS archives offline; never extract or restore."""
import argparse
import hashlib
import json
from pathlib import Path
import tarfile

EXPECTED = {'modem_fs1': ('modemst1', 1572864), 'modem_fs2': ('modemst2', 1572864),
            'modem_fsg': ('fsg', 1572864), 'modem_fsc': ('fsc', 1024),
            'modem_tunning': ('tunning', 1572864)}


def inspect(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError('expected a bounded regular snapshot archive')
    # Read only known regular members; reject duplicates, links and extra paths.
    digests, receipt, receipt_sha256, seen = {}, None, None, set()
    with tarfile.open(path, 'r:*') as archive:
        for index, member in enumerate(archive):
            if index >= 16:
                raise ValueError('too many archive members')
            name = member.name.removeprefix('./').rstrip('/')
            if name in seen:
                raise ValueError('duplicate member')
            seen.add(name)
            if name == 'rmtfs' and member.isdir():
                continue
            if not member.isfile() or not name.startswith('rmtfs/'):
                raise ValueError('unexpected archive member type or path')
            leaf = name.removeprefix('rmtfs/')
            if leaf == 'copies.json':
                if member.size > 16384:
                    raise ValueError('oversized copy receipt')
                payload = archive.extractfile(member).read()
                if len(payload) != member.size:
                    raise ValueError('truncated receipt')
                receipt = json.loads(payload)
                receipt_sha256 = hashlib.sha256(payload).hexdigest()
            elif leaf in EXPECTED and member.size == EXPECTED[leaf][1]:
                data = archive.extractfile(member).read()
                if len(data) != member.size:
                    raise ValueError('truncated snapshot member')
                digests[leaf] = hashlib.sha256(data).hexdigest()
            else:
                raise ValueError('unexpected file or file size')
    if set(digests) != set(EXPECTED) or not isinstance(receipt, dict):
        raise ValueError('incomplete snapshot')
    files = {}
    for name, digest in digests.items():
        key, size = EXPECTED[name]
        entry = receipt.get(key, {})
        if (not isinstance(entry, dict) or entry.get('bytes') != size
                or entry.get('original_partition_written') is not False):
            raise ValueError('invalid copy receipt geometry')
        files[name] = {'bytes': size, 'sha256': digest,
                       'matches_original_copy_receipt': digest == entry.get('private_copy_sha256')}
    return {'files': files, 'receipt_sha256': receipt_sha256, 'archive_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'transaction_consistency': 'not established', 'restore_authorized': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--compare', type=Path)
    args = parser.parse_args()
    try:
        result = inspect(args.archive)
        if args.compare:
            other = inspect(args.compare)
            result['comparison'] = {name: entry['sha256'] == other['files'][name]['sha256']
                                    for name, entry in result['files'].items()}
            result['comparison']['copies.json'] = result['receipt_sha256'] == other['receipt_sha256']
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (ValueError, OSError, tarfile.TarError, EOFError):
        parser.exit(1, 'Invalid, incomplete or unsupported backup archive. No files extracted.\n')


if __name__ == '__main__':
    raise SystemExit(main())
