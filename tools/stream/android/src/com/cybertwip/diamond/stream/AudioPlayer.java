// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioTrack;
import android.os.Process;
import java.nio.ByteBuffer;
import java.util.concurrent.locks.LockSupport;

/** One output worker per AV session. The network thread never waits for audio hardware. */
final class AudioPlayer extends Thread {
    private final Runnable failure;
    private final byte[] queue = new byte[Frames.MAX_PCM];
    private int queued, rate;
    private boolean muted, closed;
    private volatile int generation;

    AudioPlayer(Runnable failure) {
        super("Diamond audio");
        this.failure = failure;
    }

    synchronized void mute(boolean value) {
        muted = value;
        if (muted) {
            queued = 0;
            generation++;
            notifyAll();
        }
    }

    synchronized void shutdown() {
        closed = true;
        mute(true);
    }

    synchronized void offer(Frames frame) {
        if (muted || closed || frame.pcmBytes == 0) return;
        if (rate != frame.rate) {
            rate = frame.rate;
            queued = 0;
            generation++;
        }
        // Discard the oldest complete stereo frames when a slow route falls behind.
        int capacity = (rate / 10) * 4; // 100 ms at most
        int bytes = Math.min(capacity, frame.pcmBytes);
        int keep = Math.min(queued, capacity - bytes);
        if (keep < queued) System.arraycopy(queue, queued - keep, queue, 0, keep);
        System.arraycopy(frame.packet, frame.pcmOffset + frame.pcmBytes - bytes, queue, keep, bytes);
        queued = keep + bytes;
        notifyAll();
    }

    private static AudioTrack open(int rate) {
        int minimum = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_STEREO,
                AudioFormat.ENCODING_PCM_16BIT);
        if (minimum <= 0) throw new IllegalStateException("Unsupported output rate");
        AudioTrack track = new AudioTrack.Builder()
                .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build())
                .setAudioFormat(new AudioFormat.Builder().setSampleRate(rate)
                        .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                .setBufferSizeInBytes(Math.max(minimum, (rate / 20) * 4))
                .setTransferMode(AudioTrack.MODE_STREAM)
                .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
                .build();
        try {
            track.setStartThresholdInFrames(Math.min(track.getBufferSizeInFrames(), rate / 50));
            track.play();
            return track;
        } catch (RuntimeException e) {
            track.release();
            throw e;
        }
    }

    private static void release(AudioTrack track) {
        if (track == null) return;
        try {
            track.pause();
            track.flush();
        } catch (IllegalStateException ignored) {
            // A disconnected audio device can invalidate a playing track.
        } finally {
            track.release();
        }
    }

    @Override public void run() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO);
        ByteBuffer chunk = ByteBuffer.allocate(480 * 4);
        AudioTrack track = null;
        int revision = 0;
        try {
            while (true) {
                int hz;
                boolean changed;
                synchronized (this) {
                    while (!closed && queued == 0 && revision == generation) wait();
                    if (closed) return;
                    changed = revision != generation;
                    revision = generation;
                    hz = rate;
                    int bytes = Math.min(queued, (hz / 100) * 4);
                    chunk.clear();
                    chunk.put(queue, 0, bytes);
                    chunk.flip();
                    queued -= bytes;
                    System.arraycopy(queue, bytes, queue, 0, queued);
                }
                if (changed) {
                    release(track);
                    track = null;
                }
                if (!chunk.hasRemaining()) continue;
                if (track == null) track = open(hz);
                while (revision == generation && chunk.hasRemaining()) {
                    int n = track.write(chunk, chunk.remaining(), AudioTrack.WRITE_NON_BLOCKING);
                    if (n < 0) throw new IllegalStateException("Audio output stopped");
                    if (n == 0) LockSupport.parkNanos(2000000);
                }
            }
        } catch (InterruptedException ignored) {
            interrupt();
        } catch (RuntimeException e) {
            // Keep displaying video even when the audio device cannot be opened.
            shutdown();
            failure.run();
        } finally {
            release(track);
        }
    }
}
