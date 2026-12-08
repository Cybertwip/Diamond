"""Real signed CTW compatibility checks using the production C reader.

The test key is generated from a fixed, public test seed. Production key files
are never changed. Install tests use sparse REGULAR files; the harness refuses
block devices and replaces only the capacity/cache ioctls with regular-file
equivalents. SHA-256, Ed25519, pread/pwrite and fsync are real implementations.
"""
import ctypes
import ctypes.util
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HEADER = ROOT / "device/j36-ultra/tools/ctw.h"
CHUNK = 1 << 20
CAPACITY = 1200 * CHUNK
BOOT_LIMIT = 9 * CHUNK
BASE = 69


class TestSigner:
    """Use libsodium's real Ed25519 implementation without development headers."""

    def __init__(self, seed=bytes(range(32))):
        name = ctypes.util.find_library("sodium")
        if not name:
            raise unittest.SkipTest("libsodium runtime required for signed CTW fixtures")
        self.lib = ctypes.CDLL(name)
        self.lib.sodium_init.restype = ctypes.c_int
        if self.lib.sodium_init() < 0:
            raise RuntimeError("sodium_init failed")
        self.lib.crypto_sign_seed_keypair.argtypes = [ctypes.c_void_p] * 3
        self.lib.crypto_sign_seed_keypair.restype = ctypes.c_int
        self.lib.crypto_sign_detached.argtypes = [ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_ulonglong), ctypes.c_void_p,
            ctypes.c_ulonglong, ctypes.c_void_p]
        self.lib.crypto_sign_detached.restype = ctypes.c_int
        public, private = ctypes.create_string_buffer(32), ctypes.create_string_buffer(64)
        if self.lib.crypto_sign_seed_keypair(public, private, seed):
            raise RuntimeError("test key generation failed")
        self.public_key, self.private_key = public.raw, private.raw

    def sign(self, data):
        data=bytes(data)
        signature, length = ctypes.create_string_buffer(64), ctypes.c_ulonglong()
        if self.lib.crypto_sign_detached(signature, ctypes.byref(length), data,
                                         len(data), self.private_key) or length.value != 64:
            raise RuntimeError("test signature failed")
        return signature.raw


