"""Run the linked LK frame IRQ against a J36 scanout/ADC register fixture."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_MEM_WRITE
from unicorn.arm_const import (
    UC_CPU_ARM_CORTEX_A7, UC_ARM_REG_CPSR, UC_ARM_REG_SPSR, UC_ARM_REG_LR,
    UC_ARM_REG_SP, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8,
    UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_R12,
)

lk = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("build/stage/lk/diamond-lk.elf")
nm = os.environ.get("LLVM_NM") or shutil.which("llvm-nm") or "nm"
symbols = {v[2]: int(v[0], 16) for line in subprocess.check_output(
    [nm, "-n", str(lk)], text=True).splitlines() if len(v := line.split()) == 3}
u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A7)
for address, size in [(0x81e00000, 0xc00000), (0x10000000, 0x20000),
                      (0x10200000, 0x20000), (0x11001000, 4096), (0x14008000, 4096)]:
    u.mem_map(address, size)
u.mem_write(0x81e00000, lk.with_suffix(".bin").read_bytes())
def put(addr, value):
    u.mem_write(addr, struct.pack("<I", value & 0xffffffff))
def get(addr):
    return struct.unpack("<I", u.mem_read(addr, 4))[0]
def firmware(name):
    return next(v for k, v in symbols.items() if k.endswith(name + ".0"))

parked_pc = 0x81e79000
u.reg_write(UC_ARM_REG_CPSR, 0xd2)
u.reg_write(UC_ARM_REG_SP, symbols["splash_irq_stack_top"])
u.reg_write(UC_ARM_REG_CPSR, 0xd3)
u.reg_write(UC_ARM_REG_SP, 0x81e7e000)
def call(name):
    u.reg_write(UC_ARM_REG_LR, parked_pc)
    u.emu_start(symbols[name], parked_pc)

timer, adc, dist, cpu, rdma = 0x10008048, 0x11001000, 0x10211000, 0x10212000, 0x14008000
analog = {13: 2350, 14: 2350}
conversion = []
def adc_write(uc, access, addr, size, value, arg):
    if addr == adc + 8:
        assert value in (1 << 13, 1 << 14), "simultaneous conversions"
        ch = value.bit_length() - 1
        conversion.append(ch)
        if analog[ch] is not None:
            put(adc + 0x14 + 4 * ch, 4096 | analog[ch])
    else:
        for ch in (13, 14):
            if value & (1 << ch):
                put(adc + 0x14 + 4 * ch, 0)
u.hook_add(UC_HOOK_MEM_WRITE, adc_write, begin=adc+8, end=adc+12)
# Model GICD's W1S/W1C bank aliases. Use firmware enables in several banks.
enabled = [0xffff, 0x2000, 0, 0x80, 0, 0x22, 0x10, 0x20]
for i, v in enumerate(enabled):
    put(dist + 0x100 + i*4, v)
def bank_write(uc, access, addr, size, value, arg):
    i = (addr - dist - 0x180) // 4
    put(dist + 0x100 + i*4, get(dist + 0x100 + i*4) & ~value)
u.hook_add(UC_HOOK_MEM_WRITE, bank_write, begin=dist+0x180, end=dist+0x19c)
saved = {cpu: 3, cpu+4: 0xf0, dist: 3, dist+0x818+0xc0: 0x02020202,
         dist+0x400+216: 0xa0a0a0a0, dist+0xc00+13*4: 0xaaaaaaaa,
         rdma: 0x3f, 0x10200234: 0x100}
for reg, val in saved.items():
    put(reg, val)
put(dist+4, 7)
ticks = 0xffff0000
put(timer, ticks)
put(0x10011004, 0xffff)
call("lk_splash_axis_init")
put(firmware("SPLASH_KEYS_READY"), 1)
call("lk_splash_clock_start")
assert not u.reg_read(UC_ARM_REG_CPSR) & 0x80
assert get(rdma) == 4 and get(dist+0x118) == 1 << 24

registers = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
             UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9,
             UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_R12, UC_ARM_REG_SP, UC_ARM_REG_LR]
def vblank():
    global ticks
    ticks = (ticks + 216667) & 0xffffffff
    put(timer, ticks)
    put(rdma+4, 4)
    put(cpu+12, 216)
    # Interrupt a boot thread which never calls the storage progress callback.
    cpsr = u.reg_read(UC_ARM_REG_CPSR)
    before = [u.reg_read(r) for r in registers]
    u.reg_write(UC_ARM_REG_CPSR, (cpsr & ~31) | 0x92)
    u.reg_write(UC_ARM_REG_SPSR, cpsr)
    u.reg_write(UC_ARM_REG_LR, parked_pc+4)
    u.emu_start(symbols["splash_irq_entry"], parked_pc)
    assert get(cpu+16) == 216 and u.reg_read(UC_ARM_REG_CPSR) == cpsr
    assert before == [u.reg_read(r) for r in registers], "IRQ corrupted the interrupted loader"
    return get(firmware("SPLASH_ZOOM"))

def diamond_height():
    # The upright axis runs through this column for every rotation phase.
    fb = u.mem_read(0x82700000, 640*480*4)
    ys = []
    for y in range(80, 360):
        shade = 14 + (240 - abs(y-240)) // 30
        px = struct.unpack_from("<I", fb, (640*y+320)*4)[0]
        if px != 0xff000003 + shade * 0x010101:
            ys.append(y)
    return max(ys) - min(ys) + 1

analog[14] = 3900  # already held at the first conversion
phases = []
for _ in range(32):
    vblank()
    phases.append(get(firmware("SPLASH_PHASE")))
assert phases == sorted(set(phases)), phases
assert get(firmware("SPLASH_ZOOM")) == 10000
large = diamond_height()
analog[14] = None  # a dead left channel must not suppress the right stick
analog[13] = 3900
for _ in range(86):
    vblank()
assert get(firmware("SPLASH_ZOOM")) == 4500
small = diamond_height()
assert large > 2 * small, (large, small)
analog[13] = 2350
for _ in range(5):
    vblank()
assert vblank() == 4500
analog[13] = 800
for _ in range(12):
    vblank()
assert get(firmware("SPLASH_ZOOM")) > 4500
put(0x10011004, 0)
vblank()
assert get(firmware("SPLASH_FACE")) == 1
phase = get(firmware("SPLASH_PHASE"))
put(symbols["lk_splash_pio_active"], 1)
vblank()
assert get(firmware("SPLASH_PHASE")) == phase
put(symbols["lk_splash_pio_active"], 0)
call("lk_splash_clock_poll")
assert get(firmware("SPLASH_PHASE")) != phase
phase = get(firmware("SPLASH_PHASE"))
put(timer, ticks + 900000)
call("lk_splash_clock_poll")
assert get(firmware("SPLASH_PHASE")) != phase
call("lk_splash_clock_stop")
assert u.reg_read(UC_ARM_REG_CPSR) & 0x80
assert all(get(k) == v for k,v in saved.items())
assert all(get(dist+0x100+i*4) == v for i,v in enumerate(enabled))
assert all(a != b for a,b in zip(conversion, conversion[1:]))
# Exercise the fixed zImage callback ABI while the simulated inflater never
# polls for a frame. The registers interrupted by vblank must survive intact.
abi=0x81e00800
assert get(abi)==0x4a365301 and get(abi+4)==symbols["vectors"]
u.reg_write(UC_ARM_REG_LR,parked_pc)
u.emu_start(abi+8,parked_pc)
put(0x10011004,0xffff ^ (1<<11))
analog[14]=800
start_zoom=get(firmware("SPLASH_ZOOM"))
angles=[vblank() and get(firmware("SPLASH_PHASE")) for _ in range(20)]
assert len(set(angles))==20 and get(firmware("SPLASH_FACE"))==2
assert get(firmware("SPLASH_ZOOM"))!=start_zoom
out=parked_pc+64
u.reg_write(UC_ARM_REG_R0,out)
u.reg_write(UC_ARM_REG_LR,parked_pc)
u.emu_start(abi+16,parked_pc)
assert get(out)==angles[-1] and get(out+4)==(get(firmware("SPLASH_ZOOM"))+50)//100 and get(out+8)==2
assert u.reg_read(UC_ARM_REG_CPSR)&0x80 and all(get(k)==v for k,v in saved.items())
print(f"ARM LK: both sticks, held at entry, ADC failure, tint, IRQ state, PIO deferral, missing vblank and handoff passed. Diamond {small}..{large} pixels high.")
