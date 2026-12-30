#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests of the speed probe. Environment:
  OUT       output folder of build.py
  JAVA_HOME JDK 8 to 21
  STOCK_JAR converted K4525 HMI JAR
  LSD_SH    lsd.sh as v1.7.3 leaves it (K4525 lsd.sh with its merge-openwl.sh applied); without it a small synthetic one is used
Not covered: the unit's J9 and ksh, and real vehicle data."""
import hashlib, os, re, shutil, stat, subprocess, sys, tempfile, unittest
from pathlib import Path

T = Path(__file__).resolve().parent; H = T.parent
OUT = Path(os.environ["OUT"]).resolve(); J = Path(os.environ["JAVA_HOME"]) / "bin"; STOCK = os.environ["STOCK_JAR"]
sys.path.insert(0, str(H))
import analyze
SHELLS = [s for s in ("/bin/ksh", "/bin/bash", "/bin/dash") if os.path.exists(s)]
SYNTHETIC = """#!/bin/ksh
BASE_DIR=/mnt/app/eso/hmi
BOOTCLASSPATH=-Xbootclasspath/a:/ifs/lsd.jxe
export LD_PRELOAD=/x.so
# OPENWL_BEGIN test
OPENWL=
BOOTCLASSPATH="$BOOTCLASSPATH -Xbootclasspath/p:${OPENWL}$BASE_DIR/lsd/jars/VCMenu.jar"
# OPENWL_END
$J9 $VMOPTIONS $BOOTCLASSPATH -jxe $HMI_JXE &
unset LD_PRELOAD
"""
LSD_TEXT = Path(os.environ["LSD_SH"]).read_text() if os.environ.get("LSD_SH") else SYNTHETIC
sha = lambda b: hashlib.sha256(b).hexdigest()

class Java(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.w)
    def java(self, src, cp, *args, props=()):
        cls = self.w / "cls"; cls.mkdir(exist_ok=True)
        subprocess.run([J / "javac", "-nowarn", "-d", cls, "-cp", "%s:%s" % (OUT / "SpeedProbe.jar", OUT / "fw_all") , T / src], check=True)
        return subprocess.run([J / "java", "-Xverify:all", *props, "-cp", "%s:%s" % (cls, cp), *args], capture_output=True, text=True, timeout=60)
    @classmethod
    def setUpClass(cls):
        # javac cannot read some classes of the converted JAR, so it gets only the packages the tests need
        subprocess.run(["unzip", "-q", "-o", STOCK, "de/esolutions/fw/*", "org/dsi/ifc/*", "de/vw/mib/asl/framework/api/framework/*", "de/vw/mib/timer/*", "-d", str(OUT / "fw_all")], check=True)
    def test_probe(self):
        r = self.java("TestSpeedProbe.java", "%s:%s" % (OUT / "SpeedProbe.jar", STOCK), "com.cpmap.rgi.TestSpeedProbe", str(self.w))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); print(r.stdout.strip())
    def test_dispatcher_unchanged(self):
        stock = self.java("Dispatch.java", STOCK, "Dispatch")
        self.assertEqual(stock.returncode, 0, stock.stderr); self.assertIn("new updateDynamicVehicleInfoHighFrequent 33.0 1", stock.stdout)
        new = self.java("Dispatch.java", "%s:%s" % (OUT / "SpeedProbe.jar", STOCK), "Dispatch", props=["-Dprobe=1"])
        self.assertEqual((new.returncode, new.stdout), (0, stock.stdout), new.stderr)
        self.assertIn("probe seq=7 valid=1,129 instance=4", new.stderr)
    def test_dispatcher_without_probe_class(self):
        """SpeedProbe missing: the factory code still runs"""
        only = self.w / "only"; only.mkdir()
        subprocess.run(["unzip", "-q", OUT / "SpeedProbe.jar", "de/*", "-d", only], check=True)
        stock = self.java("Dispatch.java", STOCK, "Dispatch"); new = self.java("Dispatch.java", "%s:%s" % (only, STOCK), "Dispatch")
        self.assertEqual((new.returncode, new.stdout), (0, stock.stdout), new.stderr)

