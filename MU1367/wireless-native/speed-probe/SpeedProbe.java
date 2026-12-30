/* SPDX-License-Identifier: GPL-3.0-or-later */
package com.cpmap.rgi;

import java.io.File;
import java.io.FileOutputStream;
import de.vw.mib.asl.framework.api.framework.ASLFrameworkFactory;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoHighFrequent;
import org.dsi.ifc.global.CarBCSpeed;

/**
 * Logs every DSICarVehicleStates attribute 14 callback (both speeds and the four wheel speeds) to a CSV on the RAM disk.
 * Passive: called at the start of the factory dispatcher's method, requests nothing and changes nothing. The callback only
 * copies numbers into a fixed buffer; one daemon thread writes the file about once a second. Raw factory values: the valid
 * argument may carry bit 0x80 (first answer to a new subscription), and speeds of 655 and more are the bus's special values.
 */
public final class SpeedProbe implements Runnable {
    static final int ROWS = 1024;          // per flush, about one second
    static final int GIVE_UP = 20;         // failed flushes in a row
    static final String HEAD = "seq,t_ms,wall_ms,valid,instance,real_state,real_value,real_unit,"
            + "disp_state,disp_value,disp_unit,wheel_fl,wheel_fr,wheel_rl,wheel_rr\n";
    static final Object LOCK = new Object();
    // not final: the host tests set them
    static String dir = "/ramdisk/speed-probe";
    static long limit = 1000000L;          // the unit's RAM disk has only a few MB free
    static long period = 1000L;

    static final class Batch {
        int n;
        final long[] t = new long[ROWS];
        final long[] wall = new long[ROWS];
        final int[] num = new int[ROWS * 8];
        final float[] val = new float[ROWS * 6];
    }

    static Batch filling = new Batch();
    static Batch spare = new Batch();
    static volatile boolean stopped;
    static boolean started;
    static int seq;
    static int dropped;                    // buffer full, or lost in a failed write
    static int failures;                   // exceptions in update
    static int written;
    static int errors;                     // failed flushes in a row
    static String reason = "none";

    private SpeedProbe() {
    }

    /** The HMI's monotonic clock, -1 without it; wall_ms may jump when the unit sets its time. */
    static long now() {
        try {
            return ASLFrameworkFactory.getASLFrameworkAPI().getServices().getTimerManager().getSystemTimeMillis();
        } catch (Throwable t) {
            return -1L;
        }
    }

    public static void update(DynamicVehicleInfoHighFrequent p, int valid, int instance) {
        if (stopped) {
            return;
        }
        try {
            long t = now();
            long wall = System.currentTimeMillis();
            synchronized (LOCK) {
                int number = ++seq;
                if (!started) {
                    started = true;
                    Thread w = new Thread(new SpeedProbe(), "SPEED-PROBE");
                    w.setDaemon(true);
                    w.start();
                }
                Batch b = filling;
                if (b.n >= ROWS) {
                    dropped++;
                    return;
                }
                CarBCSpeed real = p == null ? null : p.realVehicleSpeed;
                CarBCSpeed disp = p == null ? null : p.vehicleSpeed;
                int i = b.n * 8;
                int f = b.n * 6;
                b.t[b.n] = t;
                b.wall[b.n] = wall;
                b.num[i] = number;
                b.num[i + 1] = valid;
                b.num[i + 2] = instance;
                b.num[i + 3] = (p == null ? 0 : 1) | (real == null ? 0 : 2) | (disp == null ? 0 : 4);
                if (real != null) {
                    b.num[i + 4] = real.speedValueState;
                    b.num[i + 5] = real.speedUnit;
                    b.val[f] = real.speedValue;
                }
                if (disp != null) {
                    b.num[i + 6] = disp.speedValueState;
                    b.num[i + 7] = disp.speedUnit;
                    b.val[f + 1] = disp.speedValue;
                }
                if (p != null) {
                    b.val[f + 2] = p.espWheelVelocityFrontLeft;
                    b.val[f + 3] = p.espWheelVelocityFrontRight;
                    b.val[f + 4] = p.espWheelVelocityRearLeft;
                    b.val[f + 5] = p.espWheelVelocityRearRight;
                }
                b.n++;
            }
        } catch (Throwable t) { // never disturb the factory dispatcher
            failures++;
        }
    }

    static void speed(StringBuffer s, boolean there, int state, float value, int unit) {
        if (there) {
            s.append(state).append(',').append(value).append(',').append(unit).append(',');
        } else {
            s.append(",,,");
        }
    }

    static String text(Batch b) {
        StringBuffer s = new StringBuffer(b.n * 80);
        for (int r = 0; r < b.n; r++) {
            int i = r * 8;
            int f = r * 6;
            int there = b.num[i + 3];
            s.append(b.num[i]).append(',').append(b.t[r]).append(',').append(b.wall[r]).append(',');
            s.append(b.num[i + 1]).append(',').append(b.num[i + 2]).append(',');
            speed(s, (there & 2) != 0, b.num[i + 4], b.val[f], b.num[i + 5]);
            speed(s, (there & 4) != 0, b.num[i + 6], b.val[f + 1], b.num[i + 7]);
            for (int w = 2; w < 6; w++) {
                if ((there & 1) != 0) {
                    s.append(b.val[f + w]);
                }
                s.append(w < 5 ? ',' : '\n');
            }
        }
        return s.toString();
    }

    static void write(String path, String text, boolean append) throws Exception {
        FileOutputStream out = new FileOutputStream(path, append);
        try {
            out.write(text.getBytes("ISO-8859-1"));
        } finally {
            out.close();
        }
    }

    /** Writer thread only. */
    static void flush() {
        Batch b = null;
        synchronized (LOCK) {
            if (filling.n > 0) {
                b = filling;
                filling = spare;
                spare = b;
            }
        }
        try {
            new File(dir).mkdirs();
            if (b != null) {
                String path = new StringBuffer(dir).append("/speed.csv").toString();
                long size = new File(path).length();
                String rows = text(b);
                if (size + HEAD.length() + rows.length() > limit) {
                    reason = "full";
                    stopped = true;
                    lose(b.n);
                } else {
                    // a head starts every run, so a second HMI start in the same uptime stays readable
                    write(path, written == 0 ? new StringBuffer(HEAD).append(rows).toString() : rows, true);
                    written += b.n;
                }
                b.n = 0;
            }
            status();
            errors = 0;
        } catch (Throwable t) {
            if (b != null) {
                lose(b.n);
                b.n = 0;
            }
            if (++errors >= GIVE_UP) {
                reason = "write-errors";
                stopped = true;
            }
        }
    }

    static void lose(int rows) {
        synchronized (LOCK) {
            dropped += rows;
        }
    }

    static void status() throws Exception {
        write(new StringBuffer(dir).append("/status.txt").toString(), new StringBuffer(200).append("v=1\nstate=")
                .append(stopped ? "stopped" : "logging").append("\nreason=").append(reason).append("\ncallbacks=").append(seq)
                .append("\nwritten=").append(written).append("\ndropped=").append(dropped).append("\nfailures=").append(failures)
                .append("\nerrors=").append(errors).append("\nt_ms=").append(now()).append("\n").toString(), false);
    }

    public void run() {
        while (!stopped) {
            try {
                Thread.sleep(period);
            } catch (InterruptedException e) {
                return;
            }
            flush();
        }
    }
}
