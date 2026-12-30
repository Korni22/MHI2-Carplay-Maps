
# Appended to the Dockerfile of luka-dev/qnx65-armv7-toolchain by test-reader-rs-qnx.py.
# The reader is no_std, so the QNX sysroot, binutils and Rust stages suffice (no GCC build).
FROM qnx-binutils AS reader-rs
RUN apt-get update && apt-get install -y --no-install-recommends \
        clang python3 python3-pyelftools qemu-system-arm ipxe-qemu qemu-user && \
    rm -rf /var/lib/apt/lists/*
COPY --from=rust-build /opt/rustup /opt/rustup
COPY --from=rust-build /opt/cargo  /opt/cargo
COPY --from=rust-build /opt/rust   /opt/rust
# Named context: the toolchain's .dockerignore excludes tests/.
COPY --from=qemu-fixture . /opt/qemu-fixture
# The SDP's image builder is 32-bit x86. Run it through qemu-user so that hosts which
# emulate only 64-bit x86 (Apple silicon) work without any change to the Docker VM.
RUN cd /opt/qnx650/host/linux/x86/usr/bin && for t in mkxfs mkifsf_elf; do \
        mv $t $t.i386 && \
        printf '#!/bin/sh\nexec qemu-i386 -0 "$(basename "$0")" %s/%s.i386 "$@"\n' "$PWD" "$t" > $t && \
        chmod +x $t; done
ENV RUSTUP_HOME=/opt/rustup CARGO_HOME=/opt/cargo PATH=/opt/cargo/bin:/usr/bin:/bin:/opt/qnx650/host/linux/x86/usr/bin
