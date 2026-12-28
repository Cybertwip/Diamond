package android.content.pm;

import android.app.Person;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.LocusId;
import android.graphics.drawable.Icon;
import android.os.Bundle;
import android.os.Parcel;
import android.os.Parcelable;
import android.os.PersistableBundle;
import android.os.UserHandle;
import android.text.TextUtils;
import java.util.LinkedHashSet;
import java.util.Objects;
import java.util.Set;

/* A shortcut is a snapshot. The service stores and returns independent copies. */
public class ShortcutInfo implements Parcelable {
	public static final int DISABLED_REASON_NOT_DISABLED = 0;
	public static final int DISABLED_REASON_BY_APP = 1;
	public static final int DISABLED_REASON_APP_CHANGED = 2;
	public static final int DISABLED_REASON_UNKNOWN = 3;
	public static final int SURFACE_LAUNCHER = 1;
	static final int RANK_NOT_SET = Integer.MAX_VALUE;
	static final int FLAG_DYNAMIC = 1;
	static final int FLAG_PINNED = 1 << 1;
	static final int FLAG_KEY_FIELDS_ONLY = 1 << 4;
	static final int FLAG_MANIFEST = 1 << 5;
	static final int FLAG_DISABLED = 1 << 6;
	static final int FLAG_IMMUTABLE = 1 << 8;
	static final int FLAG_LONG_LIVED = 1 << 13;
	static final int FLAG_CACHED_ALL = (1 << 14) | (1 << 29) | (1 << 30);
	private int mFlags;
	private int mDisabledReason;
	private int mUserId = UserHandle.myUserId();

	private String mId;
	private String mPackageName;
	private ComponentName mActivity;
	private CharSequence mTitle;
	private CharSequence mText;
	private CharSequence mDisabledMessage;
	private Intent[] mIntents;
	private Set<String> mCategories;
	private PersistableBundle mExtras;
	private LocusId mLocusId;
	private int mRank;
	private int mExcludedSurfaces;
	private long mLastChangedTimestamp;
	private Icon mIcon;
	private Person[] mPersons;
	private boolean mLongLivedSet;

	public ShortcutInfo() {}

	ShortcutInfo(ShortcutInfo source) {
		mId = source.mId;
		mPackageName = source.mPackageName;
		mUserId = source.mUserId;
		mFlags = source.mFlags;
		mDisabledReason = source.mDisabledReason;
		merge(source);
		mLastChangedTimestamp = source.mLastChangedTimestamp;
		mRank = source.mRank;
	}

	void merge(ShortcutInfo source) {
		if (source.mActivity != null) mActivity = source.mActivity;
		if (source.mTitle != null) mTitle = source.mTitle.toString();
		if (source.mText != null) mText = source.mText.toString();
		if (source.mDisabledMessage != null) mDisabledMessage = source.mDisabledMessage.toString();
		if (source.mIntents != null) mIntents = source.getIntents();
		if (source.mCategories != null) mCategories = new LinkedHashSet<>(source.mCategories);
		if (source.mExtras != null) mExtras = source.mExtras.deepCopy();
		if (source.mLocusId != null) mLocusId = source.mLocusId;
		if (source.mIcon != null) mIcon = source.mIcon;
		if (source.mPersons != null) mPersons = source.getPersons();
		if (source.mRank != RANK_NOT_SET) mRank = source.mRank;
		if (source.mLongLivedSet) {
			mLongLivedSet = true;
			mFlags = (mFlags & ~FLAG_LONG_LIVED) | (source.mFlags & FLAG_LONG_LIVED);
		}
		mExcludedSurfaces = source.mExcludedSurfaces;
		mLastChangedTimestamp = System.currentTimeMillis();
	}

	void publish(ComponentName activity, int flags, int rank) {
		mActivity = activity;
		mFlags = (mFlags & FLAG_LONG_LIVED) | flags;
		mDisabledReason = DISABLED_REASON_NOT_DISABLED;
		mRank = rank;
		mLastChangedTimestamp = System.currentTimeMillis();
	}

