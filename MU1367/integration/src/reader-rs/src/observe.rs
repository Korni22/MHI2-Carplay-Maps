/* SPDX-License-Identifier: GPL-3.0-or-later */
//! The supervisor loop: publish snapshots, watch deadlines, replace a failed worker.

use core::ffi::CStr;

use crate::mailbox::{write_line, Kind, Mailbox, Output, OutputFailed};
use crate::snapshot::{self, u32_at, HEADER, SNAP};
use crate::sys::{self, Errno, Fd, FRAME};
use crate::worker::{Worker, SOURCE_OPEN};
use crate::BUILD;

const DEADLINE_MS: u64 = 1500;
const STALE_MS: u32 = 5000;
const HEARTBEAT_MS: u64 = 1000;
const BACKOFF_MS: u64 = 1000;
/// At most this many replacements without RESTART_WINDOW_MS of fault-free operation since
/// the latest one; the window then restores the budget and the 1 s backoff.
const MAX_RESTARTS: u32 = 3;
const RESTART_WINDOW_MS: u64 = limit(option_env!("READER_TEST_WINDOW_MS"), 600_000);
/// Bounds a reader lifetime regardless of spacing.
const MAX_TOTAL_RESTARTS: u32 = limit(option_env!("READER_TEST_MAX_TOTAL"), 64) as u32;

/// Overrides exist in the `faults` test build only.
const fn limit(test: Option<&str>, production: u64) -> u64 {
    if !cfg!(feature = "faults") {
        return production;
    }
    let Some(text) = test else { return production };
    let (digits, mut i, mut value) = (text.as_bytes(), 0, 0);
    while i < digits.len() {
        value = value * 10 + (digits[i] - b'0') as u64;
        i += 1;
    }
    value
}

const BAD_SNAPSHOT: u32 = 4;
const WORKER_TIMEOUT: u32 = 5;
const WORKER_EOF: u32 = 6;

/// Why the reader ended: detail of the END record and `reason=` in the status.
#[derive(Clone, Copy)]
#[repr(u32)]
enum Reason {
    Duration = 0,
    Stop = 1,
    WorkerFailed = 3,
    OutputFailed = 4,
}

/// A worker failure. `detail` goes into the INVALIDATE record.
struct Fault {
    cause: &'static str,
    error: i32,
    detail: u32,
}

/// How the loop ended early. A stop request overrides only the `Ended` reasons.
enum Exit {
    /// Clock, select or spawn failure: no replacement is attempted.
    Fatal { cause: &'static str, error: i32 },
    Ended(Reason),
}

impl From<OutputFailed> for Exit {
    fn from(_: OutputFailed) -> Self {
        Self::Ended(Reason::OutputFailed)
    }
}

fn fatal(cause: &'static str) -> impl Fn(Errno) -> Exit {
    move |e| Exit::Fatal { cause, error: e.0 }
}

struct Reader<'a> {
    source: &'a CStr,
    frame: &'static mut [u8; FRAME],
    compact: &'static mut [u8; SNAP],
    mailbox: Mailbox,
    worker: Worker,
    started: u64,
    now: u64,
    /// Bytes of the current frame received so far.
    have: usize,
    received: u64,
    changed: u64,
    heartbeat: u64,
    retry_at: Option<u64>,
    last_header: [u8; HEADER],
    /// Reason and errno of the invalid state already published.
    last_invalid: Option<(u32, i32)>,
    invalid: bool,
    stale: bool,
    polls: u32,
    good: u32,
    bad: u32,
    sequence: u32,
    restarts: u32,
    total_restarts: u32,
    budget_resets: u32,
    last_restart_at: u64,
    last_failure: &'static str,
}

/// Run until stopped, `seconds` pass (0: no limit) or a terminal failure. Exit code.
pub fn observe(source: &CStr, seconds: u32, mut ready: Option<Fd>) -> i32 {
    let (Some(buffers), Ok(now)) = (sys::take_buffers(), sys::now_ms()) else { return 1 };
    let mut r = Reader {
        source,
        frame: &mut buffers.frame,
        compact: &mut buffers.compact,
        mailbox: Mailbox::new(now, &mut buffers.retained),
        worker: Worker::new(),
        started: now,
        now,
        have: 0,
        received: now,
        changed: now,
        heartbeat: now,
        retry_at: None,
        last_header: [0; HEADER],
        last_invalid: None,
        invalid: false,
        stale: false,
        polls: 0,
        good: 0,
        bad: 0,
        sequence: 0,
        restarts: 0,
        total_restarts: 0,
        budget_resets: 0,
        last_restart_at: 0,
        last_failure: "none",
    };
    let (reason, mut failed) = r.run(seconds, &mut ready);
    drop(ready);
    r.worker.reap();
    r.worker.close();
    failed |= r.mailbox.publish(Kind::End, reason as u32, &[]).is_err();
    failed |= r.status("ended", reason as u32).is_err();
    i32::from(failed)
}

