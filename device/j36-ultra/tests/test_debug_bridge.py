"""Exercise the production host/handheld protocol over a Linux pseudo-terminal."""
import contextlib
import errno
import importlib.util
import json
import fcntl
import hashlib
import shutil
from unittest.mock import patch
import os
from pathlib import Path
import pty
import socket
import struct
import subprocess
import sys
import tempfile
import zipfile
import threading
import time
import unittest
import zlib

BOARD = Path(__file__).resolve().parents[1]
CLIENT = BOARD.parents[1] / "tools" / "diamond-debug.py"
spec = importlib.util.spec_from_file_location("diamond_debug", CLIENT)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class HostAppInstall(unittest.TestCase):
    def test_video_requires_capability_and_bounds_each_reply(self):
        import io
        with self.assertRaisesRegex(bridge.CommandError, "DVF1"):
            bridge.video_stream(None, [], io.BytesIO(), False)
        def mock_reply(data):
            incoming = io.BytesIO(data)
            outgoing = io.BytesIO()
            with self.assertRaises((OSError, bridge.CommandError)):
                bridge.video_stream((incoming.read, outgoing.write), ["video-dvf1"], io.BytesIO(), False)
            self.assertEqual(outgoing.getvalue(), b"MIXDBG/2 VIDEO\n")
        mock_reply(b"MIXDBG/2 OK 616817\n")
        mock_reply(b"MIXDBG/2 OK 0\n")
        mock_reply(b"MIXDBG/2 OK 16\n" + bytes(16))

    @unittest.skipUnless(os.name == "posix", "poll requires POSIX")
    def test_video_releases_port_when_idle_viewer_closes(self):
        read_fd, write_fd = os.pipe()
        screen = struct.pack("<4sHHII", b"DVF1", 0, 600, 4800, 0) + bytes(4800)
        commands = []
        def request(ch, cmd, limit):
            commands.append(cmd)
            if cmd == "VIDEO":
                return screen
            os.close(read_fd)
            return b""
        with os.fdopen(write_fd, "wb") as out, patch.object(bridge, "reply_command", request):
            bridge.video_stream(None, ["video-dvf1"], out, True)
        self.assertEqual(commands, ["VIDEO", "VIDEO-NEXT"])

    def test_discovery_and_hello_are_board_specific(self):
        self.assertTrue(bridge.is_debug_device(0x1209,0x0004,"Diamond Pixi 7 USB Debug"))
        self.assertFalse(bridge.is_debug_device(0x1209,0x0004,"Diamond diag"))
        self.assertTrue(bridge.is_debug_device(0x1d6b,0x0106,"Diamond-Debug"))
        self.assertTrue(bridge.is_debug_device(0x1d6b,0x0106,"MixOS_Debug"))
        for brand, namespace in (("Diamond","diamond-usb"), ("MixOS","mixos-usb")):
            for model in ("J36","Pixi7"):
                identity = f"{brand} {model} debug 1\n"
                with patch.object(bridge,"request",side_effect=[identity,"pair-v1 typed-apps-v1"]):
                    self.assertEqual(bridge.greet(object()),(["pair-v1","typed-apps-v1"],namespace))
        for identity in ("MixOS Pixi7 debug 2\n", "Diamond Unknown debug 1\n", "Diamond J36 debug 1\nextra"):
            with patch.object(bridge,"request",return_value=identity) as request:
                with self.assertRaisesRegex(OSError, "Unexpected bridge identity"):
                    bridge.greet(object())
                request.assert_called_once()

    def test_legacy_pairing_namespace_is_scoped_to_the_connection(self):
        for brand, namespace in (("MixOS","mixos-usb"), ("Diamond","diamond-usb")):
            responses=[f"{brand} Pixi7 debug 1\n", "pair-v1", "ab"*32, "unpaired"]
            with patch.object(bridge,"request",side_effect=responses), \
                 patch.object(bridge,"host_identity",return_value=("fixture",bytes(32))), \
                 patch.object(bridge,"sign_challenge",return_value=bytes(64)) as sign:
                caps, protocol=bridge.greet(None)
                with self.assertRaisesRegex(bridge.CommandError,"not approved"):
                    bridge.authenticate(None,caps,namespace=protocol)
                sign.assert_called_once_with("fixture",bytes.fromhex("ab"*32),namespace)

    def test_install_waits_for_exact_process_result(self):
        for code in (0,37):
            with self.subTest(code=code):
                commands=[]
                def reply(channel,command):
                    commands.append(command)
                    return b"0123456789abcdef" if command.startswith("INSTALLAPK ") else json.dumps({"exit_code":code}).encode()
                @contextlib.contextmanager
                def connection(*args,**kwargs):
                    yield object()
                args=["diamond-debug","--port","fixture","install","file.apk","dev.apk"]
                with patch.object(sys,"argv",args), patch.object(bridge,"connection",connection), \
                     patch.object(bridge,"greet",return_value=(["typed-apps-v1","apk-install-v1","logs-v3"],"diamond-usb")), \
                     patch.object(bridge,"authenticate"), patch.object(bridge,"operation") as deploy, \
                     patch.object(bridge,"reply_command",side_effect=reply), \
                     patch.object(bridge.LaunchLogs,"read",return_value=True), patch.object(bridge,"output") as out:
                    if code:
                        with self.assertRaisesRegex(SystemExit,f"status {code}"):
                            bridge.main()
                        out.assert_not_called()
                    else:
                        bridge.main()
                        out.assert_called_once_with("Installed dev.apk\n")
                    self.assertEqual(deploy.call_args.args[-1],"apk")
                self.assertEqual(commands,["INSTALLAPK dev.apk","RUNSTATUS dev.apk 0123456789abcdef"])

    def test_apkm_preflight_requires_complete_bundle_and_matching_bridge(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"app.apkm"
            with zipfile.ZipFile(path,"w") as z:
                z.writestr("split_config.armeabi_v7a.apk",b"split")
            with self.assertRaisesRegex(bridge.CommandError,"base.apk"):
                bridge.check_apkm(path)
            with zipfile.ZipFile(path,"a") as z:
                z.writestr("base.apk",b"base")
            bridge.check_apkm(path)
            with self.assertRaisesRegex(bridge.CommandError,"APKM support"):
                bridge.operation(None,"deploy",[path,"example"],["apps-v2","typed-apps-v1","packages-v3"])

@unittest.skipUnless(sys.platform.startswith("linux"), "Linux gadget and O_TMPFILE required")
class BridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        src = Path(cls.build.name) / "gadget.c"
        src.write_text('''#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <sys/ioctl.h>
static int test_panel_info(int fd, unsigned long request, void *arg);
#define ioctl test_panel_info
#include "panel-capture.h"
#undef ioctl
static int test_panel_info(int fd, unsigned long request, void *arg) {
    (void)fd;
    if (request == FBIOGET_VSCREENINFO) {
        struct fb_var_screeninfo *v = arg;
        v->xres = DV_WIDTH;
        v->yres = DV_HEIGHT;
        v->bits_per_pixel = 16;
        v->red = (struct fb_bitfield){11,5,0};
        v->green = (struct fb_bitfield){5,6,0};
        v->blue = (struct fb_bitfield){0,5,0};
    } else if (request == FBIOGET_FSCREENINFO) {
        struct fb_fix_screeninfo *f = arg;
        f->line_length = DV_WIDTH * 2;
        f->smem_len = DV_PIXELS * 2;
    } else return -1;
    return 0;
}
static struct dv_capture *test_panel_open(const char *path) {
    if (strcmp(path,"/dev/fb0")) return NULL;
    return dv_capture_open(getenv("TEST_PANEL"));
}
#define dv_capture_open test_panel_open
#include "stream-pad.h"
static int test_pad_apply(struct stream_pad *pad, const uint8_t *state) {
    (void)pad;
    if (!stream_pad_valid(state)) return -1;
    int fd=open(getenv("TEST_PAD"),O_WRONLY|O_CREAT|O_APPEND,0600);
    if (fd<0) return -1;
    int ok = write(fd,state,8)==8;
    close(fd);
    return ok ? 0 : -1;
}
#define stream_pad_apply test_pad_apply
static ssize_t test_write(int fd, const void *data, size_t size, off_t offset) {
    if (offset && !access(getenv("TEST_NO_SPACE"),F_OK)) {
        errno=ENOSPC;
        return -1;
    }
    return pwrite(fd,data,size,offset);
}
#define pwrite test_write
#define main production_main
#include "usb-debug.c"
#undef main
int main(int argc, char **argv) {
    if (argc==4 && !strcmp(argv[1],"index-native")) {
        int apps=view_directory(AT_FDCWD,argv[2]);
        int view=app_view_open(apps,VIRTUA_VIEW);
        return apps<0 || view<0 || virtua_view_update(apps,view,argv[3]);
    }
    if (argc==5 && !strcmp(argv[1],"remove-native")) {
        int apps=view_directory(AT_FDCWD,argv[2]);
        return apps<0 || deployment_uninstall(apps,argv[3],strtoull(argv[4],NULL,10),DEBUG_APP_LINUX);
    }
    if (argc==5 && !strcmp(argv[1],"remove")) {
        int apps=view_directory(AT_FDCWD,argv[2]);
        return apps<0 || windows_uninstall(apps,argv[3],strtoull(argv[4],NULL,10));
    }
    if (argc != 8) return 2;
    struct debug_paths paths = { argv[2], argv[3], argv[4] };
    struct trust_paths trust = {argv[5], argv[6], argv[7], argv[4]};
    // Exercise the production return-to-serve path after an abandoned transfer.
    for (int attempt=0; attempt<2; ++attempt)
        serve(atoi(argv[1]), !strcmp(argv[2], "-") ? NULL : &paths, &trust);
    return 0;
}
''')
        subprocess.run([sys.executable, BOARD / "update-key-header.py", src.with_name("update-key.h")], check=True)
        cls.gadget = src.with_name("gadget")
        receiver = src.with_name("diamond-ota")
        receiver.write_text('''#!/bin/sh
if [ "$1" = deploy-data ]; then
    cat "$TEST_LAN" || exit 1
    exec sleep 8
fi
printf "receiver %s %s %s\\n" "$1" "$2" "$3"
''')
        receiver.chmod(0o700)
        cls.udc = src.with_name("udc")
        (cls.udc/"musb").mkdir(parents=True)
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-O2", "-I", cls.build.name, "-I", str(BOARD / "tools"),
                        f'-DDEBUG_UDC_DIR="{cls.udc}"', "-DDEBUG_RESUME_SECONDS=5",
                        f'-DUPDATE_CLIENT="{receiver}"', str(src), "-l:libsodium.so.23", "-o", str(cls.gadget)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.apps = self.base / "apps"
        self.files = self.base / "files"
        self.launch = self.base / "launcher"
        self.apps.mkdir(mode=0o755)
        self.files.mkdir()
        self.trust=self.base/"trusted"
        self.ready=self.base/"ready"
        self.ready.touch()
        self.env=patch.dict(os.environ, XDG_CONFIG_HOME=str(self.base/"host"))
        self.env.start()
        self.addCleanup(self.env.stop)
        self.start(self.files)
        if self._testMethodName.startswith("test_typed_"):
            # These PTY tests exercise real signature authentication and
            # framing without needing the separate Unix consent fixture.
            self.trust.mkdir(mode=0o700)
        elif self._testMethodName != "test_pairing":
            result=self.enroll()
            self.assertEqual(result.returncode,0,result.stderr)

    def start(self, files):
        master, slave = pty.openpty()
        # Host uses the normal serial connection on the slave. The device end
        # uses the master, which supports termios and poll like ttyGS0.
        self.port = os.ttyname(slave)
        self.slave = os.fdopen(slave, "rb", buffering=0)
        self.addCleanup(self.slave.close)
        os.set_blocking(master, False)
        self.proc = subprocess.Popen([self.gadget, str(master), files, self.apps, self.launch, self.trust, self.base/"temporary", self.ready],
                                     env=dict(os.environ, TEST_PANEL=str(self.base / "panel"),
                                              TEST_LAN=str(self.base / "lan.bin"),
                                              TEST_NO_SPACE=str(self.base / "no-space"),
                                              TEST_PAD=str(self.base / "pad.bin")),
                                     pass_fds=[master])
        os.close(master)
        self.addCleanup(self.stop)

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
        self.proc.wait(timeout=2)

    def cli(self, *args, check=True):
        return subprocess.run([sys.executable, str(CLIENT), "--port", self.port, *map(str, args)],
                              capture_output=True, check=check, timeout=15)

    def enroll(self, allow=True):
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as dashboard:
            dashboard.bind(str(self.launch))
            dashboard.settimeout(5)
            messages=[]
            def consent():
                data,peer=dashboard.recvfrom(256)
                messages.append(data.decode())
                dashboard.sendto(b"allow" if allow else b"deny",peer)
            worker=threading.Thread(target=consent)
            worker.start()
            try:
                result=self.cli("pair","--name","Studio Mac",check=False)
            finally:
                worker.join(6)
                self.launch.unlink()
            self.assertRegex(messages[0],r"^PAIR [0-9a-f]{24} Studio Mac$")
            fingerprint=messages[0].split()[1].upper()
            self.assertIn(fingerprint,result.stdout.decode().replace(" ",""))
            return result

    def login(self,ch):
        bridge.request(ch,"hello")
        bridge.authenticate(ch,bridge.request(ch,"capabilities").split())

    def test_pairing(self):
        self.assertNotEqual(self.cli("status",check=False).returncode,0)
        with bridge.connection(self.port) as ch:
            bridge.write_all(ch,b"MIXDBG/2 GET file\n")
            with self.assertRaisesRegex(bridge.CommandError,"Pair"):
                bridge.transfer_header(ch,b"OK")
            with self.assertRaises(bridge.CommandError):
                bridge.request(ch,"kernel")
        self.assertNotEqual(self.enroll(False).returncode,0)
        self.assertFalse(self.trust.exists())
        self.assertEqual(self.enroll().returncode,0)
        self.assertEqual(next(self.trust.iterdir()).read_text(),"Studio Mac")
        self.assertIn(b"VIRTUA",self.cli("status").stdout)
        self.assertIn(b"already paired",self.cli("pair").stdout)
        key,public=bridge.host_identity(False)
        with bridge.connection(self.port) as ch:
            nonce=bridge.request(ch,"challenge")
            proof=bridge.sign_challenge(key,bytes.fromhex(nonce))
            self.assertNotEqual(nonce,bridge.request(ch,"challenge"))
            with self.assertRaises(bridge.CommandError):
                bridge.request(ch,f"prove {public.hex()} {proof.hex()}")
            with self.assertRaises(bridge.CommandError):
                bridge.request(ch,"status")
        self.cli("unpair")
        self.assertNotEqual(self.cli("usb",check=False).returncode,0)
        self.ready.unlink()
        self.assertIn(b"for this boot",self.enroll().stdout)
        self.assertFalse(any(self.trust.iterdir()))
        self.assertIn(b"VIRTUA",self.cli("status").stdout)

    def test_ctw_requires_pairing_and_returns_to_debug(self):
        with bridge.connection(self.port) as ch:
            caps, namespace = bridge.greet(ch)
            self.assertIn("app-update-v1", caps)
            with self.assertRaisesRegex(bridge.CommandError, "Pair"):
                bridge.reply_command(ch, "CTW")
            bridge.authenticate(ch, caps, namespace=namespace)
            self.assertEqual(bridge.reply_command(ch, "CTW"), b"")
            expected = b"receiver receive j36-ultra arm\n"
            self.assertEqual(bridge.exact(ch, len(expected)), expected)
            self.assertIn("VIRTUA", bridge.request(ch, "status"))

    def test_resume_only_accepted_chunks_for_same_authenticated_package(self):
        data=self.elf()+bytes(range(256))*8192
        sig=hashlib.sha256(data).hexdigest()
        start=f"RBEGIN linux {sig} big"
        blob=f"PBLOB {len(data)} {sig}"
        first=data[:1<<20]
        def chunk(part, offset, bad_crc=False):
            bridge.send_command(ch,f"CHUNK {len(part)} {offset}")
            self.assertEqual(bridge.transfer_header(ch,b"READY"),0)
            bridge.write_all(ch,part+struct.pack("!I",zlib.crc32(part)^int(bad_crc)))
            self.assertEqual(bridge.transfer_header(ch,b"OK"),0)
        with bridge.connection(self.port,io_timeout=10) as ch:
            self.assertIn("resume-v1",bridge.greet(ch)[0])
            with self.assertRaisesRegex(bridge.CommandError, "Pair"):
                bridge.reply_command(ch,start)
            self.login(ch)
            bridge.reply_command(ch,start)
            self.assertEqual(bridge.reply_command(ch,blob),b"0")
            chunk(first,0)
            for command in ("CHUNK 4 1","CHUNK 1048577 1048576","PEND player","COMMIT player"):
                with self.assertRaises(bridge.CommandError):
                    bridge.reply_command(ch,command)
            with self.assertRaises(bridge.CommandError):
                chunk(b"bad!",len(first),bad_crc=True)
            self.assertFalse((self.apps/"big").exists())
            self.login(ch)
            bridge.reply_command(ch,start)
            self.assertEqual(bridge.reply_command(ch,blob),b"1048576")
            chunk(data[1<<20:2<<20],1<<20)
            chunk(data[2<<20:],2<<20)
            bridge.reply_command(ch,"PEND player")
            self.login(ch)
            bridge.reply_command(ch,start)
            self.assertEqual(bridge.reply_command(ch,f"REUSE {sig} player"),b"yes")
            bridge.reply_command(ch,"COMMIT player")
            self.assertEqual((self.apps/"big/player").read_bytes(),data)
            self.assertEqual(list(self.apps.glob(".mixdbg-pkg-*")),[])

            bridge.reply_command(ch,start)
            self.assertEqual(bridge.reply_command(ch,blob),b"0")
            chunk(first,0)
            self.login(ch)
            bridge.reply_command(ch,"RBEGIN linux "+"0"*64+" big")
            self.assertEqual(bridge.reply_command(ch,f"PBLOB 4 {sig}"),b"0")
            chunk(b"junk",0)
            with self.assertRaises(bridge.CommandError):
                bridge.reply_command(ch,"PEND player")
            self.assertEqual((self.apps/"big/player").read_bytes(),data)
            self.assertEqual(list(self.apps.glob(".mixdbg-pkg-*")),[])

    def test_host_recovers_mid_chunk_without_resending_prefix(self):
        src=self.base/"bundle"
        (src/"Content").mkdir(parents=True)
        data=bytes(range(251))*18000
        (src/"Content/romfs.bin").write_bytes(data)
        (src/"game").write_bytes(self.elf())
        offsets=[]
        send=bridge.send_chunk
        def interrupt(ch,offset,block,lan):
            offsets.append(offset)
            if len(offsets)==3:
                bridge.send_command(ch,f"CHUNK {len(block)} {offset}")
                bridge.transfer_header(ch,b"READY")
                bridge.write_all(ch,block[:12345])
                raise TimeoutError("injected write stall")
            send(ch,offset,block,lan)
        args=["diamond-debug","--port",self.port,"deploy",str(src),"game","--exec","game"]
        with patch.object(bridge,"send_chunk",interrupt), patch.object(bridge,"output"), patch.object(sys,"argv",args):
            bridge.main()
        self.assertEqual(offsets,[i<<20 for i in [0,1,2,2,3,4]])
        self.assertEqual((self.apps/"game/Content/romfs.bin").read_bytes(),data)
        self.assertEqual(list(self.apps.glob(".mixdbg-pkg-*")),[])

    def test_failed_chunk_or_space_check_discards_only_staging(self):
        original=self.apps/"app"
        original.write_bytes(b"original")
        with bridge.connection(self.port) as ch:
            self.login(ch)
            for fail_write in (False,True):
                bridge.reply_command(ch,"RBEGIN linux "+"a"*64+" app")
                bridge.reply_command(ch,"PBLOB 32 "+"b"*64)
                bridge.send_chunk(ch,0,b"prefix",None)
                if fail_write:
                    (self.base/"no-space").touch()
                    with self.assertRaisesRegex(bridge.CommandError,os.strerror(errno.ENOSPC)):
                        bridge.send_chunk(ch,6,b"overflow",None)
                else:
                    with self.assertRaises(bridge.CommandError):
                        bridge.reply_command(ch,"RABORT other")
                    bridge.reply_command(ch,"RABORT app")
                self.assertEqual(original.read_bytes(),b"original")
                self.assertEqual(list(self.apps.glob(".mixdbg-pkg-*")),[])

    def test_unclaimed_prefix_expires_while_idle(self):
        with bridge.connection(self.port) as ch:
            self.login(ch)
            bridge.reply_command(ch,"RBEGIN linux "+"a"*64+" app")
            bridge.reply_command(ch,"PBLOB 32 "+"b"*64)
            bridge.send_chunk(ch,0,b"prefix",None)
            bridge.request(ch,"hello")
            self.assertTrue(list(self.apps.glob(".mixdbg-pkg-*")))
            deadline=time.monotonic()+8
            while list(self.apps.glob(".mixdbg-pkg-*")):
                self.assertLess(time.monotonic(),deadline)
                time.sleep(.1)
            self.login(ch)
            self.assertIn("VIRTUA",bridge.request(ch,"status"))

    def test_lan_data_is_bound_to_paired_usb_package(self):
        speed = self.udc/"musb/current_speed"
        self.addCleanup(speed.unlink, missing_ok=True)
        data = self.elf() + bytes(range(256)) * 2048
        with bridge.connection(self.port) as ch:
            speed.write_text("high-speed\n")
            self.assertNotIn("lan-data-v1", bridge.greet(ch)[0])
            speed.write_text("full-speed\n")
            self.assertIn("lan-data-v1", bridge.greet(ch)[0])
            with self.assertRaisesRegex(bridge.CommandError, "Pair"):
                bridge.reply_command(ch, "LAN-DATA app")
            self.login(ch)
            bridge.reply_command(ch, "BEGIN app")
            with self.assertRaisesRegex(bridge.CommandError, "matching package"):
                bridge.reply_command(ch, "LAN-DATA other")
            offer = b"\x00\x05offer"
            (self.base/"lan.bin").write_bytes(offer + data + struct.pack("!I", zlib.crc32(data)))
            self.assertEqual(bridge.reply_command(ch, "LAN-DATA app"), b"offer")
            bridge.send_command(ch, f"LPUT {len(data)} player")
            self.assertEqual(bridge.transfer_header(ch, b"READY"), 0)
            self.assertEqual(bridge.transfer_header(ch, b"OK"), 0)
            bridge.reply_command(ch, "COMMIT player")
            self.assertEqual((self.apps/"app/player").read_bytes(), data)
            # An offer is scoped to one package. Neither the old data pipe nor
            # an incomplete payload can replace the committed application.
            bridge.reply_command(ch, "BEGIN app")
            with self.assertRaisesRegex(bridge.CommandError, "LAN data interrupted"):
                bridge.reply_command(ch, "LPUT 4 player")
            (self.base/"lan.bin").write_bytes(offer + b"oops" + bytes(4))
            bridge.reply_command(ch, "LAN-DATA app")
            bridge.send_command(ch, "LPUT 4 player")
            bridge.transfer_header(ch, b"READY")
            with self.assertRaises(bridge.CommandError):
                bridge.transfer_header(ch, b"OK")
            self.assertEqual((self.apps/"app/player").read_bytes(), data)

    def test_video_over_paired_usb(self):
        panel = self.base / "panel"
        panel.write_bytes(bytes(640 * 480 * 2))
        frame = self.cli("video").stdout
        self.assertEqual(len(frame), 4816)
        self.assertEqual(struct.unpack_from("<4sHHI", frame), (b"DVF1", 0, 600, 4800))
        with bridge.connection(self.port) as ch:
            caps, namespace = bridge.greet(ch)
            self.assertIn("video-dvf1", caps)
            self.assertIn("video-pad1", caps)
            self.assertIn("video-av1", caps)
            with self.assertRaisesRegex(bridge.CommandError, "Pair"):
                bridge.reply_command(ch, "VIDEO-AV-NEXT 1000000000000000")
            with self.assertRaisesRegex(bridge.CommandError, "Pair"):
                bridge.reply_command(ch, "VIDEO")
            bridge.authenticate(ch, caps, namespace=namespace)
            av = bridge.reply_command(ch, "VIDEO-AV")
            self.assertEqual(av, struct.pack("<II", len(frame), 0) + frame)
            self.assertEqual(bridge.reply_command(ch, "VIDEO-AV-NEXT"), bytes(8))
            for bad in ("ffffffffffffffff", "0000000080000000", "0011", "not a controller"):
                with self.assertRaisesRegex(bridge.CommandError, "controller"):
                    bridge.reply_command(ch, "VIDEO-AV-NEXT " + bad)
            self.assertEqual(bridge.reply_command(ch, "VIDEO"), frame)
            self.assertEqual(bridge.reply_command(ch, "VIDEO-NEXT"), b"")
            with panel.open("r+b") as fp:
                fp.seek(-2, os.SEEK_END)
                fp.write(b"\xff\xff")
            delta = bridge.reply_command(ch, "VIDEO-NEXT")
            self.assertEqual(struct.unpack_from("<4sHHI", delta), (b"DVF1", 1, 1, 12))
            self.assertEqual(struct.unpack_from("<6H", delta, 16), (599, 2, 511, 0, 1, 65535))
            self.assertEqual(zlib.adler32(delta[:12]+delta[16:]), struct.unpack_from("<I", delta, 12)[0])
            with panel.open("r+b") as fp:
                fp.write(b"\x00\x00\xff\xff" * (640 * 480 // 2))
            raw = bridge.reply_command(ch, "VIDEO-NEXT", 616816)
            self.assertEqual(len(raw), 616816)
            next(self.trust.iterdir()).unlink()
            with self.assertRaisesRegex(bridge.CommandError, "Pair"):
                bridge.reply_command(ch, "VIDEO-NEXT")

    def test_usb_input_during_blocked_frame(self):
        panel = self.base / "panel"
        panel.write_bytes(bytes(640 * 480 * 2))
        trace = self.base / "pad.bin"
        with bridge.connection(self.port) as ch:
            caps, namespace = bridge.greet(ch)
            self.assertIn("video-pad2", caps)
            with self.assertRaisesRegex(bridge.CommandError, "Pair"):
                bridge.reply_command(ch, "VIDEO-INPUT 1000000000000000")
            bridge.authenticate(ch, caps, namespace=namespace)
            bridge.reply_command(ch, "VIDEO-AV")
            with panel.open("r+b") as out:
                out.write(b"\0\0\xff\xff" * (640 * 480 // 2))
            bridge.send_command(ch, "VIDEO-AV-PULL")
            size = bridge.transfer_header(ch,b"OK")
            self.assertEqual(size, 616824)
            # The data will not fit in a PTY. The writer must be blocked on
            # the unread reply while both controller reports are applied.
            bridge.send_command(ch, "VIDEO-INPUT 1000000081000000")
            bridge.send_command(ch, "VIDEO-INPUT 0000000000000000")
            started = time.monotonic()
            while not trace.exists() or trace.stat().st_size < 16:
                self.assertLess(time.monotonic() - started, 1)
                time.sleep(.001)
            self.assertEqual(trace.read_bytes(), bytes.fromhex("1000000081000000") + bytes(8))
            bridge.send_command(ch,"VIDEO-INPUT")
            self.assertEqual(bridge.exact(ch,size)[8:12], b"DVF1")
            self.assertEqual(bridge.reply_command(ch,"VIDEO-AV-PULL"), bytes(8))
            with self.assertRaisesRegex(bridge.CommandError, "controller"):
                bridge.reply_command(ch,"VIDEO-INPUT 0000000080000000")
            next(self.trust.iterdir()).unlink()
            with self.assertRaisesRegex(bridge.CommandError, "Pair"):
                bridge.reply_command(ch,"VIDEO-INPUT 2000000000000000")
            self.assertEqual(trace.stat().st_size,16)

    def test_engine_discovery_and_control(self):
        device=json.loads(self.cli("devices","--json").stdout)[0]
        self.assertEqual((device["name"],device["platform"],device["architecture"]),("Virtua J36 Ultra","linux","armv7hf"))
        self.assertTrue(device["paired"])
        with bridge.connection(self.port) as ch:
            self.login(ch)
            cached=json.loads(self.cli("devices","--json").stdout)[0]
            self.assertTrue(cached["paired"] and cached["busy"])
            self.assertIn("VIRTUA",bridge.request(ch,"status"))
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as sdk:
            sdk.bind(str(self.launch))
            sdk.settimeout(6)
            def control():
                for expected,reply in [(b"APPSTATUS demo",b'OK {"running":true,"pid":42,"exit_code":null}'),(b"STOP demo",b"OK ")]:
                    data,addr=sdk.recvfrom(512)
                    sdk.sendto(reply if data==expected else b"wrong command",addr)
            worker=threading.Thread(target=control)
            worker.start()
            try:
                self.assertEqual(json.loads(self.cli("app-status","demo","--json").stdout)["pid"],42)
                self.cli("stop","demo")
            finally:
                worker.join(7)

    def test_directories_and_packages(self):
        src=self.base/"bundle"
        (src/"bin").mkdir(parents=True)
        (src/"data"/"empty").mkdir(parents=True)
        asset=src/"data"/"a b"
        asset.write_bytes(b"package asset")
        elf=src/"bin"/"player"
        elf.write_bytes(self.elf())
        self.cli("push",src,"copy/test")
        self.assertTrue((self.files/"copy/test/data/empty").is_dir())
        self.assertEqual((self.files/"copy/test/data/a b").read_bytes(),asset.read_bytes())
        self.cli("deploy",elf,"app")
        self.cli("deploy",src,"app","--exec","bin/player")
        installed=self.apps/"app"
        self.assertEqual((installed/".mixdbg-entry").read_text(),"bin/player")
        self.assertEqual((installed/"bin/player").stat().st_mode & 0o777,0o555)
        self.assertEqual((installed/"data/a b").read_bytes(),b"package asset")
        asset.write_bytes(b"generation two")
        dirfd=os.open(installed,os.O_DIRECTORY)
        try:
            fcntl.flock(dirfd,fcntl.LOCK_SH)
            self.assertNotEqual(self.cli("deploy",src,"app","--exec","bin/player",check=False).returncode,0)
        finally:
            os.close(dirfd)
        elf.write_bytes(b"bad elf")
        self.assertNotEqual(self.cli("deploy",src,"app","--exec","bin/player",check=False).returncode,0)
        self.assertEqual((installed/"data/a b").read_bytes(),b"package asset")
        elf.write_bytes(self.elf())
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as dashboard, contextlib.ExitStack() as cleanup:
            lock=os.open(installed,os.O_DIRECTORY)
            cleanup.callback(os.close,lock)
            fcntl.flock(lock,fcntl.LOCK_SH)
            dashboard.bind(str(self.launch))
            dashboard.settimeout(5)
            messages=[]
            def release():
                data,peer=dashboard.recvfrom(128)
                messages.append(data)
                fcntl.flock(lock,fcntl.LOCK_UN)
                dashboard.sendto(b"OK ",peer)
            worker=threading.Thread(target=release)
            worker.start()
            try:
                self.cli("deploy",src,"app","--exec","bin/player")
            finally:
                worker.join(6)
                self.launch.unlink()
            self.assertEqual(messages,[b"STOP app"])
        self.assertEqual((installed/"data/a b").read_bytes(),b"generation two")
        (src/"unsafe").symlink_to(self.base)
        self.assertNotEqual(self.cli("push",src,"copy",check=False).returncode,0)
        (src/"unsafe").unlink()
        self.assertNotEqual(self.cli("deploy",src,"app","--exec","../outside",check=False).returncode,0)
        self.cli("deploy",elf,"app")
        self.assertEqual(installed.read_bytes(),self.elf())
        self.assertEqual(list(self.apps.iterdir()),[installed])

    @staticmethod
    def elf():
        if os.environ.get("DIAMOND_TEST_APP"):
            return Path(os.environ["DIAMOND_TEST_APP"]).read_bytes()
        header=struct.pack("<16sHHIIIIIHHHHHH",b"\x7fELF\x01\x01\x01",2,40,1,0x1000,52,0,0,52,32,1,0,0,0)
        return header+struct.pack("<8I",1,0,0x1000,0,84,84,5,4)

    def test_flash_diagnostics(self):
        self.stop()
        self.start("-")
        self.assertIn(b"VIRTUA", self.cli("status").stdout)
        self.assertIn(b"app storage is offline", self.cli("run", "demo", check=False).stderr)
        with bridge.connection(self.port) as ch:
            self.login(ch)
            bridge.write_all(ch, b"MIXDBG/2 PUT 1 file\n")
            with self.assertRaisesRegex(bridge.CommandError, "storage is offline"):
                bridge.transfer_header(ch, b"READY")
        self.assertEqual(list(self.files.iterdir()), [])

    def test_files(self):
        src = self.base / "input"
        dst = self.base / "download"
        # Valid binary payloads can contain command text across block boundaries.
        for payload in [b"", bytes(range(256)) * 8193, b"MIXDBG/1 hello\n" * 3000, b"short replacement\x00\n"]:
            src.write_bytes(payload)
            self.cli("push", src, "folder with space/test.bin")
            self.cli("pull", "folder with space/test.bin", dst)
            self.assertEqual(dst.read_bytes(), payload)
        self.assertNotEqual(self.cli("pull", "missing", dst, check=False).returncode, 0)
        self.assertEqual(dst.read_bytes(), payload)
        os.symlink(self.base, self.files / "alias")
        for remote in ["../secret", "/outside", "alias/input", "folder/../escape", "alias"]:
            self.assertNotEqual(self.cli("pull", remote, dst, check=False).returncode, 0)
        self.assertNotEqual(self.cli("push", src, "alias/outside", check=False).returncode, 0)
        self.assertFalse((self.base / "outside").exists())
        self.assertIn(b"VIRTUA", self.cli("status").stdout)

    def test_typed_existing_power_deployment_is_indexed_without_exporting_settings(self):
        key = "power-ReganX-123456789abc"
        game = self.apps / key
        content = game / "Content"
        content.mkdir(parents=True)
        (game / ".mixdbg-entry").write_text("Power Game")
        (game / "Power Game").write_bytes(self.elf())
        title = 'ReganX "Démo"'
        (content / "game.settings").write_text(json.dumps({
            "other": [{"gameName":"wrong", "nickname":"\"gameName\": \"bad\""}],
            "gameName":title, "licensing":{"key":"private"}
        }))
        tile = self.apps / ".virtua" / key
        def index():
            subprocess.run([self.gadget, "index-native", self.apps, key], check=True)
        index()
        self.assertEqual(set(p.name for p in tile.iterdir()), {".mixdbg-entry", ".mixdbg-title"})
        label = tile / ".mixdbg-title"
        self.assertEqual(json.loads(label.read_text()), title)
        label.unlink()  # Previously indexed by a build without metadata.
        index()
        self.assertEqual(json.loads(label.read_text()), title)
        label.unlink()
        (content / "game.settings").unlink()
        (game / "secret").write_text('{"gameName":"private"}')
        (content / "game.settings").symlink_to(game / "secret")
        index()
        self.assertFalse(label.exists())
        # A Power Engine Play export may already be installed when the
        # dashboard gains support for its Content artwork.
        art = tile / "icon.png"
        icon = content / "PowerGameIcon.png"
        icon.symlink_to(game / "secret")
        index()
        self.assertFalse(art.exists())
        icon.unlink()
        icon.write_bytes(b"x" * (2 * 1024 * 1024 + 1))
        index()
        self.assertTrue(art.samefile(icon))
        self.assertFalse((tile / "Content").exists())
        self.assertEqual((tile / ".mixdbg-entry").stat().st_ino, (game / ".mixdbg-entry").stat().st_ino)

    def test_embedded_virtua_player_publishes_only_its_icon(self):
        player = self.apps / "power-demo"
        player.write_bytes(self.elf())
        image = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", 64, 64)
        with zipfile.ZipFile(player, "a") as archive:
            archive.writestr("icon.png", image)
            archive.writestr("Content/icon.png", b"project asset")
            archive.writestr("PowerGame", b"private")
        subprocess.run([self.gadget, "index-native", self.apps, player.name], check=True)
        tile = self.apps / ".virtua" / player.name
        self.assertEqual({p.name for p in tile.iterdir()}, {".mixdbg-entry", "icon.png"})
        self.assertEqual((tile / "icon.png").read_bytes(), image)
        self.assertFalse(player.samefile(tile / "icon.png"))

    def test_native_single_binary_uses_a_private_generation_marker(self):
        (self.apps/".windows").mkdir(mode=0o755)
        (self.apps/".virtua").mkdir(mode=0o755)
        elf = self.base / "single"
        elf.write_bytes(self.elf())
        marker = self.apps / ".virtua/tool/.mixdbg-entry"
        def remove(generation):
            return subprocess.run([self.gadget, "remove-native", self.apps, "tool", str(generation)]).returncode
        self.cli("deploy", elf, "tool")
        self.assertTrue(marker.read_bytes().startswith(b"single "))
        self.assertFalse(marker.samefile(self.apps / "tool"))
        generation = marker.stat().st_ino
        self.cli("deploy", elf, "tool")
        self.assertNotEqual(remove(generation), 0)
        self.assertEqual(remove(marker.stat().st_ino), 0)
        self.assertFalse((self.apps / "tool").exists())
        self.assertFalse(marker.parent.exists())

    def test_native_tile_exposes_only_current_artwork_and_generation(self):
        # The launcher creates its read-only views on first open.
        (self.apps/".windows").mkdir(mode=0o755)
        (self.apps/".virtua").mkdir(mode=0o755)
        game = self.base / "project"
        game.mkdir()
        (game / "run").write_bytes(self.elf())
        (game / "private").write_bytes(b"payload")
        (game / "icon.png").write_bytes(b"cover")
        (game / "Content").mkdir()
        settings = game / "Content/game.settings"
        settings.write_text('{"gameName":"Power Game"}')
        self.cli("deploy", game, "demo", "--exec", "run")
        tile = self.apps / ".virtua/demo"
        self.assertEqual(set(p.name for p in tile.iterdir()), {".mixdbg-entry", "icon.png", ".mixdbg-title"})
        self.assertEqual(json.loads((tile / ".mixdbg-title").read_text()), "Power Game")
        self.assertTrue((tile / "icon.png").samefile(self.apps / "demo/icon.png"))
        original = (tile / ".mixdbg-entry").stat().st_ino
        (game / "icon.png").unlink()
        settings.write_text('{"gameName":"ReganX"}')
        self.cli("deploy", game, "demo", "--exec", "run")
        self.assertFalse((tile / "icon.png").exists())
        self.assertEqual(json.loads((tile / ".mixdbg-title").read_text()), "ReganX")
        def remove(inode):
            return subprocess.run([self.gadget, "remove-native", self.apps, "demo", str(inode)]).returncode
        self.assertNotEqual(remove(original), 0)
        self.assertEqual(remove((tile / ".mixdbg-entry").stat().st_ino), 0)
        self.assertFalse((self.apps / "demo").exists())
        self.assertFalse(tile.exists())

    def test_manifest_deploy_reuses_and_removes(self):
        project=self.base/"project"
        project.mkdir()
        (project/"entry").write_bytes(self.elf())
        (project/"old").write_bytes(b"retired")
        (project/"asset").write_bytes(b"first")
        def deploy():
            return self.cli("deploy",project,"demo","--exec","entry").stdout
        deploy()
        installed=self.apps/"demo"
        inode=(installed/"entry").stat().st_ino
        self.assertIn(b"0 bytes transferred",deploy())
        (project/"old").unlink()
        (project/"asset").write_bytes(b"updated")
        self.assertIn(b"transferred 7 file bytes",deploy())
        self.assertEqual((installed/"entry").stat().st_ino,inode)
        self.assertFalse((installed/"old").exists())
        self.assertEqual((installed/"asset").read_bytes(),b"updated")

    def test_upload_integrity(self):
        current = self.files / "kept"
        current.write_bytes(b"old")
        with bridge.connection(self.port) as ch:
            self.login(ch)
            bridge.write_all(ch, b"MIXDBG/2 PUT 4 kept\n")
            self.assertEqual(bridge.transfer_header(ch, b"READY"), 0)
            bridge.write_all(ch, b"data\x00\x00\x00\x00")
            with self.assertRaises(bridge.CommandError):
                bridge.transfer_header(ch, b"OK")
            bridge.write_all(ch, b"MIXDBG/2 PUT 103 kept\n")
            self.assertEqual(bridge.transfer_header(ch, b"READY"), 0)
            bridge.write_all(ch, b"partial")
            self.stop()
        self.assertEqual(current.read_bytes(), b"old")
        self.assertEqual(list(self.files.iterdir()), [current])

    def test_abandoned_block_expires_despite_host_probes(self):
        with bridge.connection(self.port) as ch:
            self.login(ch)
            bridge.reply_command(ch, "BEGIN demo")
            bridge.send_command(ch, "PPUT 65536 entry")
            self.assertEqual(bridge.transfer_header(ch, b"READY"), 0)
            bridge.write_all(ch, bytes(32768) + b"partial")
            # Each greeting is binary input until the second block expires.
            for _ in range(4):
                time.sleep(2)
                bridge.write_all(ch, b"MIXDBG/1 hello\n")
            time.sleep(3)
            with self.assertRaises(bridge.CommandError):
                bridge.request(ch, "status")
            self.assertEqual(list(self.apps.iterdir()), [])
            self.login(ch)
            self.assertIn("VIRTUA", bridge.request(ch, "status"))

    def test_disconnect_during_payload_discards_staging_promptly(self):
        with bridge.connection(self.port) as ch:
            self.login(ch)
            bridge.reply_command(ch, "BEGIN demo")
            bridge.send_command(ch, "PPUT 32768 entry")
            self.assertEqual(bridge.transfer_header(ch, b"READY"), 0)
            bridge.write_all(ch, b"partial")
            self.slave.close()
        self.assertEqual(self.proc.wait(timeout=2), 0)
        self.assertEqual(list(self.apps.iterdir()), [])

    def test_dashboard_timeout_does_not_return_previous_errno(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as dashboard, bridge.connection(self.port, io_timeout=5) as ch:
            dashboard.bind(str(self.launch))
            self.login(ch)
            with self.assertRaises(bridge.CommandError):
                bridge.request(ch, "invalid")
            with self.assertRaises(bridge.CommandError) as error:
                bridge.reply_command(ch, "LOG demo latest stderr 0")
            self.assertEqual(str(error.exception), os.strerror(errno.ETIMEDOUT))
            self.assertIn("VIRTUA", bridge.request(ch, "status"))

    def preapprove_fixture_key(self):
        _,public=bridge.host_identity(True)
        record=self.trust/public.hex()
        with open(record,"x",opener=lambda path, flags: os.open(path,flags,0o600)) as f:
            f.write("PTY fixture")

    @staticmethod
    def fp_exe(machine=0x014c):
        # Minimal typed transport fixture, not a guest executable.
        image=bytearray(384)
        image[:2]=b"MZ"
        struct.pack_into("<I",image,60,96)
        image[96:100]=b"PE\0\0"
        struct.pack_into("<HH",image,100,machine,1)
        struct.pack_into("<HHH",image,116,96,2,0x010b)
        return image

    def test_typed_apkm_preserves_the_complete_archive(self):
        bundle = self.base/"example.apkm"
        with zipfile.ZipFile(bundle,"w") as app:
            app.writestr("base.apk",b"base")
            app.writestr("split_config.armeabi_v7a.apk",b"armv7")
            app.writestr("split_config.arm64_v8a.apk",b"arm64")
        self.preapprove_fixture_key()
        self.cli("deploy",bundle,"example")
        installed=self.apps/"example"
        self.assertEqual((installed/".mixdbg-kind").read_text(),"apk\n")
        self.assertEqual((installed/"example.apkm").read_bytes(),bundle.read_bytes())

    def test_typed_app_store_requires_pairing_and_preserves_old_generations(self):
        apk=self.base/"sample.apk"
        with zipfile.ZipFile(apk,"w") as app:
            app.writestr("AndroidManifest.xml","package-fixture")
            app.writestr("classes.dex","fixture")
        bridge.host_identity(True)
        self.assertNotEqual(self.cli("deploy",apk,"android.demo",check=False).returncode,0)
        self.assertFalse((self.apps/"android.demo").exists())
        self.preapprove_fixture_key()
        with bridge.connection(self.port) as ch:
            caps, namespace=bridge.greet(ch)
            self.assertIn("typed-apps-v1",caps)
            bridge.authenticate(ch,caps,namespace=namespace)
        self.cli("deploy",apk,"android.demo")
        installed=self.apps/"android.demo"
        self.assertEqual((installed/".mixdbg-kind").read_text(),"apk\n")
        self.assertEqual((installed/".mixdbg-entry").read_text(),"sample.apk")
        self.assertEqual((installed/"sample.apk").read_bytes(),apk.read_bytes())
        self.assertIn(b"up to date",self.cli("deploy",apk,"android.demo").stdout)
        with zipfile.ZipFile(apk,"w") as app:
            app.writestr("arbitrary.txt","not an APK")
        before=(installed/"sample.apk").read_bytes()
        self.assertNotEqual(self.cli("deploy",apk,"android.demo",check=False).returncode,0)
        self.assertEqual((installed/"sample.apk").read_bytes(),before)

    def test_typed_windows_folder_and_x64_rejection(self):
        self.preapprove_fixture_key()
        package=self.base/"portable"
        package.mkdir()
        exe=package/"test.exe"
        exe.write_bytes(self.fp_exe())
        (package/"asset.txt").write_bytes(b"asset")
        self.cli("deploy",package,"desktop.demo","--exec","test.exe")
        stored=self.apps/"desktop.demo"
        self.assertEqual((stored/".mixdbg-kind").read_text(),"windows\n")
        self.assertEqual((stored/"asset.txt").read_bytes(),b"asset")
        (package/"bin").mkdir()
        (package/"bin"/"play.exe").write_bytes(self.fp_exe())
        self.assertNotEqual(self.cli("install",package,"win.game",check=False).returncode,0)
        self.cli("install",package,"win.game","--exec","bin/play.exe")
        self.assertEqual((self.apps/"win.game"/".mixdbg-entry").read_text(),"bin/play.exe")
        self.assertEqual((self.apps/"win.game"/"asset.txt").read_bytes(),b"asset")
        # A live Windows launcher sees a completed generation and all its
        # companion files, without making another copy of the payload.
        view = self.apps/".windows"/"win.game"
        self.assertTrue((view/"bin/play.exe").samefile(self.apps/"win.game/bin/play.exe"))
        self.assertEqual((view/".mixdbg-entry").read_text(), "bin/play.exe")
        self.assertEqual((view/"asset.txt").read_bytes(), b"asset")
        generation = (view/".mixdbg-entry").stat().st_ino
        def uninstall(inode):
            return subprocess.run([self.gadget, "remove", self.apps, "win.game", str(inode)]).returncode
        (package/"asset.txt").write_bytes(b"updated")
        lease = os.open(view, os.O_DIRECTORY)
        try:
            fcntl.flock(lease, fcntl.LOCK_SH)
            self.assertNotEqual(uninstall(generation), 0)
            self.assertNotEqual(self.cli("install",package,"win.game","--exec","bin/play.exe",check=False).returncode,0)
            self.assertEqual((view/"asset.txt").read_bytes(), b"asset")
        finally:
            os.close(lease)
        self.cli("install",package,"win.game","--exec","bin/play.exe")
        self.assertEqual((view/"asset.txt").read_bytes(), b"updated")
        self.assertNotEqual(uninstall(generation), 0)
        self.assertEqual(uninstall((view/".mixdbg-entry").stat().st_ino), 0)
        self.assertFalse(view.exists())
        self.assertFalse((self.apps/"win.game").exists())
        self.assertTrue((self.apps/"desktop.demo/test.exe").is_file())
        native = self.base/"native"
        native.write_bytes(self.elf())
        self.cli("deploy", native, "win.game")
        self.assertFalse(view.exists())
        exe.write_bytes(self.fp_exe(0x8664))
        self.assertNotEqual(self.cli("deploy",exe,"desktop.demo",check=False).returncode,0)
        self.assertEqual((stored/"test.exe").read_bytes(),self.fp_exe())
        with bridge.connection(self.port) as ch:
            self.login(ch)
            with self.assertRaisesRegex(bridge.CommandError,"invalid"):
                bridge.reply_command(ch,"INSTALLAPK desktop.demo")

    def test_deploy_and_launch(self):
        exe = self.base / "hello"
        exe.write_bytes(self.elf())
        self.cli("deploy", exe, "hello")
        installed = self.apps / "hello"
        self.assertEqual(installed.read_bytes(), exe.read_bytes())
        self.assertEqual(installed.stat().st_mode & 0o777, 0o555)
        exe.write_text("not an ARM app")
        self.assertNotEqual(self.cli("deploy", exe, "hello", check=False).returncode, 0)
        self.assertTrue(installed.read_bytes().startswith(b"\x7fELF"))
        self.assertNotEqual(self.cli("deploy", exe, "../hello", check=False).returncode, 0)
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.bind(str(self.launch))
            sock.settimeout(5)
            def dashboard():
                for request in (b"START hello",b"STARTV hello 2d2d6465627567 612062 "):
                    data,peer=sock.recvfrom(256)
                    sock.sendto(b"OK 0123456789abcdef" if data==request else b"wrong ID",peer)
            worker = threading.Thread(target=dashboard)
            worker.start()
            try:
                self.assertEqual(self.cli("run", "hello").stdout, b"Queued hello (0123456789abcdef)\n")
                self.cli("run","hello","--arg=--debug","--arg=a b","--arg=")
            finally:
                worker.join(6)
        self.assertNotEqual(self.cli("run", "missing", check=False).returncode, 0)

    @unittest.skipUnless(all(os.environ.get(k) for k in ("DISPLAY", "DIAMOND_TEST_APP", "DIAMOND_QEMU_SYSROOT")),
                         "requires an ARM GUI executable, its sysroot and a running X server")
    def test_gui_round_trip(self):
        example = BOARD / "examples" / "usb-debug"
        package=self.base/"gui"
        (package/"bin").mkdir(parents=True)
        shutil.copy(os.environ["DIAMOND_TEST_APP"],package/"bin/demo")
        shutil.copy(example/"message.txt",package/"message.txt")
        self.cli("push",package,"assets")
        self.cli("deploy",package,"demo","--exec","bin/demo")
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as launcher:
            launcher.bind(str(self.launch))
            launcher.settimeout(10)
            children=[]
            def launch():
                request,peer=launcher.recvfrom(128)
                if request!=b"START demo":
                    launcher.sendto(b"unknown app",peer)
                    return
                root=self.apps/"demo"
                prog=root/(root/".mixdbg-entry").read_text()
                process=subprocess.Popen(["qemu-arm-static","-L",os.environ["DIAMOND_QEMU_SYSROOT"],prog],
                    cwd=root,env=dict(os.environ,DIAMOND_EXCHANGE=str(self.files)),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                children.append(process)
                launcher.sendto(b"OK abcdef0123456789",peer)
                for channel in ("stdout","stderr"):
                    message,peer=launcher.recvfrom(256)
                    if message != f"LOG demo abcdef0123456789 {channel} 0".encode():
                        launcher.sendto(b"Bad cursor",peer)
                        break
                    data=getattr(process,channel).readline()
                    launcher.sendto(b"OK abcdef0123456789 0 closed\n"+data,peer)
            worker=threading.Thread(target=launch)
            worker.start()
            try:
                run=self.cli("run","demo","--follow")
                self.assertIn(b"Displayed:",run.stdout)
                self.assertIn(b"Frame presented",run.stderr)
                deadline = time.monotonic() + 20
                expected = (example / "expected-result.txt").read_bytes()
                while time.monotonic() < deadline:
                    result = self.files / "result.txt"
                    if result.exists() and result.read_bytes() == expected:
                        break
                    time.sleep(.05)
                local = self.base / "result.txt"
                self.cli("pull", "result.txt", local)
                self.assertEqual(local.read_bytes(), expected)
            finally:
                worker.join(6)
                for process in children:
                    process.terminate()
                    process.wait(timeout=5)
                    process.stdout.close()
                    process.stderr.close()


if __name__ == "__main__":
    unittest.main()