READER_SOURCE = r'''
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

extern int crypto_sign_ed25519_verify_detached(const unsigned char *, const unsigned char *, unsigned long long, const unsigned char *);
extern int crypto_hash_sha256(unsigned char *, const unsigned char *, unsigned long long);
static unsigned sync_count, flush_count;
static void hex_encode(const unsigned char *source, size_t n, char *out) {
    const char hex[]="0123456789abcdef";
    for (size_t i=0; i<n; ++i) { out[2*i]=hex[source[i]>>4]; out[2*i+1]=hex[source[i]&15]; }
    out[2*n]=0;
}
static int regular_file(int fd, struct stat *st) {
    if (fstat(fd, st) || !S_ISREG(st->st_mode)) { errno=EINVAL; return -1; }
    return 0;
}
static int test_fsync(int fd) {
    struct stat st;
    if (regular_file(fd,&st)) return -1;
    int rc=fsync(fd);
    if (!rc) ++sync_count;
    return rc;
}
static int test_ioctl(int fd, unsigned long request, ...) {
    struct stat st;
    if (regular_file(fd,&st)) return -1;
    if (request==_IOR(0x12,114,size_t)) {
        va_list args;
        va_start(args,request);
        uint64_t *capacity=va_arg(args,uint64_t *);
        va_end(args);
        *capacity=(uint64_t)st.st_size;
        return 0;
    }
    if (request==0x1261) {
        ++flush_count;
        const char *corrupt=getenv("CTW_TEST_CORRUPT_READBACK");
        if (corrupt && ((!strcmp(corrupt,"apps") && flush_count==1) ||
                        (!strcmp(corrupt,"boot") && flush_count==2))) {
            unsigned char value;
            if (pread(fd,&value,1,0)!=1) return -1;
            value^=1;
            if (pwrite(fd,&value,1,0)!=1) return -1;
        }
        return 0;
    }
    errno=EINVAL;
    return -1;
}
#define ioctl test_ioctl
#define fsync test_fsync
#include "ctw.h"
#undef fsync
#undef ioctl

/* These are the exact pre-compact authentication constraints. Keeping the
 * historical format check here proves that a compact CTW02 is refused by a
 * CTW01 reader rather than interpreted using its full-partition offsets. */
static int legacy_authenticate(struct update *u) {
    unsigned char head[16];
    struct stat st;
    if (fstat(u->fd,&st) || !S_ISREG(st.st_mode) ||
        exact_io(u->fd,head,sizeof head,0,0) || memcmp(head,"-rom1fs-",8)) return -1;
    u->bytes=ctw_u32(head+8);
    if (u->bytes<APPS_BYTES || u->bytes>APPS_BYTES+BOOT_LIMIT+1024 ||
        st.st_size<u->bytes+MANIFEST_BASE+64 ||
        st.st_size>(off_t)(u->bytes+sizeof u->manifest+64)) return -1;
    u->manifest_size=st.st_size-u->bytes-64;
    unsigned char *m=u->manifest;
    if (exact_io(u->fd,m,u->manifest_size,u->bytes,0) ||
        exact_io(u->fd,u->sig,64,st.st_size-64,0) ||
        crypto_sign_ed25519_verify_detached(u->sig,m,u->manifest_size,release_key)) return -1;
    u->boot=ctw_u32(m+16);
    if (memcmp(m,"J36CTW01",8) || ctw_u32(m+8)!=u->bytes ||
        ctw_u32(m+12)!=APPS_BYTES || !u->boot || u->boot>BOOT_LIMIT || u->boot%512 ||
        u->bytes!=((128+APPS_BYTES+u->boot+1023)&~1023u) ||
        u->manifest_size!=MANIFEST_BASE+32*(1200+(u->boot+CTW_CHUNK-1)/CTW_CHUNK)) return -1;
    return 0;
}

int main(int argc,char **argv) {
    if (argc==3 && (!strcmp(argv[1],"--inspect") ||
                   !strcmp(argv[1],"--chunks-only") ||
                   !strcmp(argv[1],"--legacy-authenticate"))) {
        struct update u={0};
        u.fd=open(argv[2],O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
        if (u.fd<0) return 1;
        int rc=!strcmp(argv[1],"--legacy-authenticate") ? legacy_authenticate(&u) : authenticate(&u);
        if (!rc && !strcmp(argv[1],"--inspect"))
            printf("{\"bytes\":%u,\"apps\":%u,\"boot\":%u,\"manifest_size\":%u}\n",
                   u.bytes,u.apps,u.boot,u.manifest_size);
        if (!rc && !strcmp(argv[1],"--chunks-only")) {
            unsigned char *buf=malloc(CTW_CHUNK);
            rc=!buf || transfer_slot(&u,buf,-1,0,0) || transfer_slot(&u,buf,-1,1,0);
            free(buf);
        }
        close(u.fd);
        return rc ? 1 : 0;
    }
    int rc=update_command(argc,argv);
    fprintf(stderr,"CTW_TEST fsync=%u flush=%u\n",sync_count,flush_count);
    return rc;
}
'''


def build_reader(directory, public_key):
    """Compile the current production reader for independent producer tests.

    Pass a temporary directory and exactly 32 raw Ed25519 public-key bytes.
    The executable supports normal identify/verify plus --inspect PATH.
    """
    if not sys.platform.startswith("linux") or not shutil.which("cc"):
        raise unittest.SkipTest("Linux host C compiler required for CTW reader tests")
    sodium = ctypes.util.find_library("sodium")
    if not sodium:
        raise unittest.SkipTest("libsodium runtime required for CTW reader tests")
    if len(public_key) != 32:
        raise ValueError("Expected 32-byte Ed25519 public key")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "ctw.h").write_bytes(HEADER.read_bytes())
    (directory / "update-key.h").write_text(
        "static const unsigned char release_key[32]={" +
        ",".join(str(byte) for byte in public_key) + "};\n")
    source = directory / "reader.c"
    source.write_text(READER_SOURCE)
    output = directory / "reader"
    subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(source),
                    "-l:" + sodium, "-o", str(output)], check=True, capture_output=True, text=True)
    return output


