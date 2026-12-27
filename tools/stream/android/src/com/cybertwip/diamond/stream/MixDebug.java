// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;

/** The same MIXDBG/1 pairing and MIXDBG/2 pull commands as the desktop viewer. */
final class MixDebug implements StreamLink {
    private final DataInputStream input;
    private final OutputStream output;
    private final byte[] header = new byte[64];
    private final byte[] response = new byte[65536];
    private boolean first = true;
    private boolean controls, audio, duplex;

    MixDebug(InputStream input, OutputStream output) {
        this.input = new DataInputStream(input);
        this.output = output;
    }

    void pair(Identity key, Consumer<String> prompt)
            throws IOException, GeneralSecurityException, InterruptedException {
        if (!"Diamond J36 debug 1".equals(command("hello")))
            throw new IOException("Select a J36 Ultra running Diamond.");
        List<String> caps = Arrays.asList(command("capabilities").split("\\s+"));
        controls = caps.contains("video-pad1");
        audio = caps.contains("video-av1");
        duplex = controls && audio && caps.contains("video-pad2");
        if (!caps.contains("pair-v1") || (!audio && !caps.contains("video-dvf1")))
            throw new IOException("USB video is unavailable. Update the J36 dashboard.");
        String nonce = command("challenge");
        if (!nonce.matches("[0-9a-fA-F]{64}")) throw new IOException("Invalid pairing challenge.");
        byte[] challenge = new byte[32];
        for (int i = 0; i < challenge.length; i++)
            challenge[i] = (byte) Integer.parseInt(nonce.substring(2 * i, 2 * i + 2), 16);
        String result = command("prove " + Identity.hex(key.publicKey) + " " + Identity.hex(key.proof(true, challenge)));
        if ("trusted".equals(result)) return;
        if (!"unpaired".equals(result) || !"pending".equals(command("pair Diamond Stream")))
            throw new IOException("The handheld did not accept the pairing request.");
        prompt.accept(key.fingerprint());
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(70);
        while (System.nanoTime() - deadline < 0) {
            String status = command("pair-result");
            if ("paired".equals(status) || "paired for this boot".equals(status)) {
                prompt.accept(null);
                return;
            }
            if (!"pending".equals(status)) break;
            Thread.sleep(250);
        }
        throw new IOException("Pairing expired or was declined.");
    }

    private String command(String command) throws IOException {
        int length = exchange(1, command, response);
        return new String(response, 0, length, StandardCharsets.UTF_8).trim();
    }

    private synchronized void send(String prefix, String command) throws IOException {
        output.write((prefix + " " + command + "\n").getBytes(StandardCharsets.US_ASCII));
        output.flush();
    }

    private int exchange(int version, String command, byte[] body) throws IOException {
        String prefix = "MIXDBG/" + version;
        send(prefix, command);
        int end = 0;
        while (end < header.length) {
            byte b = input.readByte();
            if (b == '\n') break;
            header[end++] = b;
        }
        String[] fields = new String(header, 0, end, StandardCharsets.US_ASCII).split(" ", -1);
        if (end >= header.length || fields.length != 3 || !prefix.equals(fields[0])
                || !("OK".equals(fields[1]) || "ERR".equals(fields[1]))
                || !fields[2].matches("[0-9]{1,6}")) throw new IOException("Invalid USB Debug response.");
        int length = Integer.parseInt(fields[2]);
        boolean error = "ERR".equals(fields[1]);
        if (length > body.length || (error && length > 4096)) throw new IOException("Invalid USB reply length.");
        input.readFully(body, 0, length);
        if (error) throw new IOException(new String(body, 0, length, StandardCharsets.UTF_8).trim());
        return length;
    }

    @Override public boolean controls() { return controls; }
    @Override public boolean audio() { return audio; }
    @Override public boolean duplex() { return duplex; }

    @Override public void sendInput(byte[] report) throws IOException {
        if (!duplex || first) throw new IOException("Controller input unavailable.");
        send("MIXDBG/2", report == null ? "VIDEO-INPUT" : "VIDEO-INPUT " + Identity.hex(report));
    }

    @Override public int pull(byte[] packet, byte[] pad) throws IOException {
        String command = audio ? "VIDEO-AV" : "VIDEO";
        if (duplex && !first) command += "-PULL";
        else if (!first) {
            command += "-NEXT";
            if (controls && pad != null) command += " " + Identity.hex(pad);
        }
        int size = exchange(2, command, packet);
        first = false;
        return size;
    }

    @Override public void close() throws IOException {
        try { input.close(); } finally { output.close(); }
    }
}
