// SPDX-License-Identifier: GPL-3.0-only
package android.security.keystore;

import java.io.ByteArrayInputStream;
import java.security.InvalidParameterException;
import java.security.KeyStore;
import java.security.KeyStoreException;
import java.security.SecureRandom;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.util.Base64;
import java.util.Collections;
import javax.crypto.spec.SecretKeySpec;
import junit.framework.TestCase;

public class KeyStoreContractsTest extends TestCase {
	// Self-signed test fixture, only used to check storage and retrieval.
	private static final String CERTIFICATE =
	    "MIIBcjCCARigAwIBAgIUN7W8fDKpvUpa1+bXuhbyTbxaD6QwCgYIKoZIzj0EAwIw" +
	    "HzEdMBsGA1UEAwwUQVRMIFRlc3QgQ2VydGlmaWNhdGUwHhcNMjYxMjI5MDExNzE1" +
	    "WhcNMjYxMjMwMDExNzE1WjAfMR0wGwYDVQQDDBRBVEwgVGVzdCBDZXJ0aWZpY2F0" +
	    "ZTBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IABPmTpCYc5AThIQktykQtoC7A6LqQ" +
	    "Nho+sRwGMkiA/WR7EnFyaTYSHudJ3iOTawi+MPo8uI4R5ZkF997dNNpaUKSjMjAw" +
	    "MB0GA1UdDgQWBBSdsGWV0bqciZmRCLyA2szpMObqlzAPBgNVHRMBAf8EBTADAQH/" +
	    "MAoGCCqGSM49BAMCA0gAMEUCIQC97A1O+YsXIhib52dngmJhF0BfoEbl3sMcETPE" +
	    "4PJtYQIgQ3Mw8gOZ1tWwIE01u23uaXqtmK0+mZA8yagOGOKQkJs=";

	public void testAliases() throws Exception {
		Certificate cert = CertificateFactory.getInstance("X.509").generateCertificate(
		    new ByteArrayInputStream(Base64.getDecoder().decode(CERTIFICATE)));
		AndroidKeyStore store = new AndroidKeyStore();
		store.engineLoad(null, null);
		int size = store.engineSize();
		String alias = "atl/test.ñ-" + System.nanoTime();
		assertNull(store.engineGetCreationDate(alias));
		try {
			store.engineSetEntry(alias, new KeyStore.TrustedCertificateEntry(cert), null);
			assertTrue(store.engineContainsAlias(alias));
			assertTrue(store.engineIsCertificateEntry(alias));
			assertFalse(store.engineIsKeyEntry(alias));
			assertNotNull(store.engineGetCreationDate(alias));
			assertEquals(size + 1, store.engineSize());
			assertTrue(Collections.list(store.engineAliases()).contains(alias));
			assertNull(store.engineGetCertificateChain(alias));
			assertEquals(cert, store.engineGetCertificate(alias));
			assertEquals(alias, store.engineGetCertificateAlias(cert));
			store.engineSetKeyEntry(alias, new SecretKeySpec(new byte[16], "AES"), null, null);
			assertTrue(store.engineIsKeyEntry(alias));
			assertNull(store.engineGetCertificateAlias(cert));
			assertEquals(size + 1, store.engineSize());
			try { store.engineSetCertificateEntry(alias, cert); fail(); } catch (KeyStoreException expected) {}
			assertFalse(store.engineIsCertificateEntry(alias));
			assertEquals("AES", store.engineGetKey(alias, null).getAlgorithm());
		} finally {
			store.engineDeleteEntry(alias);
		}
		assertEquals(size, store.engineSize());
		assertFalse(store.engineContainsAlias(alias));
	}

	public void testEntryRestrictions() throws Exception {
		AndroidKeyStore store = new AndroidKeyStore();
		try { store.engineSetKeyEntry("test", new byte[1], null); fail(); } catch (KeyStoreException expected) {}
		try { store.engineStore(null, null); fail(); } catch (UnsupportedOperationException expected) {}
		try { store.engineLoad(null, new char[0]); fail(); } catch (IllegalArgumentException expected) {}
		try { store.engineLoad(new ByteArrayInputStream(new byte[0]), null); fail(); } catch (IllegalArgumentException expected) {}
		KeyGenerator generator = new KeyGenerator.AES();
		try { generator.engineInit((SecureRandom)null); fail(); } catch (InvalidParameterException expected) {}
		try { generator.engineInit(128, null); fail(); } catch (InvalidParameterException expected) {}
	}

	public void testTrustStoreReadOnly() throws Exception {
		AndroidCAStore store = new AndroidCAStore();
		store.engineLoad(new ByteArrayInputStream(new byte[0]), null);
		assertNull(store.engineGetKey("test", null));
		assertNull(store.engineGetCertificateChain("test"));
		assertFalse(store.engineIsKeyEntry("test"));
		try { store.engineStore(null, null); fail(); } catch (UnsupportedOperationException expected) {}
	}

	public void testProviderMetadata() throws Exception {
		AndroidKeyStorePrivateKey handle = new AndroidKeyStorePrivateKey(null);
		assertNull(handle.getFormat());
		assertNull(handle.getEncoded());
		assertEquals(16, new AndroidKeyStoreAuthenticatedAESCipherSpi.GCM().engineGetBlockSize());
		AndroidKeyStoreRSACipherSpi cipher = new AndroidKeyStoreRSACipherSpi.PKCS1Padding();
		assertEquals(0, cipher.engineGetBlockSize());
		assertNull(cipher.engineGetIV());
		try { cipher.engineSetPadding("other"); fail(); } catch (UnsupportedOperationException expected) {}
		try { cipher.engineSetMode("other"); fail(); } catch (UnsupportedOperationException expected) {}
	}
}
