// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;

/** Host-side controller fixture. No Android runtime or USB access needed. */
final class GipTest implements Gip.Link {
    private final ArrayDeque<ByteBuffer> packets = new ArrayDeque<>();
    private final List<String> writes = new ArrayList<>();
    private final Gip gip = new Gip(this);

    private void queue(String data) {
        packets.add(ByteBuffer.wrap(HexFormat.of().parseHex(data)));
    }

    @Override public ByteBuffer read(int timeoutMs) { return packets.poll(); }
    @Override public void write(byte[] data) { writes.add(Identity.hex(data)); }

    private static void discovery() {
        for (int id : new int[]{0x02d1, 0x02dd, 0x02e3, 0x02ea, 0x0b00, 0x0b12, 0x0b13})
            assert Gip.name(0x045e, id, null) != null;
        assert Gip.name(0x045e, 0x028e, null) == null;
        assert Gip.name(Gip.PDP, 0x02f1, null) != null;
        assert Gip.name(0x24c6, 0x541a, null) != null;
        assert Gip.name(0x24c6, 0x542a, null) != null;
        assert Gip.name(0x24c6, 0x542b, null) == null;
        assert Gip.name(0x1209, 1, "Virtua J36 GIP Gamepad") != null;
        assert Gip.name(0x1209, 1, "Other device") == null;
        assert Gip.name(0x1d6b, 0x0106, "Diamond-Debug") == null;
        assert Gip.matches(Gip.PDP, 0, 0xff, 0x47, 0xd0);
        assert !Gip.matches(Gip.PDP, 1, 0xff, 0x47, 0xd0);
        assert !Gip.matches(Gip.PDP, 0, 0xff, 0x5d, 1);
        assert !Gip.matches(0x1209, 0, 0xff, 0, 0);
        assert !Gip.matches(0x045e, 0, 3, 0x47, 0xd0);
    }

    private void startup(int vendor) throws Exception {
        queue("02301a00");
        queue("0730020101"); // Guide requiring an ACK during power-up.
        gip.initialize(vendor);
        List<String> expected = new ArrayList<>(List.of(
                "012001090002301a0000000000", "0520000100",
                "01200209000730020100000000", "0520000f060000000000005553"));
        if (vendor == Gip.PDP) expected.addAll(List.of("0a200003000114", "062000020100", "062000020200"));
        assert writes.equals(expected) : writes;
    }

    private void input() throws Exception {
        Pad pad = new Pad();
        byte[] report = new byte[Pad.SIZE];
        pad.enable(true);
        queue("2000030efcffff0000010080ff7f00400080");
        assert gip.receive(8) == Gip.INPUT;
        gip.publish(pad, -2);
        // Guide from setup survives input. Left trigger 255 is below threshold, right 256 is pressed.
        assert pad.snapshot(report) && Identity.hex(report).equals("fffb01008181407f") : Identity.hex(report);
        for (String bad : List.of("", "200001", "2000010e00", "2000010100", "20c0010e" + "00".repeat(14),
                "2001010e" + "00".repeat(14), "07000100")) {
            queue(bad);
            assert gip.receive(8) == Gip.OTHER;
        }
        gip.publish(pad, -2);
        assert pad.snapshot(report) && Identity.hex(report).equals("fffb01008181407f");
        queue("0730040100");
        assert gip.receive(8) == Gip.GUIDE;
        assert writes.get(writes.size() - 1).equals("01200309000730040100000000");
        gip.publish(pad, -2);
        assert pad.snapshot(report) && Identity.hex(report).equals("ffbb01008181407f");
        int[] raw = {0x100, 0x200, 0x400, 0x800, 16, 32, 64, 128, 0x1000, 0x2000,
                0, 0, 8, 4, 0, 0x4000, 0x8000};
        for (int bit = 0; bit < raw.length; bit++) {
            if (bit == 14) continue; // Guide has its own packet.
            ByteBuffer state = ByteBuffer.allocate(18).order(ByteOrder.LITTLE_ENDIAN);
            state.put(0, (byte) 32).put(3, (byte) 14).putShort(4, (short) raw[bit]);
            if (bit == 10 || bit == 11) state.putShort(bit == 10 ? 6 : 8, (short) 1023);
            packets.add(state);
            assert gip.receive(8) == Gip.INPUT;
            gip.publish(pad, -2);
            assert pad.snapshot(report) && ByteBuffer.wrap(report).order(ByteOrder.LITTLE_ENDIAN).getLong() == 1L << bit;
        }
        pad.button(42, Pad.B, true);
        pad.remove(-2);
        assert pad.snapshot(report) && Identity.hex(report).equals("2000000000000000");
        pad.enable(false);
        gip.publish(pad, -2);
        assert !pad.snapshot(report);
        pad.enable(true);
        assert pad.snapshot(report) && Identity.hex(report).equals("0000000000000000");
        queue("02202300");
        assert gip.receive(8) == Gip.ANNOUNCE;
        assert gip.receive(8) == Gip.TIMEOUT;
    }

    static void run() throws Exception {
        discovery();
        GipTest pdp = new GipTest();
        pdp.startup(Gip.PDP);
        pdp.input();
        new GipTest().startup(0x045e);
        new GipTest().startup(0x24c6);
    }
}