def inode(next_node, size, name, kind=2, child=0):
    data = bytearray(struct.pack(">4I", next_node | kind, child, size, 0) + name.ljust(16,b"\0"))
    struct.pack_into(">I",data,12,-sum(struct.unpack(">8I",data)) & 0xffffffff)
    return data


def write_fixture(path, signer, apps=2 * CHUNK, boot=CHUNK + 512, magic=b"J36CTW02", sparse=False):
    """Create actual ROMFS bytes and a real signed chunk/ROM hash manifest."""
    rom_size=(128+apps+boot+1023) & ~1023
    header=bytearray(b"-rom1fs-"+struct.pack(">II",rom_size,0)+b"MIXOS_J36".ljust(16,b"\0"))
    header+=inode(0,0,b".",kind=1,child=64)
    header+=inode(96+apps,apps,b"mixos-apps.img")
    prefix=header+bytes([0 if sparse else 65])*(512-len(header))
    struct.pack_into(">I",header,12,-sum(struct.unpack(">128I",prefix)) & 0xffffffff)
    digest=hashlib.sha256()
    chunks=[]
    with Path(path).open("wb") as out:
        out.truncate(rom_size)
        out.write(header)
        digest.update(header)
        for index,at in enumerate(range(0,apps,CHUNK)):
            block=bytes([0 if sparse else 65+index%26])*min(CHUNK,apps-at)
            digest.update(block)
            chunks.append(hashlib.sha256(block).digest())
            if sparse:
                out.seek(len(block),os.SEEK_CUR)
            else:
                out.write(block)
        boot_inode=inode(0,boot,b"boot.img")
        out.write(boot_inode)
        digest.update(boot_inode)
        for index,at in enumerate(range(0,boot,CHUNK)):
            block=bytes([97+index%26])*min(CHUNK,boot-at)
            out.write(block)
            digest.update(block)
            chunks.append(hashlib.sha256(block).digest())
        padding=bytes(rom_size-out.tell())
        out.write(padding)
        digest.update(padding)
        manifest=(magic+struct.pack(">III",rom_size,apps,boot)+b"20261208_00000000"+
                  digest.digest()+b"".join(chunks))
        # Firmware versions are exactly 17 bytes in the production format.
        assert len(manifest)==BASE+32*len(chunks)
        out.write(manifest)
        out.write(signer.sign(manifest))
    return {"rom_size":rom_size,"apps":apps,"boot":boot,"manifest":manifest,"id":digest.hexdigest()}


def replace_manifest(path, signer, manifest):
    with Path(path).open("r+b") as f:
        f.seek(8)
        rom_size=struct.unpack(">I",f.read(4))[0]
        f.seek(rom_size)
        f.write(manifest)
        f.write(signer.sign(manifest))
        f.truncate()


