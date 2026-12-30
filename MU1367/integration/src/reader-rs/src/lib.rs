/* SPDX-License-Identifier: GPL-3.0-or-later */
//! MU1367 guidance reader, ported from `../reader/reader.c` (v1.4.4-e).
//!
//! Wire format, file names, status text, timing and exit codes are those of the C reader.
//! `sys` holds every `unsafe` block; the other modules are checked safe Rust.
#![no_std]
#![deny(unsafe_op_in_unsafe_fn)]

#[cfg(test)]
extern crate std;

#[deny(unsafe_code)]
pub mod cli;
#[deny(unsafe_code)]
pub mod mailbox;
#[deny(unsafe_code)]
pub mod observe;
#[deny(unsafe_code)]
pub mod snapshot;
pub mod sys;
#[deny(unsafe_code)]
pub mod worker;

pub const BUILD: &str = "MU1367-reader-rs-v0.1";
