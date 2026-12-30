/* SPDX-License-Identifier: GPL-3.0-or-later. Host only. */
package com.cpmap.rgi;

import java.io.*;
import java.lang.reflect.*;
import java.nio.file.*;
import java.util.*;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoHighFrequent;
import org.dsi.ifc.global.CarBCSpeed;

/** SpeedProbe from the built JAR, with the factory data classes. Usage: TestSpeedProbe WORK_DIR */
public final class TestSpeedProbe {
    static int checks;
    static long clock = 5000;
    static void ok(boolean v, String what) { checks++; if (!v) throw new AssertionError(what); }
    static void eq(Object a, Object b, String what) { ok(a.equals(b), what + ": " + a + " / " + b); }

    static void reset(String dir) {
        SpeedProbe.dir = dir; SpeedProbe.limit = 1000000L; SpeedProbe.filling = new SpeedProbe.Batch(); SpeedProbe.spare = new SpeedProbe.Batch();
        SpeedProbe.stopped = false; SpeedProbe.started = true; // no thread: the tests flush by hand
        SpeedProbe.seq = SpeedProbe.dropped = SpeedProbe.failures = SpeedProbe.written = SpeedProbe.errors = 0; SpeedProbe.reason = "none";
    }
    static DynamicVehicleInfoHighFrequent info(float real, float disp) {
        DynamicVehicleInfoHighFrequent p = new DynamicVehicleInfoHighFrequent();
        p.realVehicleSpeed = new CarBCSpeed(1, real, 0); p.vehicleSpeed = new CarBCSpeed(1, disp, 0);
        p.espWheelVelocityFrontLeft = 1.5f; p.espWheelVelocityFrontRight = 2.5f; p.espWheelVelocityRearLeft = 3.5f; p.espWheelVelocityRearRight = 4.5f;
        return p;
    }
    static List<String> csv(String dir) throws Exception { return Files.readAllLines(Paths.get(dir, "speed.csv")); }
    static String status(String dir) throws Exception { return new String(Files.readAllBytes(Paths.get(dir, "status.txt"))); }
    static String tail(String row) { return row.split(",", 4)[3]; }

