/* SPDX-License-Identifier: GPL-3.0-or-later */
//! Atomically replaced files in the RAM directory: `latest.bin` and text diagnostics.

use core::ffi::CStr;
use core::fmt::{self, Write};

use crate::snapshot::SNAP;
use crate::sys;

/// The output could not be written; the reader stops.
#[derive(Debug)]
pub struct OutputFailed;

impl From<sys::Errno> for OutputFailed {
    fn from(_: sys::Errno) -> Self {
        Self
    }
}

impl From<fmt::Error> for OutputFailed {
    fn from(_: fmt::Error) -> Self {
        Self
    }
}

pub type Output = Result<(), OutputFailed>;

/// Record kinds understood by MailboxReader.java. Heartbeats only bump the serial.
#[derive(Clone, Copy, PartialEq, Eq)]
#[repr(u32)]
pub enum Kind {
    Snapshot = 1,
    Invalidate = 2,
    Stale = 3,
    End = 5,
}

const RECORD_HEADER: usize = 32;

pub struct Mailbox {
    /// Instance nonce. A new value makes the Java reader take a fresh baseline.
    pub instance: u64,
    /// Size of the last record, reported in the status line.
    pub bytes: u32,
    serial: u32,
    kind: Kind,
    detail: u32,
    size: usize,
    retained: &'static mut [u8; SNAP],
}

impl Mailbox {
    pub fn new(instance: u64, retained: &'static mut [u8; SNAP]) -> Self {
        Self { instance, bytes: 16, serial: 0, kind: Kind::Invalidate, detail: 1, size: 0, retained }
    }

    /// Replace the retained record and publish it.
    pub fn publish(&mut self, kind: Kind, detail: u32, payload: &[u8]) -> Output {
        self.retain(kind, detail, payload)?;
        self.heartbeat()
    }

    fn retain(&mut self, kind: Kind, detail: u32, payload: &[u8]) -> Output {
        self.retained.get_mut(..payload.len()).ok_or(OutputFailed)?.copy_from_slice(payload);
        (self.kind, self.detail, self.size) = (kind, detail, payload.len());
        Ok(())
    }

    /// Publish the retained record again under a new serial.
    pub fn heartbeat(&mut self) -> Output {
        self.serial = self.serial.checked_add(1).ok_or(OutputFailed)?;
        let total = (RECORD_HEADER + self.size) as u32;
        let mut h = [0; RECORD_HEADER];
        h[..4].copy_from_slice(b"RGM1");
        let words = [1, total, self.serial, self.kind as u32, self.detail];
        for (slot, word) in h[4..24].chunks_exact_mut(4).zip(words) {
            slot.copy_from_slice(&word.to_le_bytes());
        }
        h[24..].copy_from_slice(&self.instance.to_le_bytes());
        sys::replace_file(c"latest.tmp", c"latest.bin", &[&h, &self.retained[..self.size]])?;
        self.bytes = total;
        Ok(())
    }
}

/// Fixed-size text line; an overlong line is an error, never truncated.
struct Line {
    text: [u8; 1024],
    used: usize,
}

impl Write for Line {
    fn write_str(&mut self, s: &str) -> fmt::Result {
        let end = self.used + s.len();
        self.text.get_mut(self.used..end).ok_or(fmt::Error)?.copy_from_slice(s.as_bytes());
        self.used = end;
        Ok(())
    }
}

pub fn write_line(tmp: &CStr, path: &CStr, args: fmt::Arguments<'_>) -> Output {
    let mut line = Line { text: [0; 1024], used: 0 };
    line.write_fmt(args)?;
    line.write_str("\n")?;
    Ok(sys::replace_file(tmp, path, &[&line.text[..line.used]])?)
}
