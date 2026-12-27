// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.io.IOException;
import java.util.Arrays;

/** One outstanding picture, independent controller changes at up to 250 Hz. */
final class InputSender extends Thread implements AutoCloseable {
    private final StreamLink stream;
    private final Pad pad;
    private volatile boolean stopping;
    private volatile IOException failure;

    InputSender(StreamLink stream, Pad pad) {
        super("Diamond input");
        this.stream = stream;
        this.pad = pad;
    }

    void check() throws IOException {
        if (failure != null) throw failure;
    }

    @Override public void run() {
        byte[] report = new byte[Pad.SIZE], last = new byte[Pad.SIZE];
        boolean sent = false;
        try {
            while (!stopping) {
                boolean active;
                synchronized (pad) {
                    active = pad.snapshot(report);
                    // The first snapshot may contain a latched tap on a
                    // button already down. Consume the release before idle.
                    if (active && sent && Arrays.equals(report, last)) pad.snapshot(report);
                    if (active == sent && (!active || Arrays.equals(report, last))) {
                        if (!stopping) pad.wait();
                        continue;
                    }
                }
                stream.sendInput(active ? report : null);
                if (active) System.arraycopy(report, 0, last, 0, Pad.SIZE);
                sent = active;
                Thread.sleep(4);
            }
        } catch (InterruptedException stopped) {
            // close() wakes both the idle wait and the motion rate limit.
        } catch (IOException error) {
            failure = error;
        } finally {
            if (sent && failure == null) {
                try { stream.sendInput(null); } catch (IOException ignored) {}
            }
        }
    }

    @Override public void close() {
        stopping = true;
        interrupt();
        while (isAlive()) {
            try { join(); } catch (InterruptedException ignored) {}
        }
    }
}
