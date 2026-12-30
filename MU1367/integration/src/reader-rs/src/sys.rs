/* SPDX-License-Identifier: GPL-3.0-or-later */
//! The only module with `unsafe`: thin checked wrappers over the factory libc.

use core::ffi::{c_char, c_int, c_void, CStr};
use core::sync::atomic::{AtomicBool, Ordering};

use crate::snapshot::SNAP;

/// An `errno` value.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Errno(pub i32);

impl Errno {
    pub const INTR: Self = Self(libc::EINTR);
    pub const AGAIN: Self = Self(libc::EAGAIN);
    pub const CHILD: Self = Self(libc::ECHILD);

    fn last() -> Self {
        #[cfg(target_os = "nto")]
        // SAFETY: returns this thread's valid errno pointer.
        return Self(unsafe { *libc::__get_errno_ptr() });
        #[cfg(target_os = "linux")]
        // SAFETY: as above.
        return Self(unsafe { *libc::__errno_location() });
        #[cfg(target_os = "macos")]
        // SAFETY: as above.
        return Self(unsafe { *libc::__error() });
    }
}

pub type Result<T> = core::result::Result<T, Errno>;

fn check(value: c_int) -> Result<c_int> {
    if value < 0 {
        Err(Errno::last())
    } else {
        Ok(value)
    }
}

#[cfg(not(feature = "faults"))]
use libc::{read as raw_read, rename as raw_rename, waitpid as raw_waitpid, write as raw_write};

#[cfg(feature = "faults")]
extern "C" {
    #[link_name = "fault_read"]
    fn raw_read(fd: c_int, buf: *mut c_void, n: usize) -> isize;
    #[link_name = "fault_write"]
    fn raw_write(fd: c_int, buf: *const c_void, n: usize) -> isize;
    #[link_name = "fault_waitpid"]
    fn raw_waitpid(pid: libc::pid_t, status: *mut c_int, flags: c_int) -> libc::pid_t;
    #[link_name = "fault_rename"]
    fn raw_rename(old: *const c_char, new: *const c_char) -> c_int;
    fn fault_fopen(name: *const c_char, mode: *const c_char) -> *mut libc::FILE;
}

/// An owned descriptor, closed on drop.
pub struct Fd(c_int);

impl Fd {
    pub fn open_nonblocking(path: &CStr) -> Result<Self> {
        // SAFETY: `path` is NUL-terminated.
        check(unsafe { libc::open(path.as_ptr(), libc::O_RDONLY | libc::O_NONBLOCK) }).map(Self)
    }

    /// Create or truncate an output file, readable by the owner only.
    pub fn create(path: &CStr) -> Result<Self> {
        Self::open_output(path, libc::O_TRUNC)
    }

    pub fn touch(path: &CStr) -> Result<Self> {
        Self::open_output(path, 0)
    }

    fn open_output(path: &CStr, extra: c_int) -> Result<Self> {
        let flags = libc::O_WRONLY | libc::O_CREAT | extra;
        // SAFETY: `path` is NUL-terminated; O_CREAT gets its promoted mode argument.
        check(unsafe { libc::open(path.as_ptr(), flags, 0o600 as core::ffi::c_uint) }).map(Self)
    }

    /// One `read`; `Ok(0)` is end of file.
    pub fn read(&self, buf: &mut [u8]) -> Result<usize> {
        // SAFETY: the pointer and length describe `buf`.
        let n = unsafe { raw_read(self.0, buf.as_mut_ptr().cast::<c_void>(), buf.len()) };
        usize::try_from(n).map_err(|_| Errno::last())
    }

    /// One `write`.
    pub fn write(&self, buf: &[u8]) -> Result<usize> {
        // SAFETY: the pointer and length describe `buf`.
        let n = unsafe { raw_write(self.0, buf.as_ptr().cast::<c_void>(), buf.len()) };
        usize::try_from(n).map_err(|_| Errno::last())
    }

    pub fn write_all(&self, mut buf: &[u8]) -> Result<()> {
        while !buf.is_empty() {
            match self.write(buf) {
                Err(Errno::INTR) => {}
                Err(e) => return Err(e),
                Ok(0) => return Err(Errno(0)),
                Ok(n) => buf = &buf[n..],
            }
        }
        Ok(())
    }

    pub fn close(self) -> Result<()> {
        let fd = self.0;
        core::mem::forget(self);
        // SAFETY: this descriptor was owned and is not used again.
        check(unsafe { libc::close(fd) }).map(|_| ())
    }

