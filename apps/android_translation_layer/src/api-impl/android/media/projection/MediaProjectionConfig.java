package android.media.projection;

import static android.view.Display.DEFAULT_DISPLAY;


import android.content.Context;
import android.content.Intent;
import android.content.pm.ResolveInfo;
import android.os.Parcelable;
import java.util.Objects;

import com.android.internal.util.AnnotationValidations;
import com.android.internal.util.DataClass;


@DataClass(
		genEqualsHashCode = true,
		genAidl = true,
		genSetters = false,
		genConstructor = false,
		genBuilder = false,
		genToString = false,
		genHiddenConstDefs = true,
		genHiddenGetters = true,
		genConstDefs = false
)
/* AOSP media/java/android/media/projection/MediaProjectionConfig.java (DataClass validation of the
 * local IntDef CaptureRegion dropped with the annotation) */
public final class MediaProjectionConfig implements Parcelable {

	public static final int CAPTURE_REGION_USER_CHOICE = 0;

	public static final int CAPTURE_REGION_FIXED_DISPLAY = 1;
	public static final int PROJECTION_SOURCE_DISPLAY = 2;
	public static final int PROJECTION_SOURCE_DISPLAY_REGION = 4;
	public static final int PROJECTION_SOURCE_APP = 8;
	public static final int PROJECTION_SOURCE_APP_CONTENT = 16;
	public static final int DEFAULT_PROJECTION_SOURCES = PROJECTION_SOURCE_DISPLAY | PROJECTION_SOURCE_APP;
	private static final int VALID_SOURCES = DEFAULT_PROJECTION_SOURCES | PROJECTION_SOURCE_DISPLAY_REGION
	    | PROJECTION_SOURCE_APP_CONTENT;

	private final int mDisplayToCapture;
	private final int mRegionToCapture;
	private final int sources;
	private final int initial;
	private final String hint;
	private final boolean ownContent;

	private MediaProjectionConfig(Builder builder) {
		mDisplayToCapture = DEFAULT_DISPLAY;
		sources = builder.sources == 0 ? DEFAULT_PROJECTION_SOURCES : builder.sources;
		mRegionToCapture = sources == PROJECTION_SOURCE_DISPLAY ? CAPTURE_REGION_FIXED_DISPLAY : CAPTURE_REGION_USER_CHOICE;
		initial = builder.initial;
		hint = builder.hint;
		ownContent = builder.ownContent;
	}

	public static MediaProjectionConfig createConfigForDefaultDisplay() {
		return new Builder().setSourceEnabled(PROJECTION_SOURCE_DISPLAY, true).build();
	}

	public static MediaProjectionConfig createConfigForUserChoice() {
		return new Builder().build();
	}

	private static String captureRegionToString(int value) {
		switch (value) {
			case CAPTURE_REGION_USER_CHOICE:
				return "CAPTURE_REGION_USERS_CHOICE";
			case CAPTURE_REGION_FIXED_DISPLAY:
				return "CAPTURE_REGION_GIVEN_DISPLAY";
			default:
				return Integer.toHexString(value);
		}
	}

	@Override
	public String toString() {
		return "MediaProjectionConfig { "
				+ "displayToCapture = " + mDisplayToCapture + ", "
				+ "regionToCapture = " + captureRegionToString(mRegionToCapture)
				+ " }";
	}

	@DataClass.Generated.Member
	public int getDisplayToCapture() {
		return mDisplayToCapture;
	}

	@DataClass.Generated.Member
	public int getRegionToCapture() {
		return mRegionToCapture;
	}

	@Override
	@DataClass.Generated.Member
	public boolean equals(Object o) {

		if (this == o) return true;
		if (o == null || getClass() != o.getClass()) return false;
		@SuppressWarnings("unchecked")
		MediaProjectionConfig that = (MediaProjectionConfig) o;
		return true
				&& mDisplayToCapture == that.mDisplayToCapture
				&& sources == that.sources && initial == that.initial
				&& Objects.equals(hint, that.hint) && ownContent == that.ownContent;
	}