@unittest.skipUnless(sys.platform.startswith("linux"),"Linux CTW host harness required")
class CompactCTWTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build=tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.build.cleanup)
        cls.signer=TestSigner()
        cls.reader=build_reader(Path(cls.build.name),cls.signer.public_key)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.package=self.root/"update.ctw"
        self.info=write_fixture(self.package,self.signer)

    def run_reader(self,*args,success=True,env=None):
        result=subprocess.run([str(self.reader),*map(str,args)],capture_output=True,text=True,env=env)
        if success:
            self.assertEqual(result.returncode,0,result.stderr)
        else:
            self.assertNotEqual(result.returncode,0,result.stdout)
        return result

    def rewrite(self,offset,data):
        manifest=bytearray(self.info["manifest"])
        manifest[offset:offset+len(data)]=data
        replace_manifest(self.package,self.signer,manifest)

    def targets(self,suffix=""):
        paths=[self.root/("apps"+suffix),self.root/("boot"+suffix)]
        for path,capacity,payload in zip(paths,(CAPACITY,BOOT_LIMIT),(self.info["apps"],self.info["boot"])):
            with path.open("wb") as f:
                f.truncate(capacity)
                f.seek(payload+4096)
                f.write(b"PRESERVED-TAIL")
        return paths

    def test_compact_authentication_identification_and_hashes(self):
        result=self.run_reader("--inspect",self.package)
        self.assertEqual(json.loads(result.stdout),{
            "bytes":self.info["rom_size"],"apps":2*CHUNK,"boot":CHUNK+512,
            "manifest_size":BASE+4*32})
        result=self.run_reader("--ctw-identify",self.package)
        self.assertEqual(result.stdout.split()[0],self.info["id"])
        self.run_reader("--ctw-verify",self.package)
        self.run_reader("--chunks-only",self.package)

    def test_old_reader_refuses_compact_update(self):
        self.run_reader("--legacy-authenticate",self.package,success=False)

    def test_version_one_cannot_claim_compact_layout(self):
        self.rewrite(0,b"J36CTW01")
        self.run_reader("--inspect",self.package,success=False)

    def test_minimum_compact_and_partial_boot_chunk(self):
        write_fixture(self.package,self.signer,apps=CHUNK,boot=512)
        self.run_reader("--ctw-verify",self.package)

    def test_authentication_rejects_invalid_signed_geometry(self):
        for offset,value in ((12,0),(12,CHUNK+512),(12,CAPACITY+CHUNK),(12,0xffffffff),
                             (16,0),(16,513),(16,BOOT_LIMIT+512),(16,0xffffffff),
                             (8,self.info["rom_size"]+1024)):
            with self.subTest(offset=offset,value=value):
                self.rewrite(offset,struct.pack(">I",value))
                self.run_reader("--inspect",self.package,success=False)

    def test_unknown_manifest_version_is_rejected(self):
        self.rewrite(0,b"J36CTW03")
        self.run_reader("--inspect",self.package,success=False)

    def test_signed_chunk_inventory_must_match_both_payload_sizes(self):
        for manifest in (self.info["manifest"][:-32],self.info["manifest"]+bytes(32)):
            replace_manifest(self.package,self.signer,manifest)
            self.run_reader("--inspect",self.package,success=False)

    def test_modified_signed_apps_size_is_rejected_without_resigning(self):
        with self.package.open("r+b") as f:
            f.seek(self.info["rom_size"]+12)
            f.write(struct.pack(">I",CHUNK))
        self.run_reader("--inspect",self.package,success=False)

    def test_wrong_signer_and_changed_signature_are_rejected(self):
        replace_manifest(self.package,TestSigner(bytes(reversed(range(32)))),self.info["manifest"])
        self.run_reader("--inspect",self.package,success=False)
        replace_manifest(self.package,self.signer,self.info["manifest"])
        with self.package.open("r+b") as f:
            f.seek(-1,os.SEEK_END)
            value=f.read(1)[0]
            f.seek(-1,os.SEEK_END)
            f.write(bytes([value^1]))
        self.run_reader("--inspect",self.package,success=False)

    def test_truncated_and_overlong_envelopes_are_rejected(self):
        original=self.package.read_bytes()
        for length in (0,15,self.info["rom_size"]+BASE-1,len(original)-1):
            self.package.write_bytes(original[:length])
            self.run_reader("--inspect",self.package,success=False)
        self.package.write_bytes(original+b"x"*40000)
        self.run_reader("--inspect",self.package,success=False)

    def test_untrusted_rom_length_is_bounded_before_manifest_read(self):
        original=self.package.read_bytes()
        for length in (0,127,0xffffffff):
            data=bytearray(original)
            struct.pack_into(">I",data,8,length)
            self.package.write_bytes(data)
            self.run_reader("--inspect",self.package,success=False)

    def test_whole_rom_hash_is_independent_of_valid_chunk_hashes(self):
        self.rewrite(37,bytes(32))
        self.run_reader("--inspect",self.package)
        self.run_reader("--chunks-only",self.package)
        self.run_reader("--ctw-verify",self.package,success=False)

    def test_valid_signature_and_rom_hash_do_not_bypass_chunk_hash(self):
        self.rewrite(BASE,bytes(32))
        self.run_reader("--inspect",self.package)
        self.run_reader("--ctw-verify",self.package,success=False)

    def test_payload_changes_fail_chunk_revalidation(self):
        for offset in (96,96+CHUNK,128+self.info["apps"],128+self.info["apps"]+CHUNK):
            with self.subTest(offset=offset):
                with self.package.open("r+b") as f:
                    f.seek(offset)
                    original=f.read(1)
                    f.seek(offset)
                    f.write(bytes([original[0]^1]))
                self.run_reader("--inspect",self.package)
                self.run_reader("--chunks-only",self.package,success=False)
                with self.package.open("r+b") as f:
                    f.seek(offset)
                    f.write(original)

    def test_install_uses_signed_offsets_sizes_fsync_and_readback(self):
        apps,boot=self.targets()
        result=self.run_reader("--ctw-install",self.package,self.info["id"],apps,boot)
        self.assertIn("fsync=2 flush=2",result.stderr)
        with self.package.open("rb") as source:
            for target,offset,size in ((apps,96,self.info["apps"]),(boot,128+self.info["apps"],self.info["boot"])):
                with target.open("rb") as result:
                    source.seek(offset)
                    self.assertEqual(result.read(size),source.read(size))
                    result.seek(size+4096)
                    self.assertEqual(result.read(14),b"PRESERVED-TAIL")
        self.assertEqual(apps.stat().st_size,CAPACITY)
        self.assertEqual(boot.stat().st_size,BOOT_LIMIT)

    def test_partition_capacity_is_not_relaxed_for_compact_payload(self):
        apps,boot=self.targets()
        with apps.open("wb") as f:
            f.truncate(self.info["apps"])
        result=self.run_reader("--ctw-install",self.package,self.info["id"],apps,boot,success=False)
        self.assertIn("fsync=0 flush=0",result.stderr)
        with apps.open("rb") as f:
            self.assertEqual(f.read(32),bytes(32))

    def test_readback_corruption_fails_for_each_slot(self):
        for slot in ("apps","boot"):
            with self.subTest(slot=slot):
                apps,boot=self.targets(slot)
                env=dict(os.environ,CTW_TEST_CORRUPT_READBACK=slot)
                result=self.run_reader("--ctw-install",self.package,self.info["id"],apps,boot,success=False,env=env)
                self.assertIn("fsync=1 flush=1" if slot=="apps" else "fsync=2 flush=2",result.stderr)

    def test_identification_mismatch_prevents_any_writes(self):
        apps,boot=self.targets()
        result=self.run_reader("--ctw-install",self.package,"0"*64,apps,boot,success=False)
        self.assertIn("fsync=0 flush=0",result.stderr)

    def test_full_size_v1_backward_compatibility_and_v2_capacity_boundary(self):
        legacy=self.root/"legacy.ctw"
        info=write_fixture(legacy,self.signer,apps=CAPACITY,boot=512,magic=b"J36CTW01",sparse=True)
        self.run_reader("--legacy-authenticate",legacy)
        result=self.run_reader("--inspect",legacy)
        self.assertEqual(json.loads(result.stdout)["apps"],CAPACITY)
        self.run_reader("--ctw-verify",legacy)
        replace_manifest(legacy,self.signer,b"J36CTW02"+info["manifest"][8:])
        self.run_reader("--inspect",legacy)
        self.run_reader("--legacy-authenticate",legacy,success=False)


if __name__=="__main__":
    unittest.main()
