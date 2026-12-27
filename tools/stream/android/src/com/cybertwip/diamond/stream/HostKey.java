// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import java.io.IOException;
import java.security.GeneralSecurityException;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.spec.ECGenParameterSpec;

final class HostKey {
    private static final String ALIAS = "diamond-stream";

    static boolean present() {
        try {
            KeyStore store = KeyStore.getInstance("AndroidKeyStore");
            store.load(null);
            return store.containsAlias(ALIAS);
        } catch (IOException | GeneralSecurityException | SecurityException ignored) {
            return false;
        }
    }

    static Identity load(boolean create) throws IOException, GeneralSecurityException {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (store.containsAlias(ALIAS)) {
            return new Identity(new KeyPair(store.getCertificate(ALIAS).getPublicKey(),
                    (PrivateKey) store.getKey(ALIAS, null)));
        }
        if (!create) throw new IOException("Pair once over USB Debug before using Wi-Fi.");
        KeyPairGenerator generator = KeyPairGenerator.getInstance("Ed25519", "AndroidKeyStore");
        generator.initialize(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(new ECGenParameterSpec("ed25519"))
                .setDigests(KeyProperties.DIGEST_NONE).build());
        return new Identity(generator.generateKeyPair());
    }
}
