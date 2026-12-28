package android.media;

import java.util.UUID;

/** The guest has no crypto plugin. Never accept a protected session for clear playback. */
public final class MediaCrypto {
	public MediaCrypto(UUID uuid, byte[] sessionId) throws MediaCryptoException {
		java.util.Objects.requireNonNull(uuid);
		java.util.Objects.requireNonNull(sessionId);
		throw new MediaCryptoException("no DRM scheme is supported");
	}

	public static boolean isCryptoSchemeSupported(UUID uuid) {
		return MediaDrm.isCryptoSchemeSupported(uuid);
	}

	public boolean requiresSecureDecoderComponent(String mime) {
		java.util.Objects.requireNonNull(mime);
		throw new IllegalStateException();
	}

	public void setMediaDrmSession(byte[] sessionId) throws MediaCryptoException {
		java.util.Objects.requireNonNull(sessionId);
		throw new MediaCryptoException("no DRM scheme is supported");
	}

	// Construction fails before any native context is obtained.
	public void release() {}

	@Override protected void finalize() {
		release();
	}
}