	@Override
	@DataClass.Generated.Member
	public int hashCode() {

		return Objects.hash(mDisplayToCapture, sources, initial, hint, ownContent);
	}

	@Override
	@DataClass.Generated.Member
	public void writeToParcel(android.os.Parcel dest, int flags) {

		dest.writeInt(mDisplayToCapture);
		dest.writeInt(sources);
		dest.writeString(hint);
		dest.writeInt(initial);
		dest.writeBoolean(ownContent);
	}

	@Override
	@DataClass.Generated.Member
	public int describeContents() { return 0; }

	@SuppressWarnings({"unchecked", "RedundantCast"})
	@DataClass.Generated.Member
	 MediaProjectionConfig(android.os.Parcel in) {

		int displayToCapture = in.readInt();
		int options = in.readInt();

		this.mDisplayToCapture = displayToCapture;
		AnnotationValidations.validate(
				android.annotation.IntRange.class, null, mDisplayToCapture,
				"from", DEFAULT_DISPLAY,
				"to", DEFAULT_DISPLAY);
		// Older ATL builds wrote only the display and capture region.
		if (options == CAPTURE_REGION_USER_CHOICE || options == CAPTURE_REGION_FIXED_DISPLAY) {
			sources = options == CAPTURE_REGION_USER_CHOICE ? DEFAULT_PROJECTION_SOURCES : PROJECTION_SOURCE_DISPLAY;
			initial = 0;
			hint = null;
			ownContent = false;
		} else {
			sources = options;
			hint = in.readString();
			initial = in.readInt();
			ownContent = in.readBoolean();
		}
		mRegionToCapture = sources == PROJECTION_SOURCE_DISPLAY ? CAPTURE_REGION_FIXED_DISPLAY : CAPTURE_REGION_USER_CHOICE;
	}

	@DataClass.Generated.Member
	public static final Parcelable.Creator<MediaProjectionConfig> CREATOR
			= new Parcelable.Creator<MediaProjectionConfig>() {
		@Override
		public MediaProjectionConfig[] newArray(int size) {
			return new MediaProjectionConfig[size];
		}

		@Override
		public MediaProjectionConfig createFromParcel(android.os.Parcel in) {
			return new MediaProjectionConfig(in);
		}
	};

	public int getInitiallySelectedSource() {
		return initial;
	}

	public int getProjectionSources() {
		return sources;
	}

	public CharSequence getRequesterHint() {
		return hint;
	}

	public boolean isOwnAppContentProvided() {
		return ownContent;
	}

	public boolean isSourceEnabled(int source) {
		return (sources & source) != 0;
	}

	public static final class Builder {
		private int initial;
		private int sources;
		private String hint;
		private boolean ownContent;

		public MediaProjectionConfig build() {
			return new MediaProjectionConfig(this);
		}

		public Builder setInitiallySelectedSource(int source) {
			if (Integer.bitCount(source) != 1 || (source & VALID_SOURCES) == 0)
				throw new IllegalArgumentException(Integer.toString(source));
			initial = source;
			return this;
		}

		public Builder setOwnAppContentProvided(Context context, boolean enabled) {
			Objects.requireNonNull(context);
			if (enabled) {
				Intent request = new Intent(AppContentProjectionService.SERVICE_INTERFACE).setPackage(context.getPackageName());
				ResolveInfo service = context.getPackageManager().resolveService(request, 0);
				if (service == null || service.serviceInfo == null || !service.serviceInfo.exported
				    || !"android.permission.MANAGE_MEDIA_PROJECTION".equals(service.serviceInfo.permission))
					throw new IllegalArgumentException(AppContentProjectionService.SERVICE_INTERFACE);
			}
			ownContent = enabled;
			return this;
		}

		public Builder setRequesterHint(String hint) {
			this.hint = hint;
			return this;
		}

		public Builder setSourceEnabled(int source, boolean enabled) {
			if ((source & VALID_SOURCES) == 0)
				throw new IllegalArgumentException(Integer.toString(source));
			sources = enabled ? sources | source : sources & ~source;
			return this;
		}
	}
}
