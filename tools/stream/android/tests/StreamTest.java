// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.MessageDigest;
import java.security.Signature;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.zip.Adler32;
import static android.view.KeyEvent.*;

public final class StreamTest {
    private static final int LAST = Frames.WIDTH * Frames.HEIGHT - 1;
    private static final byte[] EMPTY = new byte[0];

    private static byte[] encode(int sequence, int tiles, byte[] data) {
        ByteBuffer b = ByteBuffer.allocate(data.length + 16).order(ByteOrder.LITTLE_ENDIAN);
        b.putInt(0x31465644).putShort((short) sequence).putShort((short) tiles)
                .putInt(data.length).putInt(0).put(data);
        Adler32 sum = new Adler32();
        sum.update(b.array(), 0, 12);
        sum.update(data);
        b.putInt(12, (int) sum.getValue());
        return b.array();
    }

    private static byte[] keyframe() {
        ByteBuffer key = ByteBuffer.allocate(600 * 8).order(ByteOrder.LITTLE_ENDIAN);
        for (short i = 0; i < 600; i++) key.putShort(i).putShort((short) 1)
                .putShort((short) 512).putShort((short) 0xf800);
        return encode(65535, 600, key.array());
    }

    private static byte[] delta() {
        ByteBuffer raw = ByteBuffer.allocate(1028).order(ByteOrder.LITTLE_ENDIAN);
        raw.putShort((short) 599).putShort((short) 0);
        while (raw.hasRemaining()) raw.putShort((short) 0xffff);
        return encode(0, 1, raw.array());
    }

    private static boolean decode(Frames f, byte[] data) throws IOException {
        System.arraycopy(data, 0, f.packet, 0, data.length);
        return f.decode(data.length);
    }

    private static void rejected(Frames frames, byte[] packet) {
        try { decode(frames, packet); }
        catch (IOException expected) { return; }
        throw new AssertionError("Accepted invalid frame");
    }

    private static void frames() throws Exception {
        Frames f = new Frames();
        rejected(f, EMPTY);
        rejected(f, delta());
        assert decode(f, keyframe()) && f.pixels[LAST] == 0xffff0000;
        assert !decode(f, EMPTY);
        assert decode(f, delta()) && f.pixels[LAST] == 0xffffffff;
        assert f.pixels[LAST - 32] == 0xffff0000;
        rejected(f, delta());
        for (byte[] data : new byte[][] {EMPTY, {0,0,0,0}, {0,0,1,0,0,0,0,0},
                {0,0,1,0,1,2,0,0}, {0,0,1,0,0,2,0,0,0}}) {
            assert decode(f, keyframe());
            rejected(f, encode(0, 1, data));
            rejected(f, delta());
        }
        byte[] corrupt = keyframe();
        corrupt[22] ^= 1;
        rejected(f, corrupt);
        for (int n = 0; n < 16; n++) rejected(f, Arrays.copyOf(corrupt, n));
    }

    private static void reply(ByteArrayOutputStream buf, int v, byte[] value) throws IOException {
        buf.write(("MIXDBG/" + v + " OK " + value.length + "\n").getBytes(StandardCharsets.US_ASCII));
        buf.write(value);
    }

    private static void usb(byte[] key, byte[] change, boolean encoder, boolean padSupport) throws Exception {
        KeyPair pair = KeyPairGenerator.getInstance("Ed25519").generateKeyPair();
        Identity host = new Identity(pair);
        ByteArrayOutputStream script = new ByteArrayOutputStream(), sent = new ByteArrayOutputStream();
        for (String line : new String[]{"Diamond J36 debug 1\n", "pair-v1 video-dvf1" + (padSupport ? " video-pad1" : "") + "\n", "ab".repeat(32),
                "unpaired", "pending", "paired for this boot"}) reply(script, 1, line.getBytes(StandardCharsets.US_ASCII));
        reply(script, 2, key);
        reply(script, 2, EMPTY);
        reply(script, 2, change);
        List<String> prompts = new ArrayList<>();
        try (MixDebug link = new MixDebug(new ByteArrayInputStream(script.toByteArray()), sent)) {
            link.pair(host, prompts::add);
            Frames f = new Frames();
            assert link.controls() == padSupport;
            byte[] pad = {16, 0, 1, 0, 127, -127, 0, 0};
            assert f.decode(link.pull(f.packet, pad)) && f.pixels[0] == 0xffff0000;
            assert !f.decode(link.pull(f.packet, pad));
            assert f.decode(link.pull(f.packet, null)) && f.pixels[LAST] == 0xffffffff;
            if (encoder) assert f.pixels[33 + 17 * 640] == 0xff00ffff;
        }
        assert prompts.equals(Arrays.asList(host.fingerprint(), null));
        String commands = sent.toString(StandardCharsets.US_ASCII);
        assert commands.endsWith("MIXDBG/1 pair Diamond Stream\nMIXDBG/1 pair-result\n"
                + "MIXDBG/2 VIDEO\nMIXDBG/2 VIDEO-NEXT" + (padSupport ? " 100001007f810000" : "")
                + "\nMIXDBG/2 VIDEO-NEXT\n");
        byte[] nonce = new byte[32];
        Arrays.fill(nonce, (byte) 0xab);
        byte[] proof = host.proof(true, nonce);
        assert commands.contains("MIXDBG/1 prove " + Identity.hex(host.publicKey) + " " + Identity.hex(proof));
        assert !Arrays.equals(proof, host.proof(false, nonce));
        Signature verifier = Signature.getInstance("Ed25519");
        verifier.initVerify(pair.getPublic());
        verifier.update("SSHSIG\0\0\0\013diamond-usb\0\0\0\0\0\0\0\006sha512\0\0\0\100"
                .getBytes(StandardCharsets.US_ASCII));
        verifier.update(MessageDigest.getInstance("SHA-512").digest(nonce));
        assert verifier.verify(proof);
    }