	void setDisabled(boolean disabled, CharSequence message) {
		if (disabled) {
			mFlags |= FLAG_DISABLED;
			mDisabledReason = DISABLED_REASON_BY_APP;
			if (message != null) mDisabledMessage = message.toString();
		} else {
			mFlags &= ~FLAG_DISABLED;
			mDisabledReason = DISABLED_REASON_NOT_DISABLED;
		}
		mLastChangedTimestamp = System.currentTimeMillis();
	}

	void setRank(int rank) {
		if (mRank != rank) {
			mRank = rank;
			mLastChangedTimestamp = System.currentTimeMillis();
		}
	}

	/* AOSP ShortcutInfo.validateIcon (tint check left out: ATL Icon has no hasTint) */
	public static Icon validateIcon(Icon icon) {
		switch (icon.getType()) {
			case Icon.TYPE_RESOURCE:
			case Icon.TYPE_BITMAP:
			case Icon.TYPE_ADAPTIVE_BITMAP:
			case Icon.TYPE_URI:
			case Icon.TYPE_URI_ADAPTIVE_BITMAP:
				break;
			default:
				throw new IllegalArgumentException("Unsupported icon type:"
				    + " only the bitmap and resource types are supported");
		}
		return icon;
	}

	/* @hide in AOSP; kept for the builder fields */
	public Icon getIcon() {
		return mIcon;
	}

	public Person[] getPersons() {
		return mPersons == null ? null : mPersons.clone();
	}

	public boolean isLongLived() {
		return (mFlags & FLAG_LONG_LIVED) != 0;
	}

	public String getId() {
		return mId;
	}

	public String getPackage() {
		return mPackageName;
	}

	public ComponentName getActivity() {
		return mActivity;
	}

	public CharSequence getShortLabel() {
		return mTitle;
	}

	public CharSequence getLongLabel() {
		return mText;
	}

	public CharSequence getDisabledMessage() {
		return mDisabledMessage;
	}

	public int getDisabledReason() {
		return mDisabledReason;
	}

	public Set<String> getCategories() {
		return mCategories;
	}

	/* AOSP: a copy of the last intent */
	public Intent getIntent() {
		if (mIntents == null || mIntents.length == 0) {
			return null;
		}
		return new Intent(mIntents[mIntents.length - 1]);
	}

	public Intent[] getIntents() {
		if (mIntents == null) {
			return null;
		}
		Intent[] ret = new Intent[mIntents.length];
		for (int i = 0; i < ret.length; i++) {
			ret[i] = new Intent(mIntents[i]);
		}
		return ret;
	}

	public PersistableBundle getExtras() {
		return mExtras;
	}

	public LocusId getLocusId() {
		return mLocusId;
	}

	public int getRank() {
		return mRank;
	}

	public UserHandle getUserHandle() {
		return new UserHandle(mUserId);
	}

	public long getLastChangedTimestamp() {
		return mLastChangedTimestamp;
	}

	public boolean isDynamic() {
		return (mFlags & FLAG_DYNAMIC) != 0;
	}

	public boolean isPinned() {
		return (mFlags & FLAG_PINNED) != 0;
	}

	public boolean isDeclaredInManifest() {
		return (mFlags & FLAG_MANIFEST) != 0;
	}

	public boolean isCached() {
		return (mFlags & FLAG_CACHED_ALL) != 0;
	}

	public boolean isImmutable() {
		return (mFlags & FLAG_IMMUTABLE) != 0;
	}

	public boolean isEnabled() {
		return (mFlags & FLAG_DISABLED) == 0;
	}

	public boolean hasKeyFieldsOnly() {
		return (mFlags & FLAG_KEY_FIELDS_ONLY) != 0;
	}

	public boolean isExcludedFromSurfaces(int surface) {
		return (mExcludedSurfaces & surface) != 0;
	}

	public int getExcludedFromSurfaces() {
		return mExcludedSurfaces;
	}

