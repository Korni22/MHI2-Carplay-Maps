#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Summary of a speed probe CSV: callback rate, repeats, validity, special values, real against displayed speed.
Usage: analyze.py speed.csv"""
import csv, statistics, sys

SPECIAL = 655.0     # 16-bit raw 0xFFFD to 0xFFFF times 0.01: "not available" and similar, not a speed
MPH = 1.609344

def pct(v, p): return v[min(len(v) - 1, int(p * len(v)))]
def share(n, of): return "%d of %d (%.1f%%)" % (n, of, 100.0 * n / of if of else 0.0)

def runs(path):
    """One list of rows for each HMI start; a head line starts a run. A cut last line is dropped."""
    out, head = [], None
    with open(path, newline="") as f:
        for r in csv.reader(f):
            if r and r[0] == "seq": head = r; out.append([])
            elif head and len(r) == len(head): out[-1].append(dict(zip(head, r)))
    return [r for r in out if r]

def kmh(row, name):
    """Usable speed in km/h, else None."""
    if row[name + "_state"] != "1" or int(row["valid"]) & 0x7F != 1: return None
    v = float(row[name + "_value"])
    return None if v >= SPECIAL else v * MPH if row[name + "_unit"] == "1" else v

def summary(rows):
    out = ["callbacks: %d, missing (dropped): %d" % (len(rows), int(rows[-1]["seq"]) - int(rows[0]["seq"]) + 1 - len(rows))]
    clock = "t_ms" if all(int(r["t_ms"]) > 0 for r in rows) else "wall_ms"
    t = [int(r[clock]) for r in rows]; span = (t[-1] - t[0]) / 1000.0
    out.append("clock: %s, duration: %.1f s, rate: %s" % (clock, span, "%.2f per second" % ((len(rows) - 1) / span) if span > 0 else "-"))
    seqs = [int(r["seq"]) for r in rows]
    gaps = sorted(b - a for a, b, m, n in zip(t, t[1:], seqs, seqs[1:]) if n == m + 1)
    if gaps: out.append("interval ms: min %d, median %g, p95 %d, max %d" % (gaps[0], statistics.median(gaps), pct(gaps, .95), gaps[-1]))
    out.append("valid flag 1: " + share(sum(int(r["valid"]) & 0x7F == 1 for r in rows), len(rows)))
    for name, label in (("real", "realVehicleSpeed"), ("disp", "vehicleSpeed (displayed)")):
        there = [r for r in rows if r[name + "_state"] != ""]
        if not there: out.append(label + ": never present"); continue
        key = lambda r: (r[name + "_state"], r[name + "_value"], r[name + "_unit"])
        same = sum(key(a) == key(b) for a, b in zip(there, there[1:]))
        ch = [int(b[clock]) - int(a[clock]) for a, b in zip([r for i, r in enumerate(there) if i == 0 or key(r) != key(there[i - 1])],
              [r for i, r in enumerate(there) if i == 0 or key(r) != key(there[i - 1])][1:])]
        good = [v for v in (kmh(r, name) for r in there) if v is not None]
        out.append("%s: usable %s, special values %d, repeats %s, states %s, units %s" % (label, share(len(good), len(rows)),
            sum(float(r[name + "_value"]) >= SPECIAL for r in there), share(same, len(there) - 1),
            sorted({r[name + "_state"] for r in there}), sorted({r[name + "_unit"] for r in there})))
        if ch: out.append("  time between changes ms: median %g, max %d" % (statistics.median(ch), max(ch)))
        if good: out.append("  range %.2f to %.2f km/h" % (min(good), max(good)))
    d = sorted(b - a for a, b in ((kmh(r, "real"), kmh(r, "disp")) for r in rows) if a is not None and b is not None and a > 5)
    if d: out.append("displayed minus real above 5 km/h: median %+.2f, min %+.2f, max %+.2f km/h (%d rows)" % (statistics.median(d), d[0], d[-1], len(d)))
    return "\n".join(out)

if __name__ == "__main__":
    if len(sys.argv) != 2: sys.exit(__doc__)
    found = runs(sys.argv[1])
    if not found: sys.exit("no rows")
    for n, r in enumerate(found, 1): print("--- run %d" % n); print(summary(r))