    pub fn set_nonblocking(&self) -> Result<()> {
        // SAFETY: plain flag queries on an owned descriptor.
        let flags = check(unsafe { libc::fcntl(self.0, libc::F_GETFL) })?;
        // SAFETY: as above.
        check(unsafe { libc::fcntl(self.0, libc::F_SETFL, flags | libc::O_NONBLOCK) }).map(|_| ())
    }

    /// Wait until readable. `Ok(false)` on timeout.
    pub fn wait_readable(&self, ms: u32) -> Result<bool> {
        if self.0 as usize >= libc::FD_SETSIZE {
            return Err(Errno(libc::EINVAL));
        }
        let mut timeout = libc::timeval {
            tv_sec: (ms / 1000) as _,
            tv_usec: (ms % 1000 * 1000) as _,
        };
        // SAFETY: the descriptor is inside FD_SETSIZE, and an all-zero fd_set is valid.
        let ready = unsafe {
            let mut set: libc::fd_set = core::mem::zeroed();
            libc::FD_SET(self.0, &mut set);
            libc::select(
                self.0 + 1,
                &mut set,
                core::ptr::null_mut(),
                core::ptr::null_mut(),
                &mut timeout,
            )
        };
        check(ready).map(|n| n > 0)
    }
}

impl Drop for Fd {
    fn drop(&mut self) {
        // SAFETY: owned descriptor, closed exactly once.
        unsafe { libc::close(self.0) };
    }
}

pub fn pipe() -> Result<(Fd, Fd)> {
    let mut fds = [0; 2];
    // SAFETY: `fds` has room for both descriptors.
    check(unsafe { libc::pipe(fds.as_mut_ptr()) })?;
    Ok((Fd(fds[0]), Fd(fds[1])))
}

/// `true` when the diagnostic file can be opened; only the test build can say no.
fn output_allowed(path: &CStr) -> Result<()> {
    #[cfg(feature = "faults")]
    // SAFETY: both strings are NUL-terminated and the stream is closed once.
    unsafe {
        let f = fault_fopen(path.as_ptr(), c"w".as_ptr());
        if f.is_null() {
            return Err(Errno::last());
        }
        libc::fclose(f);
    }
    let _ = path;
    Ok(())
}

/// Write `parts` to `tmp`, then rename it to `path`, so readers never see a partial file.
pub fn replace_file(tmp: &CStr, path: &CStr, parts: &[&[u8]]) -> Result<()> {
    output_allowed(tmp)?;
    let fd = Fd::create(tmp)?;
    let written = parts.iter().try_for_each(|p| fd.write_all(p));
    if let Err(e) = written.and(fd.close()) {
        unlink(tmp);
        return Err(e);
    }
    // SAFETY: both strings are NUL-terminated.
    check(unsafe { raw_rename(tmp.as_ptr(), path.as_ptr()) }).map(|_| ())
}

fn unlink(path: &CStr) {
    // SAFETY: `path` is NUL-terminated.
    unsafe { libc::unlink(path.as_ptr()) };
}

pub fn exists(path: &CStr) -> bool {
    // SAFETY: `path` is NUL-terminated.
    unsafe { libc::access(path.as_ptr(), libc::F_OK) == 0 }
}

pub fn mkdir_private(path: &CStr) -> Result<()> {
    // SAFETY: `path` is NUL-terminated.
    check(unsafe { libc::mkdir(path.as_ptr(), 0o700) }).map(|_| ())
}

pub fn chdir(path: &CStr) -> Result<()> {
    // SAFETY: `path` is NUL-terminated.
    check(unsafe { libc::chdir(path.as_ptr()) }).map(|_| ())
}

/// Monotonic milliseconds.
pub fn now_ms() -> Result<u64> {
    // SAFETY: zeroed timespec is valid and is filled by the call.
    let ts = unsafe {
        let mut ts: libc::timespec = core::mem::zeroed();
        check(libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts))?;
        ts
    };
    Ok(ts.tv_sec as u64 * 1000 + ts.tv_nsec as u64 / 1_000_000)
}

pub fn sleep_ms(ms: u32) -> Result<()> {
    // SAFETY: zeroed timespec is valid; the remainder pointer may be null.
    check(unsafe {
        let mut ts: libc::timespec = core::mem::zeroed();
        ts.tv_sec = (ms / 1000) as _;
        ts.tv_nsec = (ms % 1000 * 1_000_000) as _;
        libc::nanosleep(&ts, core::ptr::null_mut())
    })
    .map(|_| ())
}

pub enum Fork {
    Child,
    Parent(i32),
}

