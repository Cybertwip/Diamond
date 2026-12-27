// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyPair;
import java.security.MessageDigest;
import java.security.PrivateKey;
import java.security.Signature;
import java.util.Arrays;
import java.util.Locale;

/** Ed25519 OpenSSH signatures matching hostProof in device/common/ota-client/lan.go. */
final class Identity {
    private static final byte[] ED25519 = {48, 42, 48, 5, 6, 3, 43, 101, 112, 3, 33, 0};
    private final PrivateKey key;
    final byte[] publicKey;

    Identity(KeyPair pair) throws GeneralSecurityException {
        byte[] encoded = pair.getPublic().getEncoded();
        if (encoded.length != ED25519.length + 32 ||
                !Arrays.equals(Arrays.copyOf(encoded, ED25519.length), ED25519))
            throw new GeneralSecurityException("Invalid Ed25519 host key");
        publicKey = Arrays.copyOfRange(encoded, ED25519.length, encoded.length);
        key = pair.getPrivate();
    }

    static String hex(byte[] bytes) {
        char[] out = new char[bytes.length * 2];
        for (int i = 0; i < bytes.length; i++) {
            out[i * 2] = Character.forDigit((bytes[i] >> 4) & 15, 16);
            out[i * 2 + 1] = Character.forDigit(bytes[i] & 15, 16);
        }
        return new String(out);
    }

    String fingerprint() throws GeneralSecurityException {
        String hash = hex(MessageDigest.getInstance("SHA-256").digest(publicKey)).toUpperCase(Locale.ROOT);
        StringBuilder result = new StringBuilder();
        for (int i = 0; i < 24; i += 4) {
            if (i > 0) result.append(' ');
            result.append(hash, i, i + 4);
        }
        return result.toString();
    }

    private static void field(Signature s, byte[] value) throws GeneralSecurityException {
        s.update(ByteBuffer.allocate(4).putInt(value.length).array());
        s.update(value);
    }

    byte[] proof(boolean usb, byte[] challenge) throws GeneralSecurityException {
        if (challenge == null || challenge.length != 32) throw new GeneralSecurityException("Invalid challenge");
        Signature s = Signature.getInstance("Ed25519");
        s.initSign(key);
        s.update("SSHSIG".getBytes(StandardCharsets.US_ASCII));
        field(s, (usb ? "diamond-usb" : "diamond-stream").getBytes(StandardCharsets.US_ASCII));
        field(s, new byte[0]);
        field(s, "sha512".getBytes(StandardCharsets.US_ASCII));
        field(s, MessageDigest.getInstance("SHA-512").digest(challenge));
        return s.sign();
    }
}