	// Android 16 field order. Intent extras are carried separately as
	// persistable values. ATL resolves resource labels before publication.
	private ShortcutInfo(Parcel source) {
		ClassLoader loader = ShortcutInfo.class.getClassLoader();
		mUserId = source.readInt();
		mId = source.readString8();
		mPackageName = source.readString8();
		mActivity = source.readParcelable(loader, ComponentName.class);
		mFlags = source.readInt();
		source.readInt(); // icon resource ID is carried by Icon
		mLastChangedTimestamp = source.readLong();
		mDisabledReason = source.readInt();
		if (source.readInt() == 0)
			return;
		mIcon = source.readParcelable(loader, Icon.class);
		mTitle = source.readCharSequence();
		source.readInt();
		mText = source.readCharSequence();
		source.readInt();
		mDisabledMessage = source.readCharSequence();
		source.readInt();
		mIntents = source.readParcelableArray(loader, Intent.class);
		PersistableBundle[] extras = source.readParcelableArray(loader, PersistableBundle.class);
		if (mIntents != null && extras != null)
			for (int i = 0; i < Math.min(mIntents.length, extras.length); i++)
				if (extras[i] != null) mIntents[i].replaceExtras(new Bundle(extras[i]));
		mRank = source.readInt();
		mExtras = source.readParcelable(loader, PersistableBundle.class);
		for (int i = 0; i < 5; i++) source.readString8(); // bitmap path and resource names
		int count = source.readInt();
		if (count > 0) {
			mCategories = new LinkedHashSet<>();
			for (int i = 0; i < count; i++) mCategories.add(source.readString8());
		}
		mPersons = source.readParcelableArray(loader, Person.class);
		mLocusId = source.readParcelable(loader, LocusId.class);
		source.readString8(); // icon URI
		source.readString8(); // splash theme
		mExcludedSurfaces = source.readInt();
		source.readHashMap(loader, String.class, Object.class); // capability bindings
	}

	@Override public int describeContents() { return 0; }

	@Override public void writeToParcel(Parcel dest, int flags) {
		dest.writeInt(mUserId);
		dest.writeString8(mId);
		dest.writeString8(mPackageName);
		dest.writeParcelable(mActivity, flags);
		dest.writeInt(mFlags);
		dest.writeInt(mIcon != null && mIcon.getType() == Icon.TYPE_RESOURCE ? mIcon.getResId() : 0);
		dest.writeLong(mLastChangedTimestamp);
		dest.writeInt(mDisabledReason);
		dest.writeInt(hasKeyFieldsOnly() ? 0 : 1);
		if (hasKeyFieldsOnly()) return;
		dest.writeParcelable(mIcon, flags);
		dest.writeCharSequence(mTitle);
		dest.writeInt(0);
		dest.writeCharSequence(mText);
		dest.writeInt(0);
		dest.writeCharSequence(mDisabledMessage);
		dest.writeInt(0);
		Intent[] intents = getIntents();
		PersistableBundle[] extras = intents != null ? new PersistableBundle[intents.length] : null;
		if (intents != null)
			for (int i = 0; i < intents.length; i++) {
				Bundle values = intents[i].getExtras();
				if (values != null) {
					extras[i] = new PersistableBundle(values);
					intents[i].replaceExtras((Bundle) null);
				}
			}
		dest.writeParcelableArray(intents, flags);
		dest.writeParcelableArray(extras, flags);
		dest.writeInt(mRank);
		dest.writeParcelable(mExtras, flags);
		for (int i = 0; i < 5; i++) dest.writeString8(null);
		dest.writeInt(mCategories != null ? mCategories.size() : 0);
		if (mCategories != null)
			for (String category : mCategories) dest.writeString8(category);
		dest.writeParcelableArray(mPersons, flags);
		dest.writeParcelable(mLocusId, flags);
		dest.writeString8(null);
		dest.writeString8(null);
		dest.writeInt(mExcludedSurfaces);
		dest.writeMap(null);
	}

	public static final Creator<ShortcutInfo> CREATOR = new Creator<ShortcutInfo>() {
		@Override public ShortcutInfo createFromParcel(Parcel source) { return new ShortcutInfo(source); }
		@Override public ShortcutInfo[] newArray(int size) { return new ShortcutInfo[size]; }
	};

	public static class Builder {
		private final String mId;
		private final String mPackageName;
		private ComponentName mActivity;
		private CharSequence mTitle;
		private CharSequence mText;
		private CharSequence mDisabledMessage;
		private Intent[] mIntents;
		private Set<String> mCategories;
		private PersistableBundle mExtras;
		private LocusId mLocusId;
		private int mRank = RANK_NOT_SET;
		private int mExcludedSurfaces;
		private Icon mIcon;
		private Person[] mPersons;
		private boolean mIsLongLived;
		private boolean mLongLivedSet;

