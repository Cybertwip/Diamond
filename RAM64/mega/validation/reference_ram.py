#!/usr/bin/env python3
"""RAM64: charge-domain memory. No digital data shadow; mapping/CPU/queue metadata are digital."""
import math, random, argparse, sys, json, time, shlex
from dataclasses import dataclass

MASK = (1<<64)-1
@dataclass
class Config:
    bits: int = 4
    supply: float = 5.0
    low: float = .25
    high: float = 4.75
    cap_uf: float = 1.0
    leakage_na: float = 2.0
    insulation_gohm: float = 10.0
    noise_mv: float = 2.0
    offset_mv: float = 0.0
    adc_bits: int = 10
    dac_bits: int = 12
    resistance_ohm: float = 1000.0
    write_ms: float = 10.0
    read_ms: float = .4
    bus_pf: float = 50.0
    injection_pc: float = 1.0
    refresh_s: float = .5
    seed: int = 64
    def validate(self):
        if not 1<=self.bits<=10 or not 2<=self.adc_bits<=20 or not 2<=self.dac_bits<=20: raise ValueError('bits de celda 1..10; ADC/DAC 2..20')
        vals=[self.supply,self.low,self.high,self.cap_uf,self.leakage_na,self.insulation_gohm,self.noise_mv,self.offset_mv,self.resistance_ohm,self.write_ms,self.read_ms,self.bus_pf,self.injection_pc,self.refresh_s]
        if not all(math.isfinite(v) for v in vals): raise ValueError('parámetros no finitos')
        if not 0<=self.low<self.high<=self.supply<=5 or min(self.cap_uf,self.insulation_gohm,self.resistance_ohm,self.write_ms,self.read_ms)<=0 or min(self.leakage_na,self.noise_mv,self.bus_pf,self.injection_pc,self.refresh_s)<0: raise ValueError('parámetros eléctricos inválidos (máximo 5 V)')
        if self.refresh_s and self.refresh_s <= self.count*(self.write_ms+self.read_ms)/1000: raise ValueError('el refresco debe superar la duración de un barrido')
        return self
    @property
    def levels(self): return 1<<self.bits
    @property
    def count(self): return (64+self.bits-1)//self.bits
    @property
    def step(self): return (self.high-self.low)/(self.levels-1)

