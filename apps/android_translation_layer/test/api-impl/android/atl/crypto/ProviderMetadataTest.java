// SPDX-License-Identifier: GPL-3.0-only
package android.atl.crypto;

import junit.framework.TestCase;

public class ProviderMetadataTest extends TestCase {
	public void testParameters() {
		assertEquals("AndroidOpenSSL IV AlgorithmParameters", new IvParameters.AES().engineToString());
		assertEquals("AndroidOpenSSL GCM AlgorithmParameters", new IvParameters.GCM().engineToString());
	}

	public void testCipherMetadata() {
		OpenSSLAeadCipher.AES_GCM aes = new OpenSSLAeadCipher.AES_GCM();
		assertEquals("AES", aes.getBaseCipherName());
		assertEquals(16, aes.engineGetBlockSize());
		assertEquals(0, aes.getAead());
		assertEquals(0, aes.getOutputSizeForUpdate(17));
		OpenSSLAeadCipher.ChaCha20Poly1305 stream = new OpenSSLAeadCipher.ChaCha20Poly1305();
		assertEquals("ChaCha20", stream.getBaseCipherName());
		assertEquals(0, stream.engineGetBlockSize());
		assertEquals(1, stream.getAead());
		assertEquals(0, stream.getOutputSizeForUpdate(33));
		OpenSSLEvpCipherAES ctr = new OpenSSLEvpCipherAES.AES.CTR();
		assertEquals("AES", ctr.getBaseCipherName());
		assertEquals(16, ctr.engineGetBlockSize());
	}
}
