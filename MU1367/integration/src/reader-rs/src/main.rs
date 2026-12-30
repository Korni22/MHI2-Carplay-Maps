/* SPDX-License-Identifier: GPL-3.0-or-later */
#![no_std]
#![no_main]

use core::ffi::{c_char, c_int};
use rgi_observer::{cli, sys};

/// # Safety
/// Called by crt0 only.
#[no_mangle]
pub unsafe extern "C" fn main(argc: c_int, argv: *const *const c_char) -> c_int {
    // SAFETY: crt0 calls this once with the process arguments.
    cli::main(unsafe { sys::Args::new(argc, argv) })
}

/// A panic is a bug. Exit at once; the Java side drops guidance when heartbeats end.
#[panic_handler]
fn panic(_: &core::panic::PanicInfo<'_>) -> ! {
    sys::exit_now(101)
}