class RAM:
    def __init__(self,cfg=None):
        self.c=(cfg or Config()).validate(); self.rng=random.Random(self.c.seed); self.t=0.; self.v=[self.c.low]*self.c.count; self.bus=0.; self.next_refresh=self.c.refresh_s or math.inf; self.refresh_count=0; self.reads=0; self.writes=0; self.last='RESET'; self.map=list(range(64)); self.stack=0; self.head=0; self.tail=0; self.queued=0; self.mode=None
    def target(self,d): return self.c.low+d*self.c.step
    def decode(self,v): return max(0,min(self.c.levels-1,math.floor((v-self.c.low)/self.c.step+.5)))
    def clamp(self,v): return max(0.,min(self.c.supply,v))
    def elapse(self,dt):
        if dt<=0:return
        c=self.c; tau=c.insulation_gohm*1e9*c.cap_uf*1e-6; ir=c.leakage_na*c.insulation_gohm
        # dV/dt = -V/RC - I/C; expm1 avoids cancellation.
        f=-math.expm1(-dt/tau)
        self.v=[max(0.,v-(v+ir)*f) for v in self.v]; self.t+=dt
    def advance(self,dt):
        if not math.isfinite(dt) or dt<0: raise ValueError('tiempo inválido')
        end=self.t+dt
        while self.next_refresh<=end:
            self.elapse(max(0,self.next_refresh-self.t)); self.refresh()
        self.elapse(max(0,end-self.t))
    def service(self):
        if self.t>=self.next_refresh: self.refresh()
    def read_cell(self,i,internal=False):
        if not internal:self.service()
        c=self.c; self.elapse(c.read_ms/1000)
        ratio=c.bus_pf/(c.cap_uf*1e6+c.bus_pf)
        self.v[i]=self.clamp(self.v[i]+(self.bus-self.v[i])*ratio+self.rng.uniform(-1,1)*c.injection_pc/(c.cap_uf*1e6))
        self.bus=self.v[i]; analog=self.clamp(self.v[i]+(c.offset_mv+self.rng.gauss(0,c.noise_mv))/1000)
        n=1<<c.adc_bits; code=min(n-1,int(analog/c.supply*n)); measured=(code+.5)*c.supply/n
        self.reads+=1; self.last=f'READ C{i+1:02} ADC={code} V={measured:.5f}'
        return self.decode(measured)
    def write_cell(self,i,d,internal=False):
        if not 0<=d<self.c.levels:raise ValueError('símbolo fuera de rango')
        if not internal:self.service()
        c=self.c; n=1<<c.dac_bits; dest=min(n-1,max(0,round(self.target(d)*n/c.supply)))*c.supply/n
        start=self.v[i]; dt=c.write_ms/1000; tau=c.resistance_ohm*c.cap_uf*1e-6
        self.elapse(dt); self.v[i]=self.clamp(dest+(start-dest)*math.exp(-dt/tau)+self.rng.uniform(-1,1)*c.injection_pc/(c.cap_uf*1e6)); self.bus=self.v[i]; self.writes+=1; self.last=f'WRITE C{i+1:02} symbol={d} V={self.v[i]:.5f}'
    def refresh(self):
        # Regeneration from analog observations, NOT original bits. Wrong reads remain wrong.
        for i in range(self.c.count):self.write_cell(i,self.read_cell(i,True),True)
        self.refresh_count+=1; self.next_refresh=self.t+self.c.refresh_s if self.c.refresh_s else math.inf; self.last='REFRESH '+str(self.refresh_count)
    def location(self,b):
        if not 0<=b<64:raise ValueError('bit debe ser 0..63')
        return divmod(self.map[b],self.c.bits)
    def read_bits(self,start,width):
        self.check(start,width); cache={}; result=0
        for n in range(width):
            i,j=self.location(start+n)
            if i not in cache:cache[i]=self.read_cell(i)
            result|=((cache[i]>>j)&1)<<n
        return result
    def write_bits(self,start,width,value):
        self.check(start,width)
        if not 0<=value<(1<<width):raise ValueError('valor fuera de rango')
        changes={}
        for n in range(width):
            i,j=self.location(start+n); m,v=changes.get(i,(0,0)); changes[i]=(m|(1<<j),v|(((value>>n)&1)<<j))
        for i,(m,v) in changes.items():
            # Do not read a cell when all of its bits are being replaced.
            old=0 if m==self.c.levels-1 else self.read_cell(i)
            self.write_cell(i,(old&~m)|v)
    @staticmethod
    def check(start,width):
        if not 1<=width<=64 or start<0 or start+width>64:raise ValueError('rango lógico inválido')
    def word(self):return self.read_bits(0,64)
    def peek_word(self):
        # Ideal visual probe: no ADC, no side effects; actual reads use read_bits.
        digits=[self.decode(v) for v in self.v]; out=0
        for b in range(64):
            i,j=self.location(b);out|=((digits[i]>>j)&1)<<b
        return out
    def remap(self,b,cell,slot):
        if not 0<=cell<self.c.count or not 0<=slot<self.c.bits:raise ValueError('celda/posición inválida')
        old=self.location(b); p=cell*self.c.bits+slot
        if self.map[b]==p:return
        # Move into unused physical slot or swap another logical bit, preserving data via analog read/write.
        other=self.map.index(p) if p in self.map else None
        a=self.read_bits(b,1); z=self.read_bits(other,1) if other is not None else 0
        previous=self.map[b];self.map[b]=p
        if other is not None:self.map[other]=previous;self.write_bits(other,1,z)
        else:
            i,j=old; self.write_cell(i,self.read_cell(i)&~(1<<j))
        self.write_bits(b,1,a); self.last=f'MAP bit {b} -> C{cell+1:02}:{slot}'
    def select_mode(self,mode):
        if self.mode!=mode:
            if self.stack or self.queued: raise ValueError('vacía la pila/FIFO antes de cambiar el modo')
            self.mode=mode;self.head=self.tail=0
    def push(self,v,width=8):
        self.select_mode('stack')
        if width<1 or self.stack+width>64:raise ValueError('stack overflow')
        self.write_bits(self.stack,width,v); self.stack+=width
    def pop(self,width=8):
        self.select_mode('stack')
        if not 1<=width<=self.stack:raise ValueError('stack underflow')
        result=self.read_bits(self.stack-width,width);self.stack-=width;return result
    def enqueue(self,v):
        self.select_mode('fifo')
        if self.queued>=8:raise ValueError('FIFO full')
        self.write_bits(self.tail*8,8,v);self.tail=(self.tail+1)%8;self.queued+=1
    def dequeue(self):
        self.select_mode('fifo')
        if not self.queued:raise ValueError('FIFO empty')
        value=self.read_bits(self.head*8,8);self.head=(self.head+1)%8;self.queued-=1;return value
    def snapshot(self):return {'time_s':round(self.t,6),'word':f'{self.peek_word():016X}','voltages':[round(v,6) for v in self.v],'refreshes':self.refresh_count,'reads':self.reads,'writes':self.writes,'stack_bits':self.stack,'fifo_bytes':self.queued,'last':self.last}

