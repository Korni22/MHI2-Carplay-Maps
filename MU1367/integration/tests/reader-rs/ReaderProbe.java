/* SPDX-License-Identifier: GPL-3.0-or-later. Host harness, never installed.
 * The unmodified FeedRecovery/MailboxReader/LiveModel, polled once per input line. */
package com.cpmap.rgi;
import java.io.*;
public final class ReaderProbe {
    public static void main(String[] args) throws Exception {
        FeedRecovery feed=new FeedRecovery(args[0]);
        BufferedReader in=new BufferedReader(new InputStreamReader(System.in));
        String line;
        while((line=in.readLine())!=null) {
            feed.poll(Long.parseLong(line));
            System.out.println((feed.live?1:0)+","+feed.errors+","+feed.reader.instance+","+feed.reader.serial);
            System.out.flush();
        }
    }
}
