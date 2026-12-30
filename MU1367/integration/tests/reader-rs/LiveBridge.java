/* SPDX-License-Identifier: GPL-3.0-or-later. Host test stand-in, never installed.
 * The real LiveBridge needs the OEM stock JAR; the mailbox code uses only these two. */
package com.cpmap.rgi;
final class LiveBridge {
    static long holdFor(String directory) { return LiveModel.HOLD_MS; }
    static long hold() { return LiveModel.HOLD_MS; }
}