class CPU:
    """8-bit accumulator; 3-bit RAM byte address; instructions fetched from analog RAM."""
    PROGRAM=bytes([0x10,7,0x20,5,0x30,7,0xff,0])
    def __init__(self,ram):self.ram=ram;self.pc=0;self.a=0;self.halted=False
    def load(self,program=None):
        program=self.PROGRAM if program is None else program
        if len(program)>8:raise ValueError('programa > 8 bytes')
        self.ram.stack=self.ram.queued=self.ram.head=self.ram.tail=0;self.ram.mode=None
        self.ram.write_bits(0,64,int.from_bytes(program.ljust(8,b'\0'),'little'));self.pc=self.a=0;self.halted=False
    def fetch(self):
        if self.pc>=8:raise ValueError('PC fuera de RAM')
        b=self.ram.read_bits(self.pc*8,8);self.pc+=1;return b
    def step(self):
        if self.halted:return 'HALT'
        pc=self.pc; op=self.fetch()
        if op==0xff:self.halted=True;return f'{pc:02}: HALT A={self.a}'
        if op not in (0x10,0x20,0x30,0x40,0x50):raise ValueError(f'opcode inválido {op:02X} @ {pc}')
        x=self.fetch()
        if op==0x10:self.a=x; name='LDI'
        elif op==0x20:self.a=(self.a+x)&255;name='ADDI'
        elif op==0x50:self.a^=x;name='XORI'
        else:
            if x>=8:raise ValueError('dirección de byte inválida')
            if op==0x30:self.ram.write_bits(x*8,8,self.a);name='STORE'
            else:self.a=self.ram.read_bits(x*8,8);name='LOAD'
        return f'{pc:02}: {name} {x} -> A={self.a}'
    def run(self,limit=64):
        logs=[]
        for _ in range(limit):
            logs.append(self.step())
            if self.halted:return logs
        raise RuntimeError('límite de instrucciones alcanzado')

def num(s):return int(s,0)
def execute(r,line):
    p=shlex.split(line,comments=True)
    if not p:return None
    k=p[0].upper();a=p[1:]
    arity={'WRITE':3,'READ':2,'BIT':2,'GET':1,'MAP':3,'PUSH':(1,2),'POP':(0,1),'ENQ':1,'DEQ':0,'WAIT':1,'REFRESH':0,'DUMP':0,'CPU':0,'WORD':(0,1),'ASSERT':3,'HELP':0}
    if k not in arity or len(a) not in (arity[k] if isinstance(arity[k],tuple) else (arity[k],)):raise ValueError('comando/argumentos inválidos: '+line)
    if k=='WAIT':r.advance(float(a[0]));return f'T={r.t:.6f}s'
    x=list(map(num,a))
    if k=='WRITE':r.write_bits(*x)
    elif k=='READ':return str(r.read_bits(*x))
    elif k=='BIT':r.write_bits(x[0],1,x[1])
    elif k=='GET':return str(r.read_bits(x[0],1))
    elif k=='MAP':r.remap(x[0],x[1],x[2])
    elif k=='PUSH':r.push(*x)
    elif k=='POP':return str(r.pop(*x))
    elif k=='ENQ':r.enqueue(*x)
    elif k=='DEQ':return str(r.dequeue())
    elif k=='REFRESH':r.refresh()
    elif k=='DUMP':return json.dumps(r.snapshot())
    elif k=='CPU':
        cpu=CPU(r);cpu.load();return '\n'.join(cpu.run()+[f'RAM[7]={r.read_bits(56,8)}'])
    elif k=='WORD':
        if x:r.write_bits(0,64,x[0])
        else:return f'0x{r.word():016X}'
    elif k=='ASSERT':
        v=r.read_bits(x[0],x[1]);
        if v!=x[2]:raise AssertionError(f'expected {x[2]}, got {v}')
        return 'PASS'
    elif k=='HELP':return str(arity)
    return 'OK'

