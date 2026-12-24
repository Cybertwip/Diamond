"""Independent smoke check of the assembled machine code using previous Python capacitor model.
This does NOT compile or test the Rust implementation."""
from pathlib import Path
from reference_ram import RAM,Config
ROOT=Path(__file__).resolve().parent.parent

def step(arch,b,regs,ram):
    if arch=='arm64':
        w=int.from_bytes(b[:4],'little');rd=w&31;rn=(w>>5)&31
        if w==0xd65f03c0:return 4,True
        if w&0x7f800000==0x52800000:regs[rd]=((w>>5)&0xffff)<<(((w>>21)&3)*16)
        elif w&0x3f800000==0x11000000:regs[rd]=regs[rn]+((w>>10)&0xfff)
        elif w&0xffc00000==0xf9000000:ram.write_bits(regs[rn]*8,64,regs[rd])
        elif w&0xffc00000==0xf9400000:regs[rd]=ram.read_bits(regs[rn]*8,64)
        else:raise ValueError(hex(w))
        return 4,False
    if b[0]==0xc3:return 1,True
    if b[0]==0xb8:regs[0]=int.from_bytes(b[1:5],'little');return 5,False
    if b[:2]==bytes.fromhex('83 c0'):regs[0]=(regs[0]+b[2])&0xffffffff;return 3,False
    if b[:2]==bytes.fromhex('31 c9'):regs[1]=0;return 2,False
    if b[:3]==bytes.fromhex('48 89 01'):ram.write_bits(regs[1]*8,64,regs[0]);return 3,False
    if b[:3]==bytes.fromhex('48 8b 11'):regs[2]=ram.read_bits(regs[1]*8,64);return 3,False
    raise ValueError(b.hex())

def run(arch,kind,mode,cfg):
    code=(ROOT/'programs'/f'{arch}_{kind}.bin').read_bytes()
    ram=RAM(cfg);regs=[0]*32;pc=0
    if mode=='resident':
        assert len(code)<=8
        ram.write_bits(0,64,int.from_bytes(code,'little'))
    for _ in range(20):
        n=min(4 if arch=='arm64' else 8,len(code)-pc)
        assert n>0
        if mode=='resident':b=ram.read_bits(pc*8,n*8).to_bytes(n,'little')
        elif mode=='stream':
            ram.write_bits(0,64,int.from_bytes(code[pc:pc+n],'little'))
            ram.advance(.2)
            b=ram.read_bits(0,n*8).to_bytes(n,'little')
        else:b=code[pc:pc+n]
        consumed,halt=step(arch,b,regs,ram);pc+=consumed;ram.advance(.2)
        if halt:break
    else:raise AssertionError('no halt')
    expected=42 if kind=='return42' else 12
    assert regs[0]==expected
    if mode=='data':assert regs[2]==12 and ram.read_bits(0,64)==12
    print(f'PASS reference {cfg.count:2} caps | {arch:7} | {mode:8} | {len(code):2} bytes | return={regs[0]} | RAM={ram.peek_word():016X}')

if __name__=='__main__':
    for cfg in [Config(),Config(bits=10,adc_bits=16,dac_bits=16,noise_mv=.1,leakage_na=.2,refresh_s=.15)]:
        for arch in ['arm64','x86_64']:
            for kind,mode in [('return42','resident'),('arithmetic','stream'),('data','data')]:run(arch,kind,mode,cfg)
