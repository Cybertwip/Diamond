"""Independent execution of the actual ARM64/x86-64 instruction bytes through the Python analog model.
This tests the binary and the intended memory protocol; not the Rust executable.
"""
from pathlib import Path
from reference_ram import RAM,Config
import csv
ROOT=Path(__file__).resolve().parent.parent

def run(arch, corrupt=False):
    code=(ROOT/'programs'/f'{arch}_hola_mundo.bin').read_bytes()
    ram=RAM(Config()); regs=[0]*3; output=bytearray(); pc=0; trace=[]; changed=False
    def log(event):
        trace.append([len(trace),event,pc,round(ram.t,6),ram.peek_word().to_bytes(8,'little').hex(' '),output.decode('utf-8',errors='replace').replace('\n','\\n'),*[round(v,6) for v in ram.v]])
    def delay():ram.advance(.18)
    for _ in range(100):
        assert 0<=pc<len(code)
        n=min(4 if arch=='arm64' else 8,len(code)-pc)
        ram.write_bits(0,64,int.from_bytes(code[pc:pc+n],'little'));log('FETCH WRITE');delay()
        b=ram.read_bits(0,n*8).to_bytes(n,'little');log('FETCH READ');delay()
        trap=False
        if arch=='arm64':
            w=int.from_bytes(b,'little');rd=w&31;shift=((w>>21)&3)*16;imm=((w>>5)&65535)<<shift
            if w==0xd65f03c0:log('HALT');break
            if w==0xd4000c81:trap=True
            elif w&0x7f800000==0x52800000:regs[rd]=imm
            elif w&0x7f800000==0x72800000:regs[rd]=(regs[rd]&~(65535<<shift))|imm
            else:raise ValueError(f'unknown ARM opcode {w:#x}')
            pc+=4
        else:
            if b[0]==0xc3:log('HALT');break
            if b[:2]==b'\x0f\x05':trap=True;pc+=2
            elif 0xb8<=b[0]<=0xba:regs[b[0]-0xb8]=int.from_bytes(b[1:5],'little');pc+=5
            else:raise ValueError(f'unknown x64 opcode {b.hex()}')
        if trap:
            n=regs[1];assert 1<=n<=8
            ram.write_bits(0,64,(regs[0]&0xffffffff)|((regs[2]&0xffffffff)<<32));log('OUTPUT WRITE');delay()
            if corrupt and not changed:
                ram.write_bits(0,8,ord('X'));changed=True;log('MODIFY CAPACITORS');delay()
            output.extend(ram.read_bits(0,n*8).to_bytes(n,'little'));log('OUTPUT ADC');delay()
    else:raise AssertionError('no halt')
    want=b'Xola mundo\n' if corrupt else b'Hola mundo\n'
    assert bytes(output)==want,(arch,output)
    assert len(ram.v)==16
    print(f'PASS {arch} | {len(code)} code bytes | 8 physical RAM bytes | {bytes(output)!r} | modified={corrupt}')
    if not corrupt:
        with (ROOT/'validation'/f'{arch}_hello_trace.csv').open('w',newline='') as f:
            w=csv.writer(f);w.writerow(['step','event','pc','model_time_s','ram_hex','output',*[f'C{i+1:02}_V' for i in range(16)]]);w.writerows(trace)

if __name__=='__main__':
    for arch in ('arm64','x86_64'):
        run(arch);run(arch,True)