    /** every interface method answers with the next stub; the clock method with the test clock */
    static Object stub(Class<?> type) {
        return Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[] {type}, (o, m, x) ->
            m.getName().equals("getSystemTimeMillis") ? (Object) Long.valueOf(clock) : m.getReturnType().isInterface() ? stub(m.getReturnType()) : null);
    }

    public static void main(String[] a) throws Exception {
        String d = a[0] + "/a";
        reset(d);
        SpeedProbe.update(info(1f, 2f), 1, 0); SpeedProbe.flush();
        eq(csv(d).get(1).split(",")[1], "-1", "no HMI clock");
        Field f = Class.forName("de.vw.mib.asl.framework.api.framework.ASLFrameworkFactory").getDeclaredField("frameworkApiInstance");
        f.setAccessible(true); f.set(null, stub(f.getType()));

        d = a[0] + "/b"; reset(d);
        SpeedProbe.update(info(50.25f, 52f), 1, 0); clock += 100;
        SpeedProbe.update(info(50.25f, 52f), 1, 0);                       // a repeat is a row
        SpeedProbe.update(info(655.35f, 0f), 129, 3);                     // special value and first-answer bit stay raw
        SpeedProbe.update(null, 2, 0);
        DynamicVehicleInfoHighFrequent half = info(0f, 7f); half.realVehicleSpeed = null; half.vehicleSpeed.speedUnit = 1; half.vehicleSpeed.speedValueState = 0;
        SpeedProbe.update(half, 1, 0);
        SpeedProbe.flush();
        List<String> r = csv(d);
        eq(r.size(), 6, "rows"); eq(r.get(0) + "\n", SpeedProbe.HEAD, "head");
        ok(r.get(1).startsWith("1,5000,"), "seq and clock"); ok(r.get(2).startsWith("2,5100,"), "clock 2");
        eq(tail(r.get(1)), "1,0,1,50.25,0,1,52.0,0,1.5,2.5,3.5,4.5", "normal"); eq(tail(r.get(2)), tail(r.get(1)), "repeat");
        eq(tail(r.get(3)), "129,3,1,655.35,0,1,0.0,0,1.5,2.5,3.5,4.5", "special"); eq(tail(r.get(4)), "2,0,,,,,,,,,,", "null");
        eq(tail(r.get(5)), "1,0,,,,0,7.0,1,1.5,2.5,3.5,4.5", "one speed missing");
        for (String l : r) eq(l.split(",", -1).length, 15, "columns");
        SpeedProbe.update(info(1f, 1f), 1, 0); SpeedProbe.flush(); SpeedProbe.flush();
        eq(csv(d).size(), 7, "append, no second head, empty flush"); ok(status(d).contains("state=logging\n") && status(d).contains("callbacks=6\nwritten=6\ndropped=0\nfailures=0\n"), status(d));

        d = a[0] + "/c"; reset(d);                                         // buffer full
        for (int i = 0; i < SpeedProbe.ROWS + 10; i++) SpeedProbe.update(info(i, i), 1, 0);
        SpeedProbe.flush(); SpeedProbe.update(info(1f, 1f), 1, 0); SpeedProbe.flush();
        eq(csv(d).size(), SpeedProbe.ROWS + 2, "bounded"); ok(status(d).contains("dropped=10\n"), "dropped counted");
        ok(csv(d).get(SpeedProbe.ROWS + 1).startsWith((SpeedProbe.ROWS + 11) + ","), "seq shows the gap");

        d = a[0] + "/d"; reset(d); SpeedProbe.limit = 2000;                // file full
        for (int i = 0; i < 100; i++) { SpeedProbe.update(info(i, i), 1, 0); SpeedProbe.flush(); }
        ok(new File(d, "speed.csv").length() <= 2000, "size limit"); ok(SpeedProbe.stopped && status(d).contains("state=stopped\nreason=full\n"), "stops when full");
        int before = SpeedProbe.seq; SpeedProbe.update(info(1f, 1f), 1, 0); eq(SpeedProbe.seq, before, "stopped does nothing");

        Files.write(Paths.get(a[0], "file"), new byte[1]);                 // directory cannot be made
        reset(a[0] + "/file/x");
        for (int i = 0; i < SpeedProbe.GIVE_UP; i++) { ok(!SpeedProbe.stopped, "keeps trying"); SpeedProbe.update(info(i, i), 1, 0); SpeedProbe.flush(); }
        ok(SpeedProbe.stopped && SpeedProbe.reason.equals("write-errors") && SpeedProbe.dropped == SpeedProbe.GIVE_UP, "gives up");

        reset(a[0] + "/e"); SpeedProbe.filling = null;                     // an exception inside stays inside
        SpeedProbe.update(info(1f, 1f), 1, 0); eq(SpeedProbe.failures, 1, "contained");

        d = a[0] + "/f"; reset(d); SpeedProbe.started = false; SpeedProbe.period = 50; // the real thread, callers in parallel
        Thread[] t = new Thread[4];
        for (int i = 0; i < 4; i++) { t[i] = new Thread(() -> { for (int k = 0; k < 500; k++) { SpeedProbe.update(info(k, k), 1, 0); if (k % 50 == 0) try { Thread.sleep(5); } catch (InterruptedException e) { } } }); t[i].start(); }
        for (Thread x : t) x.join();
        for (int i = 0; i < 100 && SpeedProbe.written + SpeedProbe.dropped < 2000; i++) Thread.sleep(50);
        eq(SpeedProbe.written + SpeedProbe.dropped, 2000, "all rows accounted for"); eq(csv(d).size() - 1, SpeedProbe.written, "rows on disk");
        Set<String> seen = new HashSet<>(); for (String l : csv(d)) ok(seen.add(l.split(",")[0]), "seq twice");
        boolean daemon = false; for (Thread x : Thread.getAllStackTraces().keySet()) if (x.getName().equals("SPEED-PROBE")) daemon = x.isDaemon();
        ok(daemon, "daemon thread"); SpeedProbe.stopped = true;
        System.out.println("SpeedProbe checks: " + checks);
    }
}
