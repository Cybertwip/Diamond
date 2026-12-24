#![no_std]
// RAM64 virtual console, not a native operating-system executable.
// Output is staged in the capacitor bank and read back by the simulated ADC.
#[cfg(target_arch = "aarch64")]
core::arch::global_asm!(include_str!("arm64_hola_mundo.s"));
#[cfg(target_arch = "x86_64")]
core::arch::global_asm!(include_str!("x86_64_hola_mundo.s"), options(att_syntax));
