# Guidance reader in Rust (experimental)

A port of [`../reader/reader.c`](../reader/reader.c) (v1.4.4-e). It is **not packaged and
not vehicle-tested**; `rgi-observer` in the releases is still the C build.

Wire format, file names, limits, retry policy and exit codes match the C reader. `status.txt`
reports `build=MU1367-reader-rs-v0.1`, so diagnostics show which one ran. Deliberate differences:

- `SECONDS` accepts digits only (`strtoul` also took leading blanks and signs).
- A failed status write also removes its temporary file.
- A failed output directory prints a fixed message instead of the `perror` text.
- An internal error (bounds, overflow) exits with 101 instead of continuing.

The crate is `no_std` with no heap: it needs only the factory `libc.so.3`. All `unsafe` is in
`src/sys.rs`; the compiler rejects it in the other library modules.

## Tests

```sh
# Host: clang, cargo, JDK. No OEM files. `--implementation c` runs the C baseline.
python3 ../../tests/test-reader-rs.py --java "$JDK" --output result.json

# QNX 6.5 in QEMU with the factory libc and pipe: Docker, the toolchain checkout
# (luka-dev/qnx65-armv7-toolchain, 9c5340ad), and the K4525 MU1367 firmware.
python3 ../../tests/test-reader-rs-qnx.py --toolchain "$QNX_TOOLCHAIN" \
  --firmware "$FIRMWARE" --context "$DOCKER_CONTEXT" --output "$OUT"
```

The host suite uses the real mailbox and freshness Java classes with stand-ins for
`LiveBridge` and `LaneEvidence`, which need the OEM stock JAR. The full HMI bridge has not
been run against this port.
