// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;

/** Xbox One / Series wired gamepad protocol used by PowerEngine's GipUSB and GipGamepad. */
final class Gip {
    static final int PDP = 0x0e6f;
    private static final String VIRTUA = "Virtua J36 GIP Gamepad";

    static String name(int vendor, int product, String label) {
        switch (vendor) {
            case 0x1209: return product == 1 && VIRTUA.equals(label) ? VIRTUA : null;
            case PDP: return "PDP Xbox GIP Controller";
            case 0x045e:
                switch (product) {
                    case 0x02d1: case 0x02dd: case 0x02e3: case 0x02ea:
                    case 0x0b00: case 0x0b12: case 0x0b13: return "Microsoft Xbox GIP Controller";
                    default: return null;
                }
            case 0x24c6: return product == 0x541a || product == 0x542a ? "PowerA Xbox GIP Controller" : null;
            default: return null;
        }
    }

    static boolean matches(int vendor, int id, int type, int subclass, int protocol) {
        // PDP makes non-GIP controllers too. Virtua uses a shared development VID/PID.
        return id == 0 && type == 0xff && ((vendor != PDP && vendor != 0x1209)
                || (subclass == 0x47 && protocol == 0xd0));
    }

    interface Link {
        ByteBuffer read(int timeoutMs) throws IOException, InterruptedException;
        void write(byte[] data) throws IOException, InterruptedException;
    }

    static final int TIMEOUT = -1, OTHER = 0, ANNOUNCE = 2, GUIDE = 7, INPUT = 0x20;
    private final Link link;
    private int sequence, buttons, guide;
    private byte lx, ly, rx, ry;

    Gip(Link link) { this.link = link; }

    int receive(int timeoutMs) throws IOException, InterruptedException {
        ByteBuffer packet = link.read(timeoutMs);
        if (packet == null) return TIMEOUT;
        if (packet.limit() < 4) return OTHER;
        int command = packet.get(0) & 255;
        int options = packet.get(1) & 255;
        int length = packet.get(3) & 255;
        if ((options & 0x10) != 0) {
            link.write(new byte[]{1, 0x20, (byte) ++sequence, 9, 0,
                    packet.get(0), packet.get(1), packet.get(2), packet.get(3), 0, 0, 0, 0});
        }
        // Ignore incomplete or chunked reports and input from secondary clients.
        if (length + 4 > packet.limit() || (options & 0xcf) != 0) return OTHER;
        if (command == ANNOUNCE) return ANNOUNCE;
        if (command == GUIDE && length >= 1) {
            guide = (packet.get(4) & 1) != 0 ? Pad.MENU : 0;
            return GUIDE;
        }
        if (command != INPUT || length < 14) return OTHER;
        packet.order(ByteOrder.LITTLE_ENDIAN);
        int keys = packet.getShort(4) & 0xffff;
        // ABXY, D-pad, shoulders and stick clicks in diamond-pad/1 order.
        buttons = (keys & 0xf0) | ((keys & 0x0f00) >> 8) | ((keys & 0x3000) >> 4) | ((keys & 0xc000) << 1);
        if ((keys & 4) != 0) buttons |= Pad.START;
        if ((keys & 8) != 0) buttons |= Pad.SELECT;
        if ((packet.getShort(6) & 0xffff) >= 256) buttons |= Pad.L2;
        if ((packet.getShort(8) & 0xffff) >= 256) buttons |= Pad.R2;
        lx = stick(packet.getShort(10));
        ly = stick(-packet.getShort(12));
        rx = stick(packet.getShort(14));
        ry = stick(-packet.getShort(16));
        return INPUT;
    }

    private static byte stick(int value) {
        // Keep the desktop viewer's 15% dead zone and symmetric rounding.
        if (Math.abs(value) < 4915) return 0;
        return (byte) ((value * 127 + Integer.signum(value) * 16384) / 32768);
    }

    void publish(Pad pad, int id) {
        pad.motion(id, buttons | guide, lx, ly, rx, ry);
    }

    private void drain(int timeoutMs) throws IOException, InterruptedException {
        for (int i = 0; i < 30; i++) if (receive(timeoutMs) == TIMEOUT) break;
    }

    void initialize(int vendor) throws IOException, InterruptedException {
        long deadline = System.nanoTime() + 5_000_000_000L;
        while (System.nanoTime() < deadline) {
            int command = receive(100);
            if (command == ANNOUNCE || command == INPUT) break;
        }
        Thread.sleep(20);
        link.write(new byte[]{5, 0x20, 0, 1, 0});
        Thread.sleep(50);
        drain(80);
        // Preserve the short extended-power write even though its header says 15.
        link.write(new byte[]{5, 0x20, 0, 15, 6, 0, 0, 0, 0, 0, 0, 0x55, 0x53});
        Thread.sleep(50);
        drain(80);
        if (vendor == PDP) {
            link.write(new byte[]{10, 0x20, 0, 3, 0, 1, 0x14});
            Thread.sleep(30);
            link.write(new byte[]{6, 0x20, 0, 2, 1, 0});
            Thread.sleep(30);
            link.write(new byte[]{6, 0x20, 0, 2, 2, 0});
            Thread.sleep(30);
        }
        drain(50);
    }
}
