/* SPDX-License-Identifier: GPL-3.0-or-later */
//! Device reads live in a child process, so a blocked driver call can be killed.

use core::ffi::CStr;

use crate::snapshot::SNAP;
use crate::sys::{self, Errno, Fd, Fork, FRAME};

pub const POLL_MS: u32 = 100;

/// Why a frame carries no snapshot. Also the detail of INVALIDATE records.
pub const SOURCE_OPEN: u32 = 1;
pub const SOURCE_READ: u32 = 2;
pub const SHORT_READ: u32 = 3;

const PHASE_OPEN: u8 = 1;
const PHASE_READ: u8 = 2;
const PHASE_CLOSE: u8 = 3;
const PHASE_PIPE: u8 = 4;
const PHASE_SLEEP: u8 = 5;

struct Pipes {
    data: Fd,
    trace: Fd,
}

/// Parent-side state. PID, phase and exit details outlive the worker for diagnostics.
pub struct Worker {
    pipes: Option<Pipes>,
    pub pid: i32,
    pub phase: u8,
    pub reaped: bool,
    pub status: i32,
    pub kill_error: i32,
    pub wait_error: i32,
}

impl Worker {
    pub const fn new() -> Self {
        Self { pipes: None, pid: -1, phase: 0, reaped: false, status: -1, kill_error: 0, wait_error: 0 }
    }

    /// Start a child. `ready` is the daemon handshake pipe, which it must not keep open.
    pub fn start(&mut self, source: &CStr, ready: &mut Option<Fd>, frame: &mut [u8; FRAME]) -> sys::Result<()> {
        let (data, data_child) = sys::pipe()?;
        let (trace, trace_child) = sys::pipe()?;
        data.set_nonblocking()?;
        trace.set_nonblocking()?;
        trace_child.set_nonblocking()?;
        match sys::fork() {
            Err(e) => {
                self.pid = -1;
                Err(e)
            }
            Ok(Fork::Child) => {
                drop((data, trace, ready.take()));
                run(&data_child, &trace_child, source, frame)
            }
            Ok(Fork::Parent(pid)) => {
                *self = Self { pipes: Some(Pipes { data, trace }), pid, ..Self::new() };
                Ok(())
            }
        }
    }

    pub fn read(&self, buf: &mut [u8]) -> sys::Result<usize> {
        self.pipes.as_ref().map_or(Ok(0), |p| p.data.read(buf))
    }

    pub fn wait_readable(&self, ms: u32) -> sys::Result<bool> {
        self.pipes.as_ref().map_or(Ok(false), |p| p.data.wait_readable(ms))
    }

    /// Record the latest phase the worker announced.
    pub fn drain_trace(&mut self) {
        let Some(pipes) = &self.pipes else { return };
        let mut values = [0; 64];
        for _ in 0..4 {
            match pipes.trace.read(&mut values) {
                Err(Errno::INTR) => {}
                Err(_) | Ok(0) => break,
                Ok(n) => {
                    let known = |v: &&u8| (PHASE_OPEN..=PHASE_SLEEP).contains(*v);
                    if let Some(&v) = values[..n].iter().rev().find(known) {
                        self.phase = v;
                    }
                }
            }
        }
    }

    /// Kill and reap within about 200 ms. `false`: an old worker may still exist.
    pub fn reap(&mut self) -> bool {
        if self.pid <= 0 || self.reaped {
            return self.reaped;
        }
        for i in 0..=20 {
            match sys::try_wait(self.pid) {
                Ok(Some(status)) => {
                    self.status = status;
                    self.reaped = true;
                    return true;
                }
                Err(e) if e != Errno::INTR => {
                    self.wait_error = e.0;
                    // ECHILD also confirms that no owned child remains to duplicate.
                    self.reaped = e == Errno::CHILD;
                    return self.reaped;
                }
                _ => {}
            }
            if i == 0 {
                if let Err(e) = sys::kill(self.pid) {
                    self.kill_error = e.0;
                }
            }
            if i < 20 {
                let _ = sys::sleep_ms(10);
            }
        }
        false
    }

    pub fn close(&mut self) {
        self.drain_trace();
        self.pipes = None;
    }
}

impl Default for Worker {
    fn default() -> Self {
        Self::new()
    }
}

/// Frame: u32 errno, u32 reason, then the snapshot (zeroed unless complete).
fn run(output: &Fd, trace: &Fd, source: &CStr, frame: &mut [u8; FRAME]) -> ! {
    // Advisory only: the nonblocking trace pipe can never stall device reads.
    let phase = |value: u8| {
        let _ = trace.write(&[value]);
    };
    sys::default_signals();
    loop {
        phase(PHASE_OPEN);
        let (error, reason) = match Fd::open_nonblocking(source) {
            Err(e) => (e.0, SOURCE_OPEN),
            Ok(fd) => {
                phase(PHASE_READ);
                let read = loop {
                    match fd.read(&mut frame[8..]) {
                        Err(Errno::INTR) => {}
                        other => break other,
                    }
                };
                // The supervisor's deadline includes close as well as open/read.
                phase(PHASE_CLOSE);
                let closed = fd.close();
                match read.and_then(|n| closed.map(|()| n)) {
                    Err(e) => (e.0, SOURCE_READ),
                    Ok(SNAP) => (0, 0),
                    Ok(_) => (0, SHORT_READ),
                }
            }
        };
        frame[..4].copy_from_slice(&error.to_le_bytes());
        frame[4..8].copy_from_slice(&reason.to_le_bytes());
        if reason != 0 {
            frame[8..].fill(0);
        }
        phase(PHASE_PIPE);
        // Stay within POSIX's minimum atomic pipe size; do not depend on a large
        // QNX pipe write completing.
        if frame.chunks(512).any(|chunk| output.write_all(chunk).is_err()) {
            sys::exit_now(1);
        }
        phase(PHASE_SLEEP);
        if sys::sleep_ms(POLL_MS).is_err_and(|e| e != Errno::INTR) {
            sys::exit_now(1);
        }
    }
}
