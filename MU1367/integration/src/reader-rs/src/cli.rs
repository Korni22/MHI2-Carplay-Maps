/* SPDX-License-Identifier: GPL-3.0-or-later */
//! Command line: `serve|start-live SOURCE DIR`, `run|start SOURCE DIR SECONDS`, `stop DIR`.

use core::ffi::CStr;

use crate::observe::observe;
use crate::sys::{self, Args, Fd, Fork};

const USAGE: &[u8] = b"usage: guidance-reader serve|start-live ABSOLUTE_SOURCE NEW_RAM_DIR\n";

pub fn main(args: Args) -> i32 {
    let arg = |i| args.get(i).unwrap_or(c"");
    let (daemon, seconds) = match (args.count(), arg(1).to_bytes()) {
        (3, b"stop") => return stop(arg(2)),
        (4, b"serve") => (false, 0),
        (4, b"start-live") => (true, 0),
        (5, mode @ (b"run" | b"start")) => match parse_seconds(arg(4).to_bytes()) {
            Some(seconds) => (mode == b"start", seconds),
            None => return 2,
        },
        _ => {
            sys::print_error(USAGE);
            return 2;
        }
    };
    let (source, directory) = (arg(2), arg(3));
    if !source.to_bytes().starts_with(b"/") {
        return 2;
    }
    sys::prepare_process();
    // An existing directory means another reader owns it.
    if sys::mkdir_private(directory).and_then(|()| sys::chdir(directory)).is_err() {
        sys::print_error(b"output directory: cannot create\n");
        return 1;
    }
    if daemon {
        start_daemon(source, seconds)
    } else {
        observe(source, seconds, None)
    }
}

fn parse_seconds(text: &[u8]) -> Option<u32> {
    let value: u32 = core::str::from_utf8(text).ok()?.parse().ok()?;
    (1..=600).contains(&value).then_some(value)
}

fn start_daemon(source: &CStr, seconds: u32) -> i32 {
    let Ok((ack, ready)) = sys::pipe() else { return 1 };
    match sys::fork() {
        Err(_) => 1,
        Ok(Fork::Parent(pid)) => {
            drop(ready);
            let mut ok = [0];
            if ack.wait_readable(3000) == Ok(true) && ack.read(&mut ok) == Ok(1) && ok == [1] {
                sys::print(b"CPMAP_GUIDANCE_STARTED\n");
                return 0;
            }
            let _ = sys::terminate(pid);
            1
        }
        Ok(Fork::Child) => {
            drop(ack);
            sys::exit_now(if sys::detach().is_ok() { observe(source, seconds, Some(ready)) } else { 1 })
        }
    }
}

fn stop(directory: &CStr) -> i32 {
    if sys::chdir(directory).and_then(|()| Fd::touch(c"stop")).and_then(Fd::close).is_err() {
        return 1;
    }
    for _ in 0..30 {
        if ended() {
            sys::print(b"CPMAP_GUIDANCE_STOPPED\n");
            return 0;
        }
        let _ = sys::sleep_ms(100);
    }
    sys::print_error(b"CPMAP_GUIDANCE_FAIL=STOP_NOT_CONFIRMED\n");
    1
}

fn ended() -> bool {
    const PREFIX: &[u8] = b"RG status=ended ";
    let mut line = [0; 64];
    Fd::open_nonblocking(c"status.txt")
        .and_then(|fd| fd.read(&mut line))
        .is_ok_and(|n| line[..n].starts_with(PREFIX))
}

#[cfg(test)]
mod tests {
    use super::parse_seconds;

    #[test]
    fn seconds_range() {
        assert_eq!(parse_seconds(b"600"), Some(600));
        for bad in [&b""[..], b"0", b"601", b"6x", b"-1", b"99999999999"] {
            assert_eq!(parse_seconds(bad), None);
        }
    }
}