class Unit(unittest.TestCase):
    """speed-probe.sh and the lsd.sh block in a fake root"""
    def setUp(self):
        self.r = Path(tempfile.mkdtemp()); self.addCleanup(self.clean)
        for d in ("mnt/app/eso/hmi/lsd", "mnt/app/carplay-mu1367-openwl-s2", "mnt/persist", "ramdisk", "ifs", "in", "bin"): (self.r / d).mkdir(parents=True)
        self.lsd = self.r / "mnt/app/eso/hmi/lsd/lsd.sh"; self.lsd.write_text(LSD_TEXT); self.lsd.chmod(0o750)
        L = self.r / "mnt/app/carplay-mu1367-openwl-s2"
        (L / "STATE").write_text("installed\n"); (L / "VERSION").write_text("MU1367-v1.7.3-8fed44ca9768\n"); (L / "installed.index").write_text("k19 %s\n" % sha(self.lsd.read_bytes()))
        self.exe(L / "verify", '#!/bin/sh\nexec shasum -a 256 "$1" | cut -c1-64\n')
        (self.r / "ifs/lsd.jxe").write_bytes(b"jxe")
        shutil.copy(OUT / "SpeedProbe.jar", self.r / "in/SpeedProbe.jar")
        s = (OUT / "speed-probe.sh").read_text(); s = re.sub(r"(?m)^JXE_SHA=.*$", "JXE_SHA=" + sha(b"jxe"), s)
        (self.r / "in/speed-probe.sh").write_text(s)
        self.root = self.r / "mnt/app/carplay-mu1367-speed-probe"; self.flag = self.r / "mnt/persist/speed-probe.arm"
        # mount -uw / -ur on a directory: write permission stands in for the partition state
        self.exe(self.r / "bin/mount", '#!/bin/sh\necho "$@" >> "%s/mounts"\n[ -e "%s/no-remount" ] && exit 1\ncase "$2" in /mnt/*) D="%s$2";; *) D=$2;; esac\ncase $1 in -uw) chmod u+w "$D";; -ur) chmod u-w "$D";; esac\n' % ((self.r,) * 3))
        self.env = dict(os.environ, PATH="%s:%s" % (self.r / "bin", os.environ["PATH"]), CPMAP_TEST_ROOT=str(self.r))
    def clean(self):
        for d in ("mnt/app", "mnt/persist"): (self.r / d).chmod(0o755)
        shutil.rmtree(self.r)
    def exe(self, p, text): p.write_text(text); p.chmod(0o755)
    def run_(self, action, ok=True, sh="/bin/ksh", script=None):
        p = subprocess.run([sh, script or self.r / "in/speed-probe.sh", action], env=self.env, capture_output=True, text=True, timeout=60)
        out = p.stdout + p.stderr
        self.assertEqual(p.returncode == 0, ok, out); self.assertFalse((self.r / "ramdisk/.carplay-guidance-install-lock").exists(), out)
        self.assertEqual(list(self.lsd.parent.glob("*speed-probe-new")), [], out); return out
    def boot(self, sh="/bin/ksh", mode="normal"):
        """the class path J9 gets: everything from BOOTCLASSPATH= to the launch, with the unit's paths in the fake root"""
        t = self.lsd.read_text(); a = t.index("BOOTCLASSPATH=-X"); b = re.search(r"(?m)^\$J9 .*$", t).start()
        body = re.sub(r"(?<![\w}])/(mnt|ramdisk)/", lambda m: "%s/%s/" % (self.r, m.group(1)), t[a:b]).replace("mount -uw %s/mnt" % self.r, "mount -uw /mnt")
        body = re.sub(r"(?m)^export LD_PRELOAD=.*$", "", body)
        f = self.r / "boot.sh"; f.write_text("info(){ :; }\nDSITRACER_ACTIVATED=no\nBASE_DIR=/mnt/app/eso/hmi\nRUN_MODE=%s\n" % mode + body + '\necho "$BOOTCLASSPATH"\n')
        p = subprocess.run([sh, f], env=self.env, capture_output=True, text=True, timeout=60); self.assertEqual((p.returncode, p.stderr), (0, "")); return p.stdout.strip()

    def test_cycle(self):
        for sh in ("/bin/ksh", "/bin/bash"):
            with self.subTest(sh):
                before = self.lsd.read_bytes(); plain = self.boot(sh)
                self.assertIn("install=OK", self.run_("install", sh=sh))
                self.assertEqual(stat.S_IMODE(self.lsd.stat().st_mode), 0o750)
                diff = [l for l in self.lsd.read_text().splitlines() if l not in before.decode().splitlines()]
                self.assertTrue(diff[0].startswith("# SPEED_PROBE_BEGIN") and diff[-1] == "# SPEED_PROBE_END")
                start = self.lsd.read_bytes().index(b"# SPEED_PROBE_BEGIN"); end = self.lsd.read_bytes().index(b"# SPEED_PROBE_END\n") + 18
                self.assertEqual(self.lsd.read_bytes()[:start] + self.lsd.read_bytes()[end:], before)
                self.assertEqual(self.boot(sh), plain, "nothing before arm")
                saved = self.root / "speed-probe.sh"
                self.assertIn("arm=OK", self.run_("arm", sh=sh, script=saved)); self.assertIn("ARMED=yes", self.run_("status", sh=sh, script=saved))
                jar = "%s/SpeedProbe.jar" % self.root
                self.assertEqual(self.boot(sh), plain.replace("-Xbootclasspath/p:", "-Xbootclasspath/p:%s:" % jar)); self.assertFalse(self.flag.exists())
                self.assertIn("THIS_START_probe=on", self.run_("status", sh=sh, script=saved))
                self.assertEqual(self.boot(sh), plain, "one start only")
                self.run_("arm", sh=sh, script=saved)
                self.assertIn("uninstall=OK", self.run_("uninstall", sh=sh, script=saved))
                self.assertEqual((self.lsd.read_bytes(), stat.S_IMODE(self.lsd.stat().st_mode)), (before, 0o750))
                self.assertFalse(self.root.exists() or self.flag.exists()); self.assertIn("STATE=absent", self.run_("status", sh=sh))
                (self.r / "ramdisk/speed-probe-boot").unlink()
    def test_block_in_every_shell(self):
        self.run_("install"); plain = self.boot()
        for sh in SHELLS:
            if sh == "/bin/dash": continue      # [[ is ksh and bash only, as in the factory file
            self.run_("arm"); self.assertIn("speed-probe/SpeedProbe.jar:", self.boot(sh)); self.assertEqual(self.boot(sh), plain)
    def test_flag_cannot_be_removed(self):
        self.run_("install"); plain = self.boot(); self.run_("arm")
        (self.r / "mnt/persist").chmod(0o555); (self.r / "no-remount").touch()
        for _ in range(2): self.assertEqual(self.boot(), plain)
        self.assertIn("probe=off", (self.r / "ramdisk/speed-probe-boot").read_text()); self.assertTrue(self.flag.exists())
        (self.r / "no-remount").unlink()
        self.assertIn("SpeedProbe.jar", self.boot()); self.assertFalse(self.flag.exists())
    def test_no_jar_and_software_update(self):
        self.run_("install"); plain = self.boot(); self.run_("arm")
        self.assertEqual(self.boot(mode="swdl"), plain); self.assertTrue(self.flag.exists())
        (self.root / "SpeedProbe.jar").unlink(); self.assertEqual(self.boot(), plain); self.assertFalse(self.flag.exists())
        self.assertIn("NOT_INSTALLED_CORRECTLY", self.run_("arm", ok=False))
    def test_read_only_partitions(self):
        before = self.lsd.read_bytes()
        for d in ("mnt/app", "mnt/persist"): (self.r / d).chmod(0o555)
        self.run_("install"); self.run_("arm"); self.run_("uninstall")
        self.assertEqual(self.lsd.read_bytes(), before)
        for d in ("mnt/app", "mnt/persist"): self.assertEqual(stat.S_IMODE((self.r / d).stat().st_mode), 0o555, d)
        (self.r / "no-remount").touch(); self.assertIn("APP_NOT_WRITABLE", self.run_("install", ok=False)); self.assertFalse(self.root.exists())
    def test_refusals(self):
        before = self.lsd.read_bytes(); L = self.r / "mnt/app/carplay-mu1367-openwl-s2"
        def bad(path, data, why):
            old = path.read_bytes(); path.write_bytes(data); keep = self.lsd.read_bytes()
            self.assertIn(why, self.run_("install", ok=False)); self.assertEqual(self.lsd.read_bytes(), keep); self.assertFalse(self.root.exists()); path.write_bytes(old)
        bad(L / "STATE", b"removed\n", "V1.7.3"); bad(L / "VERSION", b"MU1367-v1.7.2-x\n", "V1.7.3")
        bad(self.r / "ifs/lsd.jxe", b"other", "FIRMWARE"); bad(self.r / "in/SpeedProbe.jar", b"other", "JAR_CHECKSUM")
        launch = re.search(rb"(?m)^\$J9 .*\n", before).group(0)
        for text in (before.replace(launch, launch * 2), before.replace(launch, b""), before.replace(b"-Xbootclasspath/p:", b"-Xbootclasspath/x:"),
                     before.replace(b"# OPENWL_END\n", b""), before + b'BOOTCLASSPATH="$BOOTCLASSPATH -Xbootclasspath/p:/x.jar"\n', before + b"if\n"):
            bad(self.lsd, text, "PREPARE_NOTHING_CHANGED")
        bad(self.lsd, before + b"# SPEED_PROBE_BEGIN\n", "ALREADY_THERE_unknown")
        self.exe(self.r / "bin/df", '#!/bin/sh\necho "Filesystem 1024-blocks Used Available Capacity Mounted on"\necho "/dev/x 100 90 10 90% /mnt/app"\n')
        self.assertIn("ONLY_10_KB_FREE", self.run_("install", ok=False)); (self.r / "bin/df").unlink()
        lock = self.r / "ramdisk/.carplay-guidance-install-lock"; lock.mkdir()
        p = subprocess.run(["/bin/ksh", self.r / "in/speed-probe.sh", "install"], env=self.env, capture_output=True, text=True)
        self.assertIn("ANOTHER_INSTALLER", p.stdout); self.assertTrue(lock.exists(), "another installer's lock stays"); lock.rmdir()
        self.assertIn("NO_LOG_YET", self.run_("logs", ok=False)); self.assertIn("UNKNOWN_ACTION", self.run_("x", ok=False))
        self.assertEqual(self.lsd.read_bytes(), before)
        self.run_("install"); self.assertIn("ALREADY_THERE_installed", self.run_("install", ok=False))
    def test_lsd_changed_by_someone_else(self):
        self.run_("install"); self.run_("arm"); mixed = self.lsd.read_bytes() + b"# another tool\n"; self.lsd.write_bytes(mixed)
        self.assertIn("LSD_SH_lsd-changed", self.run_("uninstall", ok=False))
        self.assertEqual(self.lsd.read_bytes(), mixed); self.assertTrue(self.root.exists()); self.assertFalse(self.flag.exists())
        self.assertIn("NOT_INSTALLED_CORRECTLY", self.run_("arm", ok=False))
    def test_damaged_original(self):
        self.run_("install"); new = self.lsd.read_bytes(); (self.root / "original").write_bytes(b"x")
        self.assertIn("SAVED_ORIGINAL_DAMAGED", self.run_("uninstall", ok=False)); self.assertEqual(self.lsd.read_bytes(), new)
    def test_interrupted_before_swap(self):
        before = self.lsd.read_bytes(); self.exe(self.r / "bin/mv", "#!/bin/sh\nexit 1\n")
        self.assertIn("SWAP_LSD_SH", self.run_("install", ok=False)); self.assertEqual(self.lsd.read_bytes(), before); self.assertFalse(self.root.exists())
        (self.r / "bin/mv").unlink(); self.run_("install"); self.lsd.write_bytes(before)      # power lost before the swap
        self.assertIn("STATE=not-in-lsd", self.run_("status")); self.run_("uninstall"); self.assertEqual(self.lsd.read_bytes(), before); self.assertFalse(self.root.exists())
    def test_logs(self):
        self.run_("install"); d = self.r / "ramdisk/speed-probe"; d.mkdir(); (d / "speed.csv").write_text("seq\n1\n"); (d / "status.txt").write_text("state=logging\nwritten=1\n")
        self.assertEqual(self.run_("logs"), "seq\n1\n"); self.assertIn("LOG written=1", self.run_("status"))

