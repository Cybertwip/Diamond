"""Exercise both menus, boot-local records and the LAN worker without hardware."""
import os
import json
import struct
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import layout
import memory_map
import panel


class Panel(unittest.TestCase):
    def check_c(self, board, source, *args):
        wifi=ROOT.parent/'MVII/wifi'
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            panel.display_data(out)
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
            for pos in (start+1100,start+rd,start+rd+1023):
                image[pos]^=1
                with self.assertRaises(ValueError):
                    panel.validate(image,board,info,memory_map.RESERVED[board])
                image[pos]^=1

    def test_wifi(self):
        self.check_c(1,'wifi.c')
