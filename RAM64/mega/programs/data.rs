// Freestanding native Rust. In RAM64's educational ABI, the first argument is address 0.
// A normal OS must NOT call this function with a null pointer.
#![no_std]
#[no_mangle]
pub unsafe extern "C" fn ram64_program(ptr: *mut u64) -> u64 {
    core::ptr::write_volatile(ptr,12);
    core::ptr::read_volatile(ptr)
}