class Mac(unittest.TestCase):
    """probe.sh with a stand-in for ssh"""
    def test_steps(self):
        w = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, w)
        (w / "ssh").write_text('#!/bin/bash\necho "${@: -1}" >> %s/calls\ncat > /dev/null\ncase "${@: -1}" in *install*) echo SPEED_PROBE_install=OK;; *" arm"*) echo SPEED_PROBE_FAIL=x; exit 1;; *logs*) printf "%%s\\n" "%s" 1,10,10,1,0,1,5.0,0,1,6.0,0,0.0,0.0,0.0,0.0;; esac\n' % (w, analyze_head()))
        (w / "ssh").chmod(0o755); env = dict(os.environ, PATH="%s:%s" % (w, os.environ["PATH"]), LOGDIR=str(w / "logs"))
        go = lambda s: subprocess.run([H / "probe.sh", OUT, s], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        r = go("install"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertEqual(len((w / "calls").read_text().splitlines()), 2)
        r = go("arm"); self.assertNotEqual(r.returncode, 0); self.assertNotIn("now restart", r.stdout)
        r = go("logs"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn("callbacks: 1", r.stdout)
        self.assertNotRegex((H / "probe.sh").read_text() + (H / "speed-probe.sh").read_text(), r"\b(reboot|shutdown|slay)\b")

def analyze_head(): return "seq,t_ms,wall_ms,valid,instance,real_state,real_value,real_unit,disp_state,disp_value,disp_unit,wheel_fl,wheel_fr,wheel_rl,wheel_rr"

class Analysis(unittest.TestCase):
    def test_summary(self):
        row = lambda n, t, valid, real, disp, unit=0: "%d,%d,1,%d,0,1,%s,0,1,%s,%d,0,0,0,0" % (n, t, valid, real, disp, unit)
        text = "\n".join([analyze_head(), row(1, 100, 129, 50.0, 52.0), row(2, 200, 1, 50.0, 52.0), row(3, 300, 1, 51.0, 53.0), row(6, 700, 1, 655.35, 53.0),
                          "7,800,1,2,0,,,,,,,,,,", analyze_head(), row(1, 5, 1, 100.0, 64.0, 1), "2,9,1"]) + "\n"
        with tempfile.NamedTemporaryFile("w", suffix=".csv") as f:
            f.write(text); f.flush(); runs = analyze.runs(f.name)
        self.assertEqual([len(r) for r in runs], [5, 1]); s = analyze.summary(runs[0])
        for want in ("callbacks: 5, missing (dropped): 2", "rate: 5.71 per second", "interval ms: min 100, median 100, p95 100, max 100", "valid flag 1: 4 of 5",
                     "realVehicleSpeed: usable 3 of 5 (60.0%), special values 1, repeats 1 of 3", "median +2.00, min +2.00, max +2.00 km/h (3 rows)"): self.assertIn(want, s)
        self.assertIn("median +3.00", analyze.summary(runs[1]))

if __name__ == "__main__": unittest.main(verbosity=2)