def pipe(r,source,sink):
    # Bounded byte FIFO, actual data recovered through ADC; binary stdout stays clean.
    while True:
        count=0
        for _ in range(8):
            b=source.read(1)
            if not b:break
            r.enqueue(b[0]);count+=1
        if not count:break
        for _ in range(count):sink.write(bytes([r.dequeue()]))
        sink.flush()

def parser():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['gui','demo','cli','pipe'],nargs='?',default='gui');p.add_argument('--bits',type=int,default=4);p.add_argument('--adc-bits',type=int,default=10);p.add_argument('--dac-bits',type=int,default=12);p.add_argument('--cap-uf',type=float,default=1);p.add_argument('--leakage-na',type=float,default=2);p.add_argument('--noise-mv',type=float,default=2);p.add_argument('--refresh-s',type=float,default=.5);p.add_argument('--low',type=float,default=.25);p.add_argument('--high',type=float,default=4.75);p.add_argument('--seed',type=int,default=64);p.add_argument('--write-ms',type=float,default=10);p.add_argument('--read-ms',type=float,default=.4);p.add_argument('--bus-pf',type=float,default=50);p.add_argument('--offset-mv',type=float,default=0);p.add_argument('--insulation-gohm',type=float,default=10);p.add_argument('--resistance-ohm',type=float,default=1000);p.add_argument('--injection-pc',type=float,default=1);p.add_argument('--realtime',action='store_true',help='CLI/demo: pace the virtual clock to wall time');return p

def main():
    a=parser().parse_args();opts=vars(a).copy(); mode=opts.pop('mode'); realtime=opts.pop('realtime');r=RAM(Config(**opts));start=time.monotonic()
    def pace():
        if realtime:time.sleep(max(0,r.t-(time.monotonic()-start)))
    if mode=='gui':
        from gui import launch;launch(r)
    elif mode=='pipe':pipe(r,sys.stdin.buffer,sys.stdout.buffer)
    elif mode=='cli':
        for line in sys.stdin:
            try:
                if realtime:r.advance(max(0,time.monotonic()-start-r.t))
                out=execute(r,line);pace()
                if out is not None:print(out,flush=True)
            except (ValueError,AssertionError,RuntimeError) as e: print(f'ERROR: {e}',file=sys.stderr);return 1
    else:
        cpu=CPU(r);cpu.load();print('RAM64 |',r.c.count,'caps |',r.c.levels,'levels |',r.c.bits,'bits/cap');print('PROGRAM:',CPU.PROGRAM.hex(' '));
        while not cpu.halted:print(cpu.step());pace()
        result=r.read_bits(56,8);print('RAM[7] =',result);assert result==12
        r.push(0xA5);r.push(0x3C);popped=[r.pop(),r.pop()];print('POP:',*[f'{x:02X}' for x in popped]);assert popped==[0x3C,0xA5]
        r.write_bits(0,64,0x0123456789ABCDEF);r.advance(2);result=r.word();print(f'RETENTION 2 s: {result:016X}');assert result==0x0123456789ABCDEF
        r.remap(0,r.c.count-1,0);assert r.word()==0x0123456789ABCDEF;print('MAP bit 0:',r.location(0),'PASS');print(json.dumps(r.snapshot(),indent=2));pace()
    return 0
if __name__=='__main__':sys.exit(main())
