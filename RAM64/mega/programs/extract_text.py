import struct,sys
from pathlib import Path
b=Path(sys.argv[1]).read_bytes()
assert b[:4]==bytes.fromhex("cffaedfe")
p=32
for _ in range(struct.unpack_from("<I",b,16)[0]):
    cmd,n=struct.unpack_from("<II",b,p)
    if cmd==0x19:
        for i in range(struct.unpack_from("<I",b,p+64)[0]):
            s=p+72+80*i
            if b[s:s+16].split(b"\0")[0]==b"__text":
                size,off=struct.unpack_from("<QI",b,s+40)
                assert struct.unpack_from("<I",b,s+60)[0]==0
                Path(sys.argv[2]).write_bytes(b[off:off+size]);sys.exit(0)
    p+=n
raise SystemExit("No __text")