    private static void invalidReply() throws Exception {
        for (String line : new String[]{"MIXDBG/1 OK 0", "MIXDBG/2 OK 999999", "MIXDBG/2 OK -1",
                "MIXDBG/2 ERR 9999", "MIXDBG/2 OK 0 trailing", "MIXDBG/2 OK 1"}) {
            try (MixDebug broken = new MixDebug(new ByteArrayInputStream((line + "\n")
                    .getBytes(StandardCharsets.US_ASCII)), new ByteArrayOutputStream())) {
                broken.pull(new byte[Frames.LIMIT], null);
                throw new AssertionError("Invalid response accepted");
            } catch (IOException expected) {}
        }
    }

    private static void controls() {
        int[] buttons = {KEYCODE_DPAD_UP, KEYCODE_DPAD_DOWN, KEYCODE_DPAD_LEFT, KEYCODE_DPAD_RIGHT,
                KEYCODE_BUTTON_A, KEYCODE_BUTTON_B, KEYCODE_BUTTON_X, KEYCODE_BUTTON_Y, KEYCODE_BUTTON_L1,
                KEYCODE_BUTTON_R1, KEYCODE_BUTTON_L2, KEYCODE_BUTTON_R2, KEYCODE_BUTTON_SELECT,
                KEYCODE_BUTTON_START, KEYCODE_BUTTON_MODE, KEYCODE_BUTTON_THUMBL, KEYCODE_BUTTON_THUMBR};
        int[] keys = {KEYCODE_W, KEYCODE_S, KEYCODE_A, KEYCODE_D, KEYCODE_J, KEYCODE_K, KEYCODE_U,
                KEYCODE_I, KEYCODE_Q, KEYCODE_E, KEYCODE_1, KEYCODE_3, KEYCODE_DEL, KEYCODE_ENTER, KEYCODE_TAB};
        for (int i = 0; i < buttons.length; ++i) assert AndroidInput.controller(buttons[i]) == 1 << i;
        for (int i = 0; i < keys.length; ++i) assert AndroidInput.keyboard(keys[i]) == 1 << i;
        assert AndroidInput.keyboard(KEYCODE_ESCAPE) == 0;
        assert AndroidInput.controller(KEYCODE_VOLUME_UP) == 0;
        assert Pad.axis(.05f, .02f) == 0;
        assert Pad.axis(-.15f, .2f) == 0;
        assert Pad.axis(-2f, .2f) == -127;
        Pad pad = new Pad();
        byte[] report = new byte[8];
        assert !pad.button(0, Pad.A, true) && !pad.snapshot(report);
        pad.enable(true);
        assert pad.snapshot(report) && Arrays.equals(report, new byte[8]);
        assert pad.button(1, Pad.A, true);
        assert pad.button(1, Pad.A, false);
        assert pad.button(2, Pad.R3, true);
        assert pad.motion(2, Pad.LEFT | Pad.L2, (byte) -64, (byte) 20, (byte) 99, (byte) -127);
        assert pad.button(1, AndroidInput.keyboard(KEYCODE_DPAD_RIGHT), true);
        assert pad.snapshot(report) && Identity.hex(report).equals("140401007f146381");
        assert pad.snapshot(report) && Identity.hex(report).equals("040401007f146381");
        pad.remove(1);
        assert pad.snapshot(report) && Identity.hex(report).equals("04040100c0146381");
        pad.enable(false);
        assert !pad.snapshot(report);
        pad.enable(true);
        assert pad.snapshot(report) && Arrays.equals(report, new byte[8]);
    }

    public static void main(String[] args) throws Exception {
        for (String s : new String[]{"127.0.0.1", "8.8.8.8", "localhost", "10.2", "192.168.0.300", "10.1.0.02"})
            assert Discovery.address(s) == null;
        assert Discovery.address("192.168.0.22").getHostAddress().equals("192.168.0.22");
        frames();
        invalidReply();
        controls();
        usb(keyframe(), delta(), false, false);
        usb(keyframe(), delta(), false, true);
        if (args.length > 0) {
            byte[] data = Files.readAllBytes(Path.of(args[0]));
            int cut = 16 + ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN).getInt(8);
            usb(Arrays.copyOf(data, cut), Arrays.copyOfRange(data, cut, data.length), true, true);
        }
        System.out.println("Android Stream host tests passed");
    }
}
