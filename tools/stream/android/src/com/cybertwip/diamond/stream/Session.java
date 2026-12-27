// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import android.os.Handler;
import android.os.Looper;
import java.io.EOFException;
import java.net.SocketTimeoutException;
import java.util.concurrent.locks.LockSupport;
import java.util.function.Consumer;

/** Pull and decode every delta. Never queue stale pictures behind a slow display. */
final class Session extends Thread {
    interface Connector {
        StreamLink open(Consumer<String> pairing) throws Exception;
    }

    interface Viewer {
        void controlsAvailable(boolean available);
        void audioAvailable(boolean available, boolean failed);
        void pairing(String fingerprint);
        void frame(int[] pixels);
        void fps(float fps);
        void ended(Session session, String error);
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Connector connector;
    private final Viewer viewer;
    private final Pad pad;
    private final AudioPlayer audio;
    private final int[] latest = new int[Frames.WIDTH * Frames.HEIGHT];
    private boolean pending;
    private volatile boolean stopped;
    private volatile int target;

    Session(Connector connector, Viewer viewer, int fps, Pad pad) {
        super("Diamond Stream");
        this.connector = connector;
        this.viewer = viewer;
        this.pad = pad;
        audio = new AudioPlayer(() -> main.post(() -> {
            if (!stopped) viewer.audioAvailable(false, true);
        }));
        setTarget(fps);
    }

    void mute(boolean mute) { audio.mute(mute); }

    void setTarget(int fps) {
        if (fps != 24 && fps != 30 && fps != 60) throw new IllegalArgumentException("Unknown FPS");
        target = fps;
    }

    void stopStreaming() {
        stopped = true;
        audio.shutdown();
        interrupt();
    }

    private void publish(int[] pixels) {
        synchronized (latest) {
            System.arraycopy(pixels, 0, latest, 0, pixels.length);
            if (pending) return;
            pending = true;
        }
        main.post(() -> {
            synchronized (latest) {
                pending = false;
                if (!stopped) viewer.frame(latest);
            }
        });
    }

    @Override public void run() {
        String error = null;
        try (StreamLink stream = connector.open(code -> main.post(() -> {
            if (!stopped) viewer.pairing(code);
        })); InputSender input = new InputSender(stream, pad)) {
            Frames decoder = new Frames();
            byte[] report = new byte[Pad.SIZE];
            boolean supported = stream.controls();
            boolean av = stream.audio();
            main.post(() -> {
                if (!stopped) {
                    viewer.controlsAvailable(supported);
                    viewer.audioAvailable(av, false);
                }
            });
            if (av) audio.start();
            long since = System.nanoTime(), deadline = since;
            int count = 0;
            boolean started = false;
            while (!stopped) {
                input.check();
                byte[] controls = supported && !stream.duplex() && pad.snapshot(report) ? report : null;
                boolean changed = decoder.decode(stream.pull(decoder.packet, controls), av);
                if (stream.duplex() && !started && !stopped) {
                    input.start();
                    started = true;
                }
                if (decoder.pcmBytes > 0) audio.offer(decoder);
                if (changed) {
                    publish(decoder.pixels);
                    count++;
                }
                long now = System.nanoTime();
                if (now - since >= 1000000000L) {
                    float measured = count * 1000000000f / (now - since);
                    main.post(() -> { if (!stopped) viewer.fps(measured); });
                    count = 0;
                    since = now;
                }
                // An absolute deadline avoids accumulating sleep rounding, especially at 60 Hz.
                deadline = Math.max(now, deadline + 1000000000L / target);
                while (!stopped && now < deadline) {
                    LockSupport.parkNanos(deadline - now);
                    now = System.nanoTime();
                }
            }
        } catch (SocketTimeoutException e) {
            error = "Wi-Fi timed out. Check the J36 and local network.";
        } catch (EOFException e) {
            error = "The handheld closed the video connection.";
        } catch (Exception e) {
            error = e.getMessage() == null ? "Could not start the stream." : e.getMessage();
        } finally {
            audio.shutdown();
            while (audio.isAlive()) {
                try {
                    audio.join();
                } catch (InterruptedException ignored) {
                    // stopStreaming also interrupts a blocked network worker.
                }
            }
        }
        String result = error;
        main.post(() -> viewer.ended(this, stopped ? null : result));
    }
}
