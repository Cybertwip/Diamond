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
import java.util.Set;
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
        return f.decode(data.length, false);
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

    private static byte[] av(byte[] video, int rate, byte[] pcm) {
        return ByteBuffer.allocate(8 + video.length + pcm.length).order(ByteOrder.LITTLE_ENDIAN)
                .putInt(video.length).putInt(rate).put(video).put(pcm).array();
    }

    private static void audio() throws Exception {
        Frames f = new Frames();
        for (byte[] data : new byte[][]{EMPTY, new byte[7], av(new byte[1], 0, EMPTY),
                av(EMPTY, 0, new byte[4]), av(EMPTY, 48000, EMPTY), av(EMPTY, 48000, new byte[3]),
                av(EMPTY, 7999, new byte[4]), av(EMPTY, 48001, new byte[4]),
                av(EMPTY, 8000, new byte[Frames.MAX_PCM + 4]),
                {(byte) 0xff, (byte) 0xff, (byte) 0xff, (byte) 0xff, 0, 0, 0, 0}}) {
            System.arraycopy(data, 0, f.packet, 0, data.length);
            try {
                f.decode(data.length, true);
                throw new AssertionError("Invalid AV reply accepted");
            } catch (IOException expected) {}
        }
        for (int rate : new int[]{8000, 44100, 48000}) {
            byte[] packet = av(EMPTY, rate, new byte[Frames.MAX_PCM]);
            System.arraycopy(packet, 0, f.packet, 0, packet.length);
            assert !f.decode(packet.length, true) && f.rate == rate && f.pcmBytes == Frames.MAX_PCM;
        }
    }

    private static void usb(byte[] key, byte[] change, boolean encoder, boolean padSupport, boolean audio) throws Exception {
        KeyPair pair = KeyPairGenerator.getInstance("Ed25519").generateKeyPair();
        Identity host = new Identity(pair);
        ByteArrayOutputStream script = new ByteArrayOutputStream(), sent = new ByteArrayOutputStream();
        String caps = "pair-v1 video-dvf1" + (padSupport ? " video-pad1" : "") + (audio ? " video-av1" : "");
        for (String line : new String[]{"Diamond J36 debug 1\n", caps + "\n", "ab".repeat(32),
                "unpaired", "pending", "paired for this boot"}) reply(script, 1, line.getBytes(StandardCharsets.US_ASCII));
        byte[] samples = {12, 0, -5, -1};
        reply(script, 2, audio ? av(key, 48000, samples) : key);
        reply(script, 2, audio ? av(EMPTY, 44100, samples) : EMPTY);
        reply(script, 2, audio ? av(change, 0, EMPTY) : change);
        List<String> prompts = new ArrayList<>();
        try (MixDebug link = new MixDebug(new ByteArrayInputStream(script.toByteArray()), sent)) {
            link.pair(host, prompts::add);
            Frames f = new Frames();
            assert link.controls() == padSupport;
            assert link.audio() == audio;
            byte[] pad = {16, 0, 1, 0, 127, -127, 0, 0};
            assert f.decode(link.pull(f.packet, pad), audio) && f.pixels[0] == 0xffff0000;
            if (audio) {
                assert f.rate == 48000 && f.pcmOffset == 8 + key.length && f.pcmBytes == 4;
                assert Arrays.equals(samples, Arrays.copyOfRange(f.packet, f.pcmOffset, f.pcmOffset + f.pcmBytes));
            }
            assert !f.decode(link.pull(f.packet, pad), audio);
            if (audio) assert f.rate == 44100 && f.pcmBytes == 4 && f.pcmOffset == 8;
            assert f.decode(link.pull(f.packet, null), audio) && f.pixels[LAST] == 0xffffffff;
            assert f.rate == 0 && f.pcmBytes == 0;
            if (encoder) assert f.pixels[33 + 17 * 640] == 0xff00ffff;
        }
        assert prompts.equals(Arrays.asList(host.fingerprint(), null));
        String commands = sent.toString(StandardCharsets.US_ASCII);
        String video = audio ? "MIXDBG/2 VIDEO-AV" : "MIXDBG/2 VIDEO";
        assert commands.endsWith("MIXDBG/1 pair Diamond Stream\nMIXDBG/1 pair-result\n" + video
                + "\n" + video + "-NEXT" + (padSupport ? " 100001007f810000" : "") + "\n" + video + "-NEXT\n");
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

    private static void awaitCommand(ByteArrayOutputStream sent, String command) throws Exception {
        long deadline = System.nanoTime() + 1000000000L;
        while (!sent.toString(StandardCharsets.US_ASCII).contains(command)) {
            if (System.nanoTime() >= deadline) throw new AssertionError("Missing " + command);
            Thread.sleep(1);
        }
    }

    private static void separateInput() throws Exception {
        Identity host = new Identity(KeyPairGenerator.getInstance("Ed25519").generateKeyPair());
        ByteArrayOutputStream script = new ByteArrayOutputStream(), sent = new ByteArrayOutputStream();
        for (String line : new String[]{"Diamond J36 debug 1\n", "pair-v1 video-dvf1 video-pad1 video-av1 video-pad2\n",
                "ab".repeat(32), "trusted"}) reply(script, 1, line.getBytes(StandardCharsets.US_ASCII));
        reply(script, 2, av(keyframe(), 0, EMPTY));
        reply(script, 2, av(delta(), 0, EMPTY));
        Pad pad = new Pad();
        try (MixDebug link = new MixDebug(new ByteArrayInputStream(script.toByteArray()), sent);
                InputSender input = new InputSender(link, pad)) {
            link.pair(host, ignored -> {});
            assert link.duplex();
            Frames decoder = new Frames();
            assert decoder.decode(link.pull(decoder.packet, null), true);
            pad.enable(true);
            pad.button(1, Pad.A, true);
            pad.button(1, Pad.A, false);
            input.start();
            // No second frame is requested until a press, release and focus
            // loss have all reached the wire.
            awaitCommand(sent, "VIDEO-INPUT 1000000000000000\nMIXDBG/2 VIDEO-INPUT 0000000000000000\n");
            pad.enable(false);
            awaitCommand(sent, "VIDEO-INPUT\n");
            assert decoder.decode(link.pull(decoder.packet, null), true);
            assert sent.toString(StandardCharsets.US_ASCII).endsWith("MIXDBG/2 VIDEO-AV-PULL\n");
            input.check();
        }
    }

    private static void controls() {
        int[] buttons = {KEYCODE_DPAD_UP, KEYCODE_DPAD_DOWN, KEYCODE_DPAD_LEFT, KEYCODE_DPAD_RIGHT,
                KEYCODE_BUTTON_A, KEYCODE_BUTTON_B, KEYCODE_BUTTON_X, KEYCODE_BUTTON_Y, KEYCODE_BUTTON_L1,
                KEYCODE_BUTTON_R1, KEYCODE_BUTTON_L2, KEYCODE_BUTTON_R2, KEYCODE_BUTTON_SELECT,
                KEYCODE_BUTTON_START, KEYCODE_BUTTON_MODE, KEYCODE_BUTTON_THUMBL, KEYCODE_BUTTON_THUMBR};
        int[] keys = {KEYCODE_T, KEYCODE_G, KEYCODE_F, KEYCODE_H, KEYCODE_J, KEYCODE_K, KEYCODE_U,
                KEYCODE_I, KEYCODE_Q, KEYCODE_E, KEYCODE_1, KEYCODE_3, KEYCODE_DEL, KEYCODE_ENTER, KEYCODE_TAB,
                KEYCODE_Z, KEYCODE_X, KEYCODE_W, KEYCODE_S, KEYCODE_A, KEYCODE_D,
                KEYCODE_DPAD_UP, KEYCODE_DPAD_DOWN, KEYCODE_DPAD_LEFT, KEYCODE_DPAD_RIGHT};
        for (int i = 0; i < buttons.length; ++i) assert AndroidInput.controller(buttons[i]) == 1 << i;
        for (int i = 0; i < keys.length; ++i) assert AndroidInput.keyboard(keys[i]) == 1 << i;
        AndroidInput input = new AndroidInput(null, () -> {});
        assert input.gamepad && input.keyboard;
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
        assert pad.button(1, AndroidInput.keyboard(KEYCODE_D), true);
        assert pad.button(1, AndroidInput.keyboard(KEYCODE_DPAD_RIGHT), true);
        assert pad.snapshot(report) && Identity.hex(report).equals("140401007f147f81");
        assert pad.snapshot(report) && Identity.hex(report).equals("040401007f147f81");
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
        Set<String> usb = Set.of("/dev/bus/usb/001/002"), peers = Set.of("192.168.0.22");
        assert Discovery.choices(usb, peers, "192.168.0.22", true).equals(
                List.of("192.168.0.22", "/dev/bus/usb/001/002"));
        assert Discovery.choices(usb, peers, null, false).get(0).startsWith("/dev/");
        assert Discovery.choices(usb, Set.of(), "192.168.0.25", true).get(0).startsWith("/dev/");
        assert Discovery.choices(Set.of(), peers, null, false).get(0).equals("192.168.0.22");
        frames();
        invalidReply();
        controls();
        GipTest.run();
        audio();
        usb(keyframe(), delta(), false, false, false);
        usb(keyframe(), delta(), false, true, false);
        usb(keyframe(), delta(), false, true, true);
        separateInput();
        if (args.length > 0) {
            byte[] data = Files.readAllBytes(Path.of(args[0]));
            int cut = 16 + ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN).getInt(8);
            usb(Arrays.copyOf(data, cut), Arrays.copyOfRange(data, cut, data.length), true, true, true);
        }
        System.out.println("Android Stream host tests passed");
    }
}
