"""Exercise both menus, boot-local records and the LAN worker without hardware."""
import os
import json
import hashlib
import shutil
import struct
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import build
import layout
import memory_map
import panel


class Panel(unittest.TestCase):
    @unittest.skipUnless(shutil.which('qemu-system-arm') and shutil.which(build.SYS[0]),
                         'ARM tools required')
    def test_arm_cold_settings(self):
        for board,name in enumerate(('j36-ultra','alcatel-pixi7'),1):
            with self.subTest(board=name), tempfile.TemporaryDirectory() as tmp:
                folder=layout.BOARDS/name
                image=folder/'boot.img'
                if not image.exists():
                    self.skipTest('run make pack first')
                expected=json.loads((folder/'image.json').read_text())['panel']['sha256']
                stages=(layout.STAGE/'flash'/name,layout.STAGE/name)
                out=next((p for p in stages if (p/'panel.elf').exists() and
                          hashlib.sha256((p/'panel.bin').read_bytes()).hexdigest()==expected),None)
                self.assertIsNotNone(out,'missing matching panel.elf for the packed board')
                symbols=subprocess.check_output([build.PREFIX+'nm',out/'panel.elf'],text=True)
                required={'hw_init','sample_key','ticks_ms','sector','prefs','memcpy','memcmp','memset'}
                if board==1:
                    required.update(('strchr','strlen','strcmp','strncmp','strstr'))
                locations=[f'-DADDR_{label}=0x{addr}u'
                           for addr,_,label in map(str.split,symbols.splitlines()) if label in required]
                self.assertEqual(len(locations),len(required))
                probe=Path(tmp)/'probe.elf'
                build.run(*build.SYS,'-mno-unaligned-access',f'-DBOARD={board}',
                          f'-DIMAGE_SIZE={image.stat().st_size}u',*locations,'-I',out,
                          '-I',panel.SRC,'-I',panel.MVII/'wifi','-Ttext=0x40400000',
                          '-Wl,-e,_start',ROOT/'tests/panel_arm.c','-o',probe)
                result=subprocess.run(['qemu-system-arm','-M','virt','-cpu','cortex-a7',
                    '-m','1104M','-display','none','-monitor','none','-serial','none',
                    '-semihosting-config','enable=on,target=native','-kernel',probe,
                    '-device',f'loader,file={image},addr=0x40600000,force-raw=on'],timeout=12)
                self.assertEqual(result.returncode,0,'ARM exception' if result.returncode==255 else
                                 f'panel_arm.c check failed on line {result.returncode}')

    def check_c(self, board, source, *args):
        wifi=ROOT.parent/'MVII/wifi'
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            panel.display_data(out, pixi=board==2)
            cmd=[os.environ.get('CC','cc'),'-std=c11','-Wall','-Wextra','-Werror','-O2',
                 '-I',wifi,'-I',panel.SRC,'-I',out,f'-DBOARD={board}',
                 ROOT/'tests'/source,'-o',out/'test']
            if source in ('network.c','wifi.c'):
                cmd.append(wifi/'mt6592_wifi_crypto.c')
            subprocess.run(cmd,check=True)
            subprocess.run([out/'test',*args],check=True)

    def test_controls_and_settings(self):
        for board,name in enumerate(('j36-ultra','alcatel-pixi7'),1):
            boot=layout.BOARDS/name/'boot.img'
            if not boot.exists():
                self.skipTest('run make pack first')
            with self.subTest(name=name):
                self.check_c(board,'panel.c',boot)

    def test_pixi_radio(self):
        self.check_c(2,'pixi_radio.c')

    def test_pixi_redraw(self):
        self.check_c(2,'pixi_draw.c')

    def test_dns_sd(self):
        self.check_c(1,'discovery.c')

    def test_protocol(self):
        self.check_c(1,'network.c')

    def test_provisioning(self):
        for board,name in enumerate(('j36-ultra','alcatel-pixi7'),1):
            folder=layout.BOARDS/name
            if not (folder/'boot.img').exists():
                self.skipTest('run make pack first')
            image=bytearray((folder/'boot.img').read_bytes())
            info=json.loads((folder/'image.json').read_text())['panel']
            panel.validate(image,board,info,memory_map.RESERVED[board])
            k,_,rd=struct.unpack_from('<III',image,8)
            start=2048+((k+2047)&~2047)
            for pos in (start+1100 if board==1 else 2048+k-32,start+rd,start+rd+1023):
                image[pos]^=1
                with self.assertRaises(ValueError):
                    panel.validate(image,board,info,memory_map.RESERVED[board])
                image[pos]^=1

    def test_wifi(self):
        self.check_c(1,'wifi.c')
