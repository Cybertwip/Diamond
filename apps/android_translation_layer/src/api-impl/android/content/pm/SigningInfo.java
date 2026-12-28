package android.content.pm;

import android.os.Parcel;
import android.os.Parcelable;
import android.util.ArraySet;
import java.security.PublicKey;
import java.util.Collection;

/**
 * Information pertaining to the signing certificates used to sign a package.
 */
public final class SigningInfo implements Parcelable {
	public static final int VERSION_JAR = 1;
	public static final int VERSION_SIGNING_BLOCK_V2 = 2;
	public static final int VERSION_SIGNING_BLOCK_V3 = 3;
	public static final int VERSION_SIGNING_BLOCK_V4 = 4;

	private final Signature[] signatures;
	private final int schemeVersion;
	private final ArraySet<PublicKey> publicKeys;
	private final Signature[] history;

	/* Keep the existing SigningDetails wire order, including the short unknown form. */
	private SigningInfo(Parcel in) {
		if (in.readBoolean()) {
			signatures = null;
			schemeVersion = 0;
			publicKeys = null;
			history = null;
			return;
		}
		signatures = in.createTypedArray(Signature.CREATOR);
		schemeVersion = in.readInt();
		ArraySet<?> keys = in.readArraySet(null);
		publicKeys = keys == null ? null : new ArraySet<>(keys.size());
		if (keys != null) {
			for (Object key : keys) publicKeys.add((PublicKey)key);
		}
		history = in.createTypedArray(Signature.CREATOR);
	}

	@Override
	public void writeToParcel(Parcel dest, int parcelableFlags) {
		dest.writeBoolean(signatures == null);
		if (signatures == null) {
			return;
		}
		dest.writeTypedArray(signatures, parcelableFlags);
		dest.writeInt(schemeVersion);
		dest.writeArraySet(publicKeys);
		dest.writeTypedArray(history, parcelableFlags);
	}

	public static final Parcelable.Creator<SigningInfo> CREATOR = new Parcelable.Creator<SigningInfo>() {
		@Override
		public SigningInfo createFromParcel(Parcel source) {
			return new SigningInfo(source);
		}

		@Override
		public SigningInfo[] newArray(int size) {
			return new SigningInfo[size];
		}
	};

	public SigningInfo() {
		this((Signature[])null);
	}

	public SigningInfo(int schemeVersion, Collection<Signature> apkContentsSigners, Collection<PublicKey> publicKeys,
	                   Collection<Signature> signingCertificateHistory) {
		boolean known = schemeVersion > 0 && apkContentsSigners != null && !apkContentsSigners.isEmpty();
		signatures = known ? apkContentsSigners.toArray(new Signature[0]) : null;
		this.schemeVersion = known ? schemeVersion : 0;
		this.publicKeys = known && publicKeys != null && !publicKeys.isEmpty() ? new ArraySet<>(publicKeys) : null;
		Signature[] past = known && signingCertificateHistory != null && !signingCertificateHistory.isEmpty()
		    ? signingCertificateHistory.toArray(new Signature[0]) : null;
		history = past != null && !Signature.areExactMatch(signatures, past) ? past : null;
	}

	public SigningInfo(SigningInfo orig) {
		// Arrays and sets are private and never returned directly.
		signatures = orig.signatures;
		schemeVersion = orig.schemeVersion;
		publicKeys = orig.publicKeys;
		history = orig.history;
	}

	/** @hide */
	public SigningInfo(Signature[] signatures) {
		this(signatures, 0);
	}

	SigningInfo(Signature[] signatures, int version) {
		this.signatures = signatures == null ? null : signatures.clone();
		schemeVersion = version;
		publicKeys = null;
		history = null;
	}

	@Override
	public int describeContents() {
		return 0;
	}

	/**
	 * Although relatively uncommon, packages may be signed by more than one signer, in which case
	 * their identity is viewed as being the set of all signers, not just any one.
	 */
	public boolean hasMultipleSigners() {
		return signatures != null && signatures.length > 1;
	}

	/**
	 * APK Signature Scheme v3 enables packages to provide a proof-of-rotation record that the
	 * platform verifies, and uses, to allow the use of new signing certificates.
	 */
	public boolean hasPastSigningCertificates() {
		return history != null && history.length > 0;
	}

	/**
	 * Returns the signing certificates this package has proven it is authorized to use. Returns
	 * null if the package is signed by multiple signers.
	 */
	public Signature[] getSigningCertificateHistory() {
		if (hasMultipleSigners()) {
			return null;
		}
		return hasPastSigningCertificates() ? history.clone() : getApkContentsSigners();
	}

	public int getSchemeVersion() {
		return schemeVersion;
	}

	public boolean signersMatchExactly(SigningInfo other) {
		return Signature.areExactMatch(signatures, other.signatures);
	}

	/**
	 * Returns the public keys for the signing certificates (AOSP SigningDetails.getPublicKeys(): the keys of
	 * the signers' certificates).
	 */
	public Collection<PublicKey> getPublicKeys() {
		if (publicKeys != null) return new ArraySet<>(publicKeys);
		ArraySet<PublicKey> keys = new ArraySet<>();
		if (signatures != null) {
			for (Signature signature : signatures) {
				try {
					keys.add(signature.getPublicKey());
				} catch (java.security.cert.CertificateException e) {
					throw new IllegalStateException("Signer certificate is not a valid X.509 certificate", e);
				}
			}
		}
		return keys;
	}

	/**
	 * Returns the signing certificates used to sign the APK contents of this application.
	 */
	public Signature[] getApkContentsSigners() {
		return signatures == null ? null : signatures.clone();
	}
}
