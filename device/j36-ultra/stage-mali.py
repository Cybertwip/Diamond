#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Copy the ELF dependency closure of Lima and its renderer, with notices."""
import pathlib
import re
import shutil
import subprocess
import sys

prefix, sysroot, output = map(pathlib.Path, sys.argv[1:])
arch = 'arm-linux-gnueabihf'
mesa = prefix / 'usr/lib' / arch
search = [mesa, sysroot / 'usr/lib' / arch, sysroot / 'lib' / arch]
lib = output / 'lib'
gbm = output / 'gbm'
licenses = output / 'licenses'
for directory in (lib, gbm, licenses):
    directory.mkdir(parents=True, exist_ok=True)

def needed(path):
    header = subprocess.check_output(['readelf', '-h', str(path)], text=True)
    if not re.search(r'^\s*Class:\s+ELF32\s*$', header, re.M) or not re.search(r'^\s*Machine:\s+ARM\s*$', header, re.M):
        raise SystemExit(f'Expected ARM32 ELF: {path}')
    text = subprocess.check_output(['readelf', '-d', str(path)], text=True)
    return re.findall(r'\(NEEDED\).*?\[(.*?)\]', text)

def locate(name):
    if name.startswith('libLLVM'):
        raise SystemExit(f'Unexpected LLVM dependency in Lima runtime: {name}')
    # Graphics libraries must come from our Lima-only build. Accidentally
    # substituting the distribution Mesa could include other GPU drivers.
    directories = [mesa] if name.startswith(('libEGL', 'libGLES', 'libgbm', 'libglapi', 'libgallium')) else search
    for directory in directories:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    raise SystemExit(f'Missing ARM ELF dependency: {name}')

packages = set()
def notice(source):
    if not source.is_relative_to(sysroot):
        return
    # dpkg records usr-merged paths inconsistently, so try both forms.
    for candidate in (source, source.resolve()):
        rel = '/' + str(candidate.relative_to(sysroot))
        variants = [rel, rel.removeprefix('/usr') if rel.startswith('/usr/') else '/usr' + rel]
        for variant in variants:
            result = subprocess.run(['dpkg-query', '--admindir=' + str(sysroot / 'var/lib/dpkg'), '-S', variant], capture_output=True, text=True)
            if result.returncode == 0:
                packages.update(line.split(': ', 1)[0].split(':', 1)[0] for line in result.stdout.splitlines() if ': ' in line)
                return

queue = [output / 'render']
# Mesa 24.3 links Gallium directly into EGL and the loadable GBM backend.
# libgbm opens dri_gbm.so at runtime, so include its dependency closure too.
backend = gbm / 'dri_gbm.so'
shutil.copy2(mesa / 'gbm/dri_gbm.so', backend)
queue.append(backend)
# The ELF interpreter is not DT_NEEDED.
names = {'ld-linux-armhf.so.3', 'libEGL.so.1', 'libGLESv2.so.2', 'libgbm.so.1'}
done = set()
while queue or names:
    while queue:
        names.update(needed(queue.pop()))
    if not names:
        break
    name = names.pop()
    if name in done:
        continue
    source = locate(name)
    notice(source)
    dest = lib / name
    shutil.copy2(source.resolve(), dest)
    queue.append(dest)
    done.add(name)
for package in sorted(packages):
    copyright_file = sysroot / 'usr/share/doc' / package / 'copyright'
    if not copyright_file.is_file():
        raise SystemExit(f'Missing license notice for {package}')
    shutil.copy2(copyright_file, licenses / (package + '.copyright'))
(output / 'licenses/runtime-packages.txt').write_text('\n'.join(sorted(packages)) + '\n')
print('Mali runtime libraries:', ', '.join(sorted(done)))
