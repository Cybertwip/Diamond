package android.content;

import android.os.Parcel;
import android.os.Parcelable;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/* Process-local attribution chain. Carrying an identity here never grants
 * permissions or registers that identity with an external system. */
public final class AttributionSource implements Parcelable {
	private final int mUid;
	private final String mPackageName;
	private final String mAttributionTag;
	private final ContextParams mParams;

	AttributionSource(int uid, String packageName, String attributionTag) {
		this(uid, packageName, attributionTag, null);
	}

	AttributionSource(int uid, String packageName, String attributionTag, ContextParams params) {
		mUid = uid;
		mPackageName = packageName;
		mAttributionTag = attributionTag;
		mParams = params == null ? ContextParams.EMPTY : params;
	}

	public int getUid() {
		return mUid;
	}

	public String getPackageName() {
		return mPackageName;
	}

	public String getAttributionTag() {
		return mAttributionTag;
	}

	public Set<String> getRenouncedPermissions() {
		return mParams.getRenouncedPermissions();
	}

	public AttributionSource getNext() {
		return mParams.getNextAttributionSource();
	}

	@Override
	public int describeContents() {
		return 0;
	}

	@Override
	public void writeToParcel(Parcel dest, int flags) {
		dest.writeInt(mUid);
		dest.writeString(mPackageName);
		dest.writeString(mAttributionTag);
		dest.writeStringArray(getRenouncedPermissions().toArray(new String[0]));
		dest.writeTypedObject(getNext(), flags);
	}

	public static final Parcelable.Creator<AttributionSource> CREATOR = new Parcelable.Creator<AttributionSource>() {
		@Override
		public AttributionSource createFromParcel(Parcel in) {
			int uid = in.readInt();
			String pkg = in.readString();
			String tag = in.readString();
			String[] permissions = in.createStringArray();
			ContextParams params = new ContextParams.Builder()
			    .setRenouncedPermissions(permissions == null ? null : new HashSet<>(Arrays.asList(permissions)))
			    .setNextAttributionSource(in.readTypedObject(this)).build();
			return new AttributionSource(uid, pkg, tag, params);
		}

		@Override
		public AttributionSource[] newArray(int size) {
			return new AttributionSource[size];
		}
	};

	@Override
	public boolean equals(Object o) {
		if (!(o instanceof AttributionSource))
			return false;
		AttributionSource that = (AttributionSource)o;
		return mUid == that.mUid && java.util.Objects.equals(mPackageName, that.mPackageName)
		    && java.util.Objects.equals(mAttributionTag, that.mAttributionTag)
		    && getRenouncedPermissions().equals(that.getRenouncedPermissions())
		    && java.util.Objects.equals(getNext(), that.getNext());
	}

	@Override
	public int hashCode() {
		return java.util.Objects.hash(mUid, mPackageName, mAttributionTag, getRenouncedPermissions(), getNext());
	}
}
