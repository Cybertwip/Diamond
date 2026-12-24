// Compile a real native Rust function to an object, not a full OS executable.
// rustc --crate-type lib --emit=obj -C opt-level=3 -C panic=abort return42.rs -o return42.o
#![no_std]
#[no_mangle]
pub extern "C" fn ram64_program() -> u64 {42}