/// The process has a single thread, so the child may run any code.
pub fn fork() -> Result<Fork> {
    // SAFETY: single-threaded process.
    match check(unsafe { libc::fork() })? {
        0 => Ok(Fork::Child),
        pid => Ok(Fork::Parent(pid)),
    }
}

pub fn exit_now(code: i32) -> ! {
    // SAFETY: always sound; skips atexit handlers in the forked child.
    unsafe { libc::_exit(code) }
}

/// Non-blocking wait. `Ok(None)` while the child runs.
pub fn try_wait(pid: i32) -> Result<Option<i32>> {
    let mut status = 0;
    // SAFETY: `status` is a valid out pointer.
    let got = check(unsafe { raw_waitpid(pid, &mut status, libc::WNOHANG) })?;
    Ok((got == pid).then_some(status))
}

pub fn kill(pid: i32) -> Result<()> {
    signal_process(pid, libc::SIGKILL)
}

pub fn terminate(pid: i32) -> Result<()> {
    signal_process(pid, libc::SIGTERM)
}

fn signal_process(pid: i32, signal: c_int) -> Result<()> {
    // SAFETY: no memory is involved.
    check(unsafe { libc::kill(pid, signal) }).map(|_| ())
}

static STOPPING: AtomicBool = AtomicBool::new(false);

extern "C" fn on_stop(_: c_int) {
    STOPPING.store(true, Ordering::Relaxed);
}

pub fn stopping() -> bool {
    STOPPING.load(Ordering::Relaxed)
}

/// Private files, no SIGPIPE, and TERM/INT end the loop.
pub fn prepare_process() {
    // SAFETY: the handler only stores to an atomic.
    unsafe {
        libc::umask(0o077);
        libc::signal(libc::SIGPIPE, libc::SIG_IGN);
        libc::signal(libc::SIGTERM, on_stop as extern "C" fn(c_int) as libc::sighandler_t);
        libc::signal(libc::SIGINT, on_stop as extern "C" fn(c_int) as libc::sighandler_t);
    }
}

pub fn default_signals() {
    for signal in [libc::SIGTERM, libc::SIGINT, libc::SIGPIPE] {
        // SAFETY: restores default handling.
        unsafe { libc::signal(signal, libc::SIG_DFL) };
    }
}

/// New session with stdio on /dev/null.
pub fn detach() -> Result<()> {
    // SAFETY: plain descriptor and session calls on constant arguments.
    unsafe {
        check(libc::setsid())?;
        let fd = check(libc::open(c"/dev/null".as_ptr(), libc::O_RDWR))?;
        for target in 0..3 {
            check(libc::dup2(fd, target))?;
        }
        if fd > 2 {
            libc::close(fd);
        }
    }
    Ok(())
}

pub fn print(text: &[u8]) {
    print_to(1, text);
}

pub fn print_error(text: &[u8]) {
    print_to(2, text);
}

fn print_to(fd: c_int, text: &[u8]) {
    let fd = core::mem::ManuallyDrop::new(Fd(fd));
    let _ = fd.write_all(text);
}

/// Program arguments.
#[derive(Clone, Copy)]
pub struct Args {
    argc: usize,
    argv: *const *const c_char,
}

impl Args {
    /// # Safety
    /// Must be the unmodified arguments of `main`, valid for the whole process.
    pub unsafe fn new(argc: c_int, argv: *const *const c_char) -> Self {
        Self { argc: usize::try_from(argc).unwrap_or(0), argv }
    }

    pub fn count(&self) -> usize {
        self.argc
    }

    pub fn get(&self, i: usize) -> Option<&'static CStr> {
        // SAFETY: `argv` holds `argc` NUL-terminated strings for the process lifetime.
        (i < self.argc).then(|| unsafe { CStr::from_ptr(*self.argv.add(i)) })
    }
}

pub const FRAME: usize = 8 + SNAP;

/// Buffers too large for the stack. There is no heap.
pub struct Buffers {
    pub frame: [u8; FRAME],
    pub compact: [u8; SNAP],
    pub retained: [u8; SNAP],
}

static mut BUFFERS: Buffers =
    Buffers { frame: [0; FRAME], compact: [0; SNAP], retained: [0; SNAP] };
static TAKEN: AtomicBool = AtomicBool::new(false);

/// The static buffers, once per process. A forked child inherits its own copy.
pub fn take_buffers() -> Option<&'static mut Buffers> {
    if TAKEN.swap(true, Ordering::Relaxed) {
        return None;
    }
    // SAFETY: the flag lets exactly one caller through, so the reference is unique.
    Some(unsafe { &mut *core::ptr::addr_of_mut!(BUFFERS) })
}
