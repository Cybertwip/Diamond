#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Stage only ARM Wi-Fi executables, their ELF dependencies and notices."""
import pathlib
import re
import shutil
import subprocess
import sys

sysroot, output = (pathlib.Path(p).resolve() for p in sys.argv[1:])
arch = 'arm-linux-gnueabihf'
lib = output / 'lib'
licenses = output / 'licenses'
for directory in (lib, output / 'bin', licenses):
    directory.mkdir(parents=True, exist_ok=True)
packages = set()


def notice(source):
    for candidate in (source, source.resolve()):
        rel = '/' + str(candidate.relative_to(sysroot))
        for variant in (rel, rel.removeprefix('/usr') if rel.startswith('/usr/') else '/usr' + rel):
            result = subprocess.run(['dpkg-query', '--admindir=' + str(sysroot / 'var/lib/dpkg'), '-S', variant], capture_output=True, text=True)
            if result.returncode == 0:
                packages.update(line.split(': ', 1)[0].split(':', 1)[0] for line in result.stdout.splitlines() if ': ' in line)
                return
    raise SystemExit(f'Cannot identify runtime package for {source}')


def copy(source, dest):
    notice(source)
    shutil.copy2(source.resolve(), dest)
    return dest


queue = [copy(sysroot / 'usr/sbin' / name, output / 'bin' / name)
         for name in ('wpa_supplicant', 'dhcpcd')]
queue.append(output / 'bin/diamond-psk')
names = {'ld-linux-armhf.so.3', 'libnss_files.so.2', 'libnss_dns.so.2'}
done = set()
while queue or names:
    while queue:
        path = queue.pop()
        header = subprocess.check_output(['readelf', '-h', str(path)], text=True)
        if not re.search(r'^\s*Class:\s+ELF32\s*$', header, re.M) or not re.search(r'^\s*Machine:\s+ARM\s*$', header, re.M):
            raise SystemExit(f'Expected ARM32 ELF: {path}')
        dynamic = subprocess.check_output(['readelf', '-d', str(path)], text=True)
        names.update(re.findall(r'\(NEEDED\).*?\[(.*?)\]', dynamic))
    if not names:
        break
    name = names.pop()
    if name in done:
        continue
    candidates = [sysroot / folder / arch / name for folder in ('usr/lib', 'lib')]
    source = next((p for p in candidates if p.is_file()), None)
    if source is None:
        raise SystemExit(f'Missing ARM network dependency: {name}')
    queue.append(copy(source, lib / name))
    done.add(name)
for package in sorted(packages):
    shutil.copy2(sysroot / 'usr/share/doc' / package / 'copyright', licenses / (package + '.copyright'))
(licenses / 'runtime-packages.txt').write_text('\n'.join(sorted(packages)) + '\n')
print('Wi-Fi runtime libraries:', ', '.join(sorted(done)))
