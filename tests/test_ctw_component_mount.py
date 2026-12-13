# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Opt-in Linux smoke test. Uses only a new temporary filesystem and its own loop."""
import ctypes.util
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

COMMON = Path(__file__).resolve().parents[1] / 'device/common'
sys.path.insert(0, str(COMMON))
import split_ctw as ctw
sys.path.pop(0)


HARNESS = r"""
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <sys/mount.h>
#include <sys/ioctl.h>
#include "ctw-component-slot.h"

int main(int argc, char **argv) {
    unsigned char key[32];
    struct loop_info64 li;
    struct stat img;
    if (argc != 5 || stat(argv[2],&img) || !S_ISREG(img.st_mode)) return 100;
    int media = open(argv[1],CMP_DIR), fd = open(argv[3],O_RDWR|O_CLOEXEC);
    int pub = open(argv[4],O_RDONLY);
    if (media<0 || fd<0 || pub<0 || ctw3_io(pub,key,32,0,0) ||
        ioctl(fd,LOOP_GET_STATUS64,&li) || li.lo_inode != img.st_ino ||
        li.lo_device != img.st_dev || li.lo_offset || li.lo_sizelimit) return 101;
    if (ctw_components_present(media)!=1) return 102;
    int rc = ctw_component_slot(media,fd,argv[3],32,key,1);
    close(media); close(fd); close(pub);
    return rc+10;
}
"""


def run(*args):
    return subprocess.check_output(args, stderr=subprocess.DEVNULL)


@unittest.skipUnless(sys.platform == 'linux' and os.geteuid() == 0 and
                     os.environ.get("DIAMOND_DISPOSABLE_LOOP_TEST") == "1",
                     "requires explicit opt-in in a disposable Linux VM")
class ComponentMount(unittest.TestCase):
    def test_component_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            source, reader = stage / 'reader.c', stage / 'reader'
            source.write_text(HARNESS)
            subprocess.run(['cc', '-I', COMMON, '-Os', '-Wall', '-Wextra', '-Werror',
                            source, '-l:' + ctypes.util.find_library('sodium'), '-o', reader], check=True)
            key, pub, raw = [stage / name for name in ('key','pub','raw')]
            run('openssl','genpkey','-algorithm','Ed25519','-out',key)
            run('openssl','pkey','-in',key,'-pubout','-out',pub)
            raw.write_bytes(run('openssl','pkey','-in',key,'-pubout','-outform','der')[-32:])
            tree = stage / 'tree'
            book = 'opt/diamond/runtime/opt/diamond/books/reader.py'
            camera = 'opt/diamond/runtime/opt/diamond/bin/diamond-camera.py'
            for path in (book, camera):
                (tree / path).parent.mkdir(parents=True)
                (tree / path).write_text('old')

            def image(n):
                img = stage / f'apps{n}.img'
                run('mke2fs','-q','-F','-b','4096','-t','ext4','-O','^has_journal','-L','DIAMOND_APPS',
                    '-d',tree,img,'32M')
                with img.open('r+b') as out:
                    out.write(ctw.PART.pack(b'DMAPP003',32,n))
                return img

            installed = image(10)
            (tree / book).write_text('new book')
            (tree / camera).write_text('new camera')
            update = stage / 'signed'
            ctw.publish_apps(image(11),update,32,11,key=key,public_key=pub)
            media = stage / 'update'
            media.mkdir()

            def apply(rc):
                loop = run('losetup','--find','--show',installed).decode().strip()
                try:
                    result = subprocess.run([reader,media,installed,loop,raw])
                    self.assertEqual(result.returncode, 10+rc)
                finally:
                    run('losetup','--detach',loop)

            def read(path):
                return run('debugfs','-R','cat /'+path,installed)

            shutil.copytree(update / 'books',media / 'books')
            apply(1)
            self.assertEqual(read(book),b'new book')
            self.assertEqual(read(camera),b'old')
            self.assertEqual(read('.diamond-ctw/base'),b'10\n')
            self.assertEqual(read('.diamond-ctw/books'),b'11\n')
            apply(0)
            (media / 'books').rename(stage / 'used')
            shutil.copytree(update / 'camera',media / 'camera')
            # Model a power interruption after the pending sector was flushed.
            header = (media / 'camera/component.ctw').read_bytes()
            marker = struct.pack('<8sQQB8s32s64s', b'DMPEND03',11,12,32,b'DMCMP001',
                                 hashlib.sha256(header).digest(),b'camera')
            with installed.open('r+b') as out:
                out.seek(512)
                out.write(marker)
            apply(1)
            self.assertEqual(read(camera),b'new camera')
            self.assertEqual(read(book),b'new book')
            with installed.open('rb') as inp:
                self.assertEqual(inp.read(17),ctw.PART.pack(b'DMAPP003',32,11))
                inp.seek(512)
                self.assertEqual(inp.read(512),bytes(512))
            run('e2fsck','-fn',installed)


if __name__ == '__main__':
    unittest.main()
