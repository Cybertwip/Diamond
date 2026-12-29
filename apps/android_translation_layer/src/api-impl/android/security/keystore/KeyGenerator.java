package android.security.keystore;

import java.security.InvalidAlgorithmParameterException;
import java.security.KeyStoreException;
import java.security.NoSuchAlgorithmException;
import java.security.NoSuchProviderException;
import java.security.ProviderException;
import java.security.SecureRandom;
import java.security.spec.AlgorithmParameterSpec;
import javax.crypto.KeyGeneratorSpi;
import javax.crypto.SecretKey;

public abstract class KeyGenerator extends KeyGeneratorSpi {

	protected javax.crypto.KeyGenerator keyGenerator;
	protected AlgorithmParameterSpec params;

	public static class AES extends KeyGenerator {
		@Override
		protected void engineInit(AlgorithmParameterSpec params, SecureRandom random)
		    throws InvalidAlgorithmParameterException {
			try {
				init("AES", params, 128, random);
			} catch (NoSuchAlgorithmException | NoSuchProviderException e) {
				throw new ProviderException("Cannot initialize key generator", e);
			}
		}
	}

	public static class HmacSHA512 extends KeyGenerator {
		@Override
		protected void engineInit(AlgorithmParameterSpec params, SecureRandom random)
		    throws InvalidAlgorithmParameterException {
			try {
				init("HmacSHA512", params, 512, random);
			} catch (NoSuchAlgorithmException | NoSuchProviderException e) {
				throw new ProviderException("Cannot initialize key generator", e);
			}
		}
	}

	final void init(String algorithm, AlgorithmParameterSpec spec, int defaultBits, SecureRandom random)
	    throws NoSuchAlgorithmException, NoSuchProviderException, InvalidAlgorithmParameterException {
		keyGenerator = null;
		params = null;
		int bits = keySize(spec, defaultBits);
		javax.crypto.KeyGenerator generator = javax.crypto.KeyGenerator.getInstance(algorithm, "BC");
		generator.init(bits, random);
		keyGenerator = generator;
		params = spec;
	}

	/* like AndroidKeyStoreKeyGeneratorSpi.engineInit: the spec's key size, or the algorithm's default
	 * (AES 128 bits, HMAC the digest's output size) */
	private static int keySize(AlgorithmParameterSpec params, int defaultKeySizeBits) throws InvalidAlgorithmParameterException {
		if (!(params instanceof KeyGenParameterSpec))
			throw new InvalidAlgorithmParameterException("KeyGenParameterSpec required");
		int keySize = ((KeyGenParameterSpec)params).getKeySize();
		return keySize > 0 ? keySize : defaultKeySizeBits;
	}

	@Override
	protected SecretKey engineGenerateKey() {
		if (keyGenerator == null || params == null)
			throw new IllegalStateException("Generator not initialized");
		SecretKey key = keyGenerator.generateKey();
		try {
			new AndroidKeyStore().engineSetKeyEntry(((KeyGenParameterSpec)params).getKeystoreAlias(), key, null, null);
		} catch (KeyStoreException e) {
			throw new ProviderException("Keystore key generation failed", e);
		}
		return new AndroidKeyStoreSecretKey(key.getEncoded(), key.getAlgorithm());
	}

	@Override
	protected void engineInit(SecureRandom random) {
		throw new java.security.InvalidParameterException("KeyGenParameterSpec required");
	}

	@Override
	protected void engineInit(int keysize, SecureRandom random) {
		throw new java.security.InvalidParameterException("KeyGenParameterSpec required");
	}
}
