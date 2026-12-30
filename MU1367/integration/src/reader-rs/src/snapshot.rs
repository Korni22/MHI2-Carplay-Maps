/* SPDX-License-Identifier: GPL-3.0-or-later */
//! Validation and compaction of one RGI1 driver snapshot. Pure; no I/O.

pub const SNAP: usize = 33088;
pub const HEADER: usize = 64;
const SLOTS: u32 = 16;
const STRIDE: usize = 2064;
const SLOT_HEADER: usize = 16;
const MAX_PAYLOAD: usize = 2048;
const MAX_TLVS: usize = 256;

const _: () = assert!(HEADER + SLOTS as usize * STRIDE == SNAP);
const _: () = assert!(SLOT_HEADER + MAX_PAYLOAD == STRIDE);

/// Little-endian u32 at `at`. Callers pass offsets inside fixed-size headers.
pub fn u32_at(b: &[u8], at: usize) -> u32 {
    u32::from_le_bytes([b[at], b[at + 1], b[at + 2], b[at + 3]])
}

fn u16_at(b: &[u8], at: usize) -> u16 {
    u16::from_le_bytes([b[at], b[at + 1]])
}

/// Every TLV must be complete and at least as long as its own 4-byte header.
fn valid_tlvs(mut rest: &[u8]) -> bool {
    let mut count = 0;
    while !rest.is_empty() {
        count += 1;
        if rest.len() < 4 || count > MAX_TLVS {
            return false;
        }
        let n = usize::from(u16::from_be_bytes([rest[0], rest[1]]));
        if n < 4 || n > rest.len() {
            return false;
        }
        rest = &rest[n..];
    }
    true
}

/// Validate the complete envelope before publishing any slot, then copy the header and
/// the used part of each slot, oldest first. Returns the compact length, or `None`.
/// Field widths, UTF-8 and state transitions are the Java decoder's job.
pub fn pack(b: &[u8; SNAP], compact: &mut [u8; SNAP]) -> Option<usize> {
    let (session, seq, count) = (u32_at(b, 16), u32_at(b, 20), u32_at(b, 24));
    let active = u32_at(b, 36);
    if &b[..4] != b"RGI1"
        || u32_at(b, 4) != 1
        || u32_at(b, 8) != SNAP as u32
        || u32_at(b, 12) & 1 != 0
        || u32_at(b, 28) > 1
        || u32_at(b, 32) != 0
        || active > 1
        || u32_at(b, 44) >= 1_000_000_000
        || count != seq.min(SLOTS)
        || (active == 0 && seq != 0)
        || (active != 0 && session == 0)
        || b[48..HEADER].iter().any(|&v| v != 0)
    {
        return None;
    }
    compact[..HEADER].copy_from_slice(&b[..HEADER]);
    let mut used = HEADER;
    for i in 0..count {
        let s = seq - count + 1 + i;
        let at = HEADER + ((s - 1) % SLOTS) as usize * STRIDE;
        let slot = &b[at..at + STRIDE];
        let id = u16_at(slot, 4);
        let length = usize::from(u16_at(slot, 6));
        if u32_at(slot, 0) != s
            || u32_at(slot, 8) != session
            || u32_at(slot, 12) != 0
            || length > MAX_PAYLOAD
            || !matches!(id, 0x5201 | 0x5202 | 0x5204)
            || !valid_tlvs(&slot[SLOT_HEADER..SLOT_HEADER + length])
        {
            return None;
        }
        let n = SLOT_HEADER + length;
        compact[used..used + n].copy_from_slice(&slot[..n]);
        used += n;
    }
    Some(used)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::boxed::Box;

    fn put(b: &mut [u8], at: usize, v: u32) {
        b[at..at + 4].copy_from_slice(&v.to_le_bytes());
    }

    fn sample(seq: u32, length: u16) -> Box<[u8; SNAP]> {
        let mut b = Box::new([0u8; SNAP]);
        b[..4].copy_from_slice(b"RGI1");
        put(&mut b[..], 4, 1);
        put(&mut b[..], 8, SNAP as u32);
        put(&mut b[..], 16, 7);
        put(&mut b[..], 20, seq);
        let count = seq.min(16);
        put(&mut b[..], 24, count);
        put(&mut b[..], 36, 1);
        for i in 0..count {
            let s = seq - count + 1 + i;
            let at = 64 + ((s - 1) % 16) as usize * STRIDE;
            put(&mut b[..], at, s);
            b[at + 4..at + 6].copy_from_slice(&0x5201u16.to_le_bytes());
            b[at + 6..at + 8].copy_from_slice(&length.to_le_bytes());
            put(&mut b[..], at + 8, 7);
            if length > 0 {
                b[at + 16..at + 18].copy_from_slice(&length.to_be_bytes());
            }
        }
        b
    }

    fn run(b: &[u8; SNAP]) -> Option<usize> {
        pack(b, &mut Box::new([0; SNAP]))
    }

    #[test]
    fn sizes() {
        assert_eq!(run(&sample(0, 0)), Some(64));
        assert_eq!(run(&sample(3, 10)), Some(64 + 3 * 26));
        assert_eq!(run(&sample(40, 2048)), Some(SNAP));
        assert_eq!(run(&sample(u32::MAX, 4)), Some(64 + 16 * 20));
    }

    #[test]
    fn slots_are_oldest_first() {
        let b = sample(20, 4);
        let mut out = [0; SNAP];
        pack(&b, &mut out).unwrap();
        for i in 0..16 {
            assert_eq!(u32_at(&out, 64 + i * 20), 5 + i as u32);
        }
    }

    #[test]
    fn rejects_each_damaged_field() {
        for at in [0, 4, 8, 12, 20, 24, 28, 32, 36, 48, 63, 64, 68, 72, 76, 80] {
            let mut b = sample(3, 8);
            b[at] ^= if at == 28 || at == 36 { 2 } else { 1 };
            assert_eq!(run(&b), None, "offset {at}");
        }
    }

    #[test]
    fn rejects_bad_lengths() {
        let mut b = sample(1, 8);
        b[70..72].copy_from_slice(&2049u16.to_le_bytes());
        assert_eq!(run(&b), None);
        // TLV that would never advance, is truncated, or runs past the payload.
        for n in [0u16, 3, 5, 7, 9, 0xffff] {
            let mut b = sample(1, 8);
            b[80..82].copy_from_slice(&n.to_be_bytes());
            assert_eq!(run(&b), None, "tlv {n}");
        }
    }
}
