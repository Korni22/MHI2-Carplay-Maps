#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the speed probe JAR: com.cpmap.rgi.SpeedProbe and the patched factory dispatcher, nothing else.
Usage: build.py --java-home JDK --stock-jar CONVERTED_LSD_JAR --asm asm-9.7.jar --output OUT_DIR (fresh)
The converted K4525 HMI JAR and everything built from it stay out of Git. Needs JDK 8 to 21 (class files for Java 8 are converted to version 46)."""
import argparse, hashlib, os, subprocess, zipfile
from pathlib import Path

H = Path(__file__).resolve().parent
ASM_SHA = "adf46d5e34940bdf148ecdd26a9ee8eea94496a72034ff7141066b3eea5c4e9d"      # Maven Central org.ow2.asm:asm:9.7
STOCK = "de/esolutions/fw/dsi/carvehiclestates/DSICarVehicleStatesDispatcher.class"
STOCK_SHA = "10239ae3d522c69fb10a22a7ab6c52c616f1862d84bc6a419774d4271daed43c"    # K4525 / MU1367, converted from lsd.jxe
NEEDS = ("org/dsi/ifc/carvehiclestates/DynamicVehicleInfoHighFrequent", "org/dsi/ifc/global/CarBCSpeed",
         "de/vw/mib/asl/framework/api/framework/ASLFrameworkFactory", "de/vw/mib/asl/framework/api/framework/ASLFactoryBase",
         "de/vw/mib/asl/framework/api/framework/ASLFrameworkAPI", "de/vw/mib/asl/framework/api/framework/Services",
         "de/vw/mib/timer/TimerManager")

def sha(b): return hashlib.sha256(b).hexdigest()

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for n in ("java-home", "stock-jar", "asm", "output"): p.add_argument("--" + n, type=Path, required=True)
    a = p.parse_args()
    assert sha(a.asm.read_bytes()) == ASM_SHA, "asm-9.7.jar checksum"
    out = a.output.resolve(); out.mkdir(parents=True)
    J = a.java_home / "bin"; run = lambda *c: subprocess.run([str(x) for x in c], check=True)
    with zipfile.ZipFile(a.stock_jar) as z:
        raw = z.read(STOCK); assert sha(raw) == STOCK_SHA, "not the K4525 dispatcher"
        for n in NEEDS: z.extract(n + ".class", out / "fw")
    (out / "stock.class").write_bytes(raw)
    run(J / "javac", "-nowarn", "-d", out / "tool", "-cp", a.asm, H / "SpeedProbePatch.java")
    run(J / "javac", "-nowarn", "-Xlint:-options", "-g:none", "-encoding", "UTF-8", "--release", "8", "-cp", out / "fw", "-d", out / "cls", H / "SpeedProbe.java")
    tool = (J / "java", "-cp", "%s%s%s" % (out / "tool", os.pathsep, a.asm), "SpeedProbePatch")
    new = {}
    for f in sorted((out / "cls").rglob("*.class")):
        run(*tool, "old", f, out / "one.class"); new[f.relative_to(out / "cls").as_posix()] = (out / "one.class").read_bytes()
    run(*tool, "hook", out / "stock.class", out / "one.class"); new[STOCK] = (out / "one.class").read_bytes()
    assert sorted(new) == ["com/cpmap/rgi/SpeedProbe$Batch.class", "com/cpmap/rgi/SpeedProbe.class", STOCK], sorted(new)
    assert all(d[4:8] == b"\0\0\0\x2e" for d in new.values()), "class version 46 needed (the unit's J9)"
    jar = out / "SpeedProbe.jar"
    with zipfile.ZipFile(jar, "w", zipfile.ZIP_DEFLATED) as z:
        for n in sorted(new): z.writestr(zipfile.ZipInfo(n, (2026, 12, 30, 0, 0, 0)), new[n], zipfile.ZIP_DEFLATED)
    h = sha(jar.read_bytes())
    script = (H / "speed-probe.sh").read_text(); assert script.count("@JAR_SHA@") == 1
    (out / "speed-probe.sh").write_text(script.replace("@JAR_SHA@", h))
    print(h, jar)

if __name__ == "__main__": main()