		public Builder(Context context, String id) {
			if (TextUtils.isEmpty(id)) {
				throw new IllegalArgumentException("id cannot be empty");
			}
			mId = id;
			mPackageName = context != null ? context.getPackageName() : null;
		}

		public ShortcutInfo build() {
			ShortcutInfo info = new ShortcutInfo();
			info.mId = mId;
			info.mPackageName = mPackageName;
			info.mActivity = mActivity;
			info.mTitle = mTitle;
			info.mText = mText;
			info.mDisabledMessage = mDisabledMessage;
			info.mIntents = mIntents;
			info.mCategories = mCategories == null ? null : new LinkedHashSet<>(mCategories);
			info.mExtras = mExtras == null ? null : mExtras.deepCopy();
			info.mLocusId = mLocusId;
			info.mRank = mRank;
			info.mExcludedSurfaces = mExcludedSurfaces;
			info.mLastChangedTimestamp = System.currentTimeMillis();
			info.mIcon = mIcon;
			info.mPersons = mPersons == null ? null : mPersons.clone();
			info.mLongLivedSet = mLongLivedSet;
			if (mIsLongLived) info.mFlags |= FLAG_LONG_LIVED;
			return info;
		}

		public Builder setActivity(ComponentName activity) {
			mActivity = Objects.requireNonNull(activity, "activity cannot be null");
			return this;
		}

		public Builder setCategories(Set<String> categories) {
			mCategories = categories;
			return this;
		}

		public Builder setDisabledMessage(CharSequence disabledMessage) {
			mDisabledMessage = disabledMessage;
			return this;
		}

		public Builder setExcludedFromSurfaces(int surfaces) {
			mExcludedSurfaces = surfaces;
			return this;
		}

		public Builder setExtras(PersistableBundle extras) {
			mExtras = extras;
			return this;
		}

		public Builder setIcon(Icon icon) {
			mIcon = validateIcon(icon);
			return this;
		}

		public Builder setIntent(Intent intent) {
			return setIntents(new Intent[] {intent});
		}

		/* AOSP: every intent needs an action, the builder keeps copies */
		public Builder setIntents(Intent[] intents) {
			Objects.requireNonNull(intents, "intents cannot be null");
			if (intents.length == 0) {
				throw new IllegalArgumentException("intents cannot be empty");
			}
			Intent[] copies = new Intent[intents.length];
			for (int i = 0; i < intents.length; i++) {
				Objects.requireNonNull(intents[i], "intents cannot contain null");
				Objects.requireNonNull(intents[i].getAction(), "intent's action must be set");
				copies[i] = new Intent(intents[i]);
			}
			mIntents = copies;
			return this;
		}

		public Builder setLocusId(LocusId locusId) {
			mLocusId = Objects.requireNonNull(locusId, "locusId cannot be null");
			return this;
		}

		public Builder setLongLabel(CharSequence longLabel) {
			if (TextUtils.isEmpty(longLabel)) {
				throw new IllegalArgumentException("longLabel cannot be empty");
			}
			mText = longLabel;
			return this;
		}

		public Builder setLongLived(boolean longLived) {
			mLongLivedSet = true;
			mIsLongLived = longLived;
			return this;
		}

		public Builder setPerson(Person person) {
			return setPersons(new Person[] {person});
		}

		/* AOSP Builder.setPersons; clonePersons drops the icons via Person.toBuilder,
		   which ATL's Person lacks, so the array is copied as is */
		public Builder setPersons(Person[] persons) {
			Objects.requireNonNull(persons, "persons cannot be null");
			if (persons.length == 0) {
				throw new IllegalArgumentException("persons cannot be empty");
			}
			for (Person person : persons) {
				Objects.requireNonNull(person, "persons cannot contain null");
			}
			mPersons = persons.clone();
			return this;
		}

		public Builder setRank(int rank) {
			if (rank < 0) {
				throw new IllegalArgumentException("Rank cannot be negative");
			}
			mRank = rank;
			return this;
		}

		public Builder setShortLabel(CharSequence shortLabel) {
			if (TextUtils.isEmpty(shortLabel)) {
				throw new IllegalArgumentException("shortLabel cannot be empty");
			}
			mTitle = shortLabel;
			return this;
		}
	}
}