impl Reader<'_> {
    /// Final reason, and whether the run failed.
    fn run(&mut self, seconds: u32, ready: &mut Option<Fd>) -> (Reason, bool) {
        let exit = match self.begin(ready) {
            // Startup output failure keeps its reason even if a stop is pending.
            Err(Exit::Ended(reason)) => return (reason, true),
            Err(fatal) => fatal,
            Ok(()) => loop {
                if self.stop_requested() {
                    break Exit::Ended(Reason::Stop);
                }
                if let Err(exit) = self.step(seconds) {
                    break exit;
                }
            },
        };
        match exit {
            Exit::Fatal { cause, error } => {
                self.last_failure = cause;
                self.worker.reap();
                self.worker.close();
                let saved = self.first_failure(cause, error, false);
                (if saved.is_ok() { Reason::WorkerFailed } else { Reason::OutputFailed }, true)
            }
            Exit::Ended(reason) => {
                let failed = matches!(reason, Reason::WorkerFailed | Reason::OutputFailed);
                (if self.stop_requested() { Reason::Stop } else { reason }, failed)
            }
        }
    }

    fn stop_requested(&self) -> bool {
        sys::stopping() || sys::exists(c"stop")
    }

    fn begin(&mut self, ready: &mut Option<Fd>) -> Result<(), Exit> {
        self.worker.start(self.source, ready, self.frame).map_err(fatal("spawn"))?;
        self.status("running", 0)?;
        if let Some(fd) = ready.take() {
            let _ = fd.write_all(&[1]);
        }
        let now = sys::now_ms().map_err(fatal("clock"))?;
        (self.received, self.changed, self.heartbeat) = (now, now, now);
        Ok(())
    }

    fn step(&mut self, seconds: u32) -> Result<(), Exit> {
        let now = sys::now_ms().map_err(fatal("clock"))?;
        if now < self.started {
            return Err(Exit::Fatal { cause: "clock", error: 0 });
        }
        self.now = now;
        if seconds != 0 && now - self.started >= u64::from(seconds) * 1000 {
            return Err(Exit::Ended(Reason::Duration));
        }
        if let Some(at) = self.retry_at {
            if now < at {
                return self.back_off();
            }
            self.replace_worker()?;
        }
        self.worker.drain_trace();
        // `received` can be newer than `now` only by a clock fault; saturate to zero.
        if now.saturating_sub(self.received) >= DEADLINE_MS {
            return self.worker_fault(&Fault { cause: "timeout", error: 0, detail: WORKER_TIMEOUT });
        }
        if !self.stale && now.saturating_sub(self.changed) >= u64::from(STALE_MS) {
            self.stale = true;
            self.mailbox.publish(Kind::Stale, STALE_MS, &[])?;
        }
        if now.saturating_sub(self.heartbeat) >= HEARTBEAT_MS {
            self.heartbeat = now;
            self.mailbox.heartbeat()?;
            let state = match (self.invalid, self.stale) {
                (true, _) => "unavailable",
                (_, true) => "stale",
                _ => "running",
            };
            self.status(state, 0)?;
        }
        match self.worker.read(&mut self.frame[self.have..]) {
            Err(Errno::INTR) => return Ok(()),
            Err(Errno::AGAIN) => {
                return match self.worker.wait_readable(100) {
                    Ok(_) | Err(Errno::INTR) => Ok(()),
                    Err(e) => Err(fatal("pipe-select")(e)),
                };
            }
            Err(e) => {
                return self.worker_fault(&Fault { cause: "pipe-read", error: e.0, detail: WORKER_EOF })
            }
            Ok(0) => return self.worker_fault(&Fault { cause: "eof", error: 0, detail: WORKER_EOF }),
            Ok(n) => self.have += n,
        }
        if self.have == FRAME {
            self.have = 0;
            self.now = sys::now_ms().map_err(fatal("clock"))?;
            self.received = self.now;
            self.accept_frame()?;
        }
        Ok(())
    }

    fn accept_frame(&mut self) -> Output {
        self.polls = self.polls.wrapping_add(1);
        let (head, body) = self.frame.split_at(8);
        let error = u32_at(head, 0) as i32;
        let reason = u32_at(head, 4);
        let packed = match <&[u8; SNAP]>::try_from(body) {
            Ok(snap) if reason == 0 => snapshot::pack(snap, self.compact),
            _ => None,
        };
        let Some(size) = packed else {
            self.bad = self.bad.wrapping_add(1);
            self.invalid = true;
            let state = (if reason == 0 { BAD_SNAPSHOT } else { reason }, error);
            if self.last_invalid.replace(state) != Some(state) {
                self.mailbox.publish(Kind::Invalidate, state.0, &error.to_le_bytes())?;
            }
            return Ok(());
        };
        self.good = self.good.wrapping_add(1);
        self.invalid = false;
        self.last_invalid = None;
        if self.last_header[..] != body[..HEADER] {
            self.last_header.copy_from_slice(&body[..HEADER]);
            self.sequence = u32_at(body, 20);
            self.changed = self.now;
            self.stale = false;
            self.mailbox.publish(Kind::Snapshot, 0, &self.compact[..size])?;
        }
        Ok(())
    }

    /// Between a fault and its replacement worker.
    fn back_off(&mut self) -> Result<(), Exit> {
        if self.now.saturating_sub(self.heartbeat) >= HEARTBEAT_MS {
            self.heartbeat = self.now;
            self.mailbox.heartbeat()?;
            self.status("recovering", 0)?;
        }
        let _ = sys::sleep_ms(100);
        Ok(())
    }

    fn replace_worker(&mut self) -> Result<(), Exit> {
        let now = self.now;
        // A new mailbox instance forces the existing Java reader to baseline. An
        // unchanged old window can never reacquire output.
        self.mailbox.instance = now.max(self.mailbox.instance + 1);
        self.last_header = [0; HEADER];
        self.worker.start(self.source, &mut None, self.frame).map_err(fatal("spawn"))?;
        self.restarts += 1;
        self.total_restarts += 1;
        self.last_restart_at = now;
        self.retry_at = None;
        self.have = 0;
        (self.received, self.changed, self.heartbeat) = (now, now, now);
        self.invalid = true;
        self.stale = false;
        self.last_invalid = None;
        self.mailbox.publish(Kind::Invalidate, SOURCE_OPEN, &[])?;
        self.status("unavailable", 0)?;
        Ok(())
    }

    /// Timeout, EOF or read failure: stop the worker and schedule a bounded replacement.
    fn worker_fault(&mut self, fault: &Fault) -> Result<(), Exit> {
        self.last_failure = fault.cause;
        // Invalidate before cleanup/backoff. Never heartbeat a retained route.
        self.mailbox.publish(Kind::Invalidate, fault.detail, &[])?;
        self.invalid = true;
        self.worker.reap();
        self.worker.close();
        // A fault ends any stable period, so the latest replacement having run
        // fault-free for the whole window is the only condition.
        let stable = self.now.checked_sub(self.last_restart_at).is_some_and(|t| t >= RESTART_WINDOW_MS);
        if self.restarts != 0 && stable {
            self.restarts = 0;
            self.budget_resets += 1;
        }
        let retry = self.worker.reaped
            && self.restarts < MAX_RESTARTS
            && self.total_restarts < MAX_TOTAL_RESTARTS
            && !sys::stopping();
        self.first_failure(fault.cause, fault.error, retry)?;
        if !retry {
            return Err(Exit::Ended(Reason::WorkerFailed));
        }
        self.retry_at = Some(self.now + (BACKOFF_MS << self.restarts));
        self.heartbeat = self.now;
        self.status("recovering", 0)?;
        Ok(())
    }

    /// One bounded numeric record of the first failure, kept through later faults.
    fn first_failure(&self, cause: &str, error: i32, retry: bool) -> Output {
        if sys::exists(c"reader-failure-first.txt") {
            return Ok(());
        }
        let w = &self.worker;
        write_line(
            c"reader-failure-first.tmp",
            c"reader-failure-first.txt",
            format_args!(
                "format=1 build={BUILD} cause={cause} errno={error} at_ms={} last_response_ms={} response_age_ms={} partial_bytes={} worker_pid={} phase={} child_reaped={} child_status={} kill_errno={} wait_errno={} polls={} valid={} invalid={} sequence={} restarts={} recovery_allowed={} total_restarts={}",
                self.now, self.received, self.now.saturating_sub(self.received), self.have,
                w.pid, w.phase, u8::from(w.reaped), w.status, w.kill_error, w.wait_error,
                self.polls, self.good, self.bad, self.sequence, self.restarts, u8::from(retry),
                self.total_restarts
            ),
        )
    }

    fn status(&self, state: &str, reason: u32) -> Output {
        let w = &self.worker;
        write_line(
            c"status.tmp",
            c"status.txt",
            format_args!(
                "RG status={state} polls={} valid={} invalid={} sequence={} bytes={} reason={reason} build={BUILD} restarts={} last_failure={} worker_pid={} phase={} child_reaped={} total_restarts={} budget_resets={}",
                self.polls, self.good, self.bad, self.sequence, self.mailbox.bytes, self.restarts,
                self.last_failure, w.pid, w.phase, u8::from(w.reaped), self.total_restarts,
                self.budget_resets
            ),
        )
    }
}
