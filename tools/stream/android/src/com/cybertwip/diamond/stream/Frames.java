// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.io.IOException;
import java.util.Arrays;
import java.util.zip.Adler32;

/** DVF1 from device/common/usb-video/stream.h. The worker owns one delta base. */
final class Frames {
    static final int WIDTH = 640, HEIGHT = 480;
    private static final int TW = 32, TH = 16, TILE = TW * TH, COUNT = WIDTH * HEIGHT / TILE;
    static final int LIMIT = 16 + COUNT * (4 + TILE * 2);
    static final int MAX_PCM = 32768, AV_HEADER = 8;
    final byte[] packet = new byte[LIMIT + AV_HEADER + MAX_PCM];
    int rate, pcmOffset, pcmBytes;
    final int[] pixels = new int[WIDTH * HEIGHT];
    private final int[] tile = new int[TILE];
    private final Adler32 checksum = new Adler32();
    private int sequence = -1;

    private int word(int pos) {
        return (packet[pos] & 255) | (packet[pos + 1] & 255) << 8;
    }

    private int integer(int pos) {
        return word(pos) | word(pos + 2) << 16;
    }

    private static int rgb565(int value) {
        int r = value >> 11, g = (value >> 5) & 63, b = value & 31;
        return 0xff000000 | ((r << 3 | r >> 2) << 16) | ((g << 2 | g >> 4) << 8) | (b << 3 | b >> 2);
    }

    private static void require(boolean condition) throws IOException {
        if (!condition) throw new IOException("Invalid video frame. Restart the stream.");
    }

    boolean decode(int size, boolean audio) throws IOException {
        rate = pcmOffset = pcmBytes = 0;
        int base = 0;
        if (audio) {
            // AV replies carry independently sized DVF1 and interleaved stereo S16LE.
            require(size >= AV_HEADER && size <= packet.length);
            int video = integer(0);
            rate = integer(4);
            require(video >= 0 && video <= LIMIT && video <= size - AV_HEADER);
            pcmOffset = AV_HEADER + video;
            pcmBytes = size - pcmOffset;
            require(pcmBytes <= MAX_PCM && pcmBytes % 4 == 0);
            require(pcmBytes == 0 ? rate == 0 : rate >= 8000 && rate <= 48000);
            if (video == 0) return false;
            base = AV_HEADER;
            size = pcmOffset;
        }
        if (size == 0 && sequence >= 0) return false;
        int previous = sequence;
        sequence = -1; // Never use a partial frame as a base, even after an exception.
        require(size - base >= 16 && size - base <= LIMIT && integer(base) == 0x31465644
                && integer(base + 8) == size - base - 16);
        int seq = word(base + 4), count = word(base + 6);
        require(count > 0 && count <= COUNT && (count == COUNT || previous == ((seq - 1) & 65535)));
        checksum.reset();
        checksum.update(packet, base, 12);
        checksum.update(packet, base + 16, size - base - 16);
        require((int) checksum.getValue() == integer(base + 12));
        int at = base + 16, next = 0;
        for (int i = 0; i < count; ++i) {
            require(at + 4 <= size);
            int index = word(at), runs = word(at + 2);
            at += 4;
            require(index >= next && index < COUNT && runs < TILE / 2);
            next = index + 1;
            if (runs == 0) {
                require(at + 2 * TILE <= size);
                for (int j = 0; j < TILE; ++j, at += 2) tile[j] = rgb565(word(at));
            } else {
                require(at + runs * 4 <= size);
                int pos = 0;
                for (int j = 0; j < runs; ++j, at += 4) {
                    int n = word(at);
                    require(n != 0 && pos + n <= TILE);
                    Arrays.fill(tile, pos, pos + n, rgb565(word(at + 2)));
                    pos += n;
                }
                require(pos == TILE);
            }
            int start = index / (WIDTH / TW) * TH * WIDTH + index % (WIDTH / TW) * TW;
            for (int row = 0; row < TH; ++row)
                System.arraycopy(tile, TW * row, pixels, start + WIDTH * row, TW);
        }
        require(at == size);
        sequence = seq;
        return true;
    }
}
