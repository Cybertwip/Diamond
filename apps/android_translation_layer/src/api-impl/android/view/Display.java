package android.view;

import android.atl.annotation.Export;
import android.graphics.Point;
import android.graphics.Rect;
import android.util.DisplayMetrics;

@Export
public final class Display {

	/* AOSP Display.DEFAULT_DISPLAY */
	public static final int DEFAULT_DISPLAY = 0;
	/* AOSP Display.INVALID_DISPLAY */
	public static final int INVALID_DISPLAY = -1;
	public static final int INVALID_DISPLAY_WIDTH = -1;
	public static final int INVALID_DISPLAY_HEIGHT = -1;
	public static final float INVALID_DISPLAY_REFRESH_RATE = 0f;

	public static volatile int window_width = 960;
	public static volatile int window_height = 540;

	public void getMetrics(DisplayMetrics outMetrics) {
		// ATL's logical display is the GTK window. Refill density and the
		// non-compatibility fields too when the caller reuses a metrics object.
		outMetrics.setToDefaults();
	}

	public void getRealMetrics(DisplayMetrics outMetrics) {
		getMetrics(outMetrics);
	}

	/* ATL has no display flags (no secure/private/presentation displays) */
	public int getFlags() {
		return 0;
	}

	public int getWidth() {
		return window_width;
	}

	public int getHeight() {
		return window_height;
	}

	public int getRawWidth() {
		return window_width; // what's the difference?
	}

	public int getRawHeight() {
		return window_height; // what's the difference?
	}

	public static final int STATE_UNKNOWN = 0;
	public static final int STATE_OFF = 1;
	public static final int STATE_ON = 2;

	/* ATL has the one display and it is always on and valid */
	public boolean isValid() {
		return true;
	}

	public int getState() {
		return STATE_ON;
	}

	/* AOSP: smallest/largest size the application can see after rotation; ATL does not rotate */
	public void getCurrentSizeRange(Point outSmallestSize, Point outLargestSize) {
		int smallest = Math.min(window_width, window_height);
		int largest = Math.max(window_width, window_height);
		outSmallestSize.x = smallest;
		outSmallestSize.y = smallest;
		outLargestSize.x = largest;
		outLargestSize.y = largest;
	}

	/* AOSP Display.getRotation(): the rotation of the display from its natural orientation, here the
	 * transform the compositor gives the monitor of the window (android_view_Display.c) */
	private static volatile int sRotation = 0 /*ROTATION_0*/;

	public int getRotation() {
		return sRotation;
	}

	/* the compositor turned the monitor: like LogicalDisplay's DisplayInfo change, the display listeners hear
	 * it (DisplayManagerGlobal.handleDisplayEvent(EVENT_DISPLAY_CHANGED)); the configuration follows the
	 * window, which the compositor resizes */
	@Export
	static void setRotation(int rotation) {
		if (rotation == sRotation)
			return;
		sRotation = rotation;
		android.hardware.display.DisplayManager.notifyDisplayChanged(DEFAULT_DISPLAY);
	}

	private static final int DEFAULT_MILLIHZ = 60000;
	private static volatile int sRefreshMilliHz = DEFAULT_MILLIHZ;

	/* Called by the GDK monitor tracker on initial configuration and changes. */
	static void setRefreshRate(int milliHz) {
		int rate = milliHz > 0 ? milliHz : DEFAULT_MILLIHZ;
		if (sRefreshMilliHz == rate)
			return;
		sRefreshMilliHz = rate;
		android.hardware.display.DisplayManager.notifyRefreshRateChanged(DEFAULT_DISPLAY);
	}

	static long frameIntervalNanos() {
		return 1_000_000_000_000L / sRefreshMilliHz;
	}

	public float getRefreshRate() {
		android.hardware.display.DisplayManager.registerForRefreshRateChanges();
		return sRefreshMilliHz / 1000f;
	}

	/* AOSP Display.getDeviceProductInfo(): DisplayInfo.deviceProductInfo, set only for a display whose EDID the
	 * display service read; the answer for a display without product information is null */
	public android.hardware.display.DeviceProductInfo getDeviceProductInfo() {
		return null;
	}

	/* AOSP Display.getName() returns DisplayInfo.name; the built-in display is named by
	 * LocalDisplayAdapter from R.string.display_manager_built_in_display_name */
	public String getName() {
		return "Built-in Screen";
	}

	/* AOSP Display.getShape(): DisplayInfo.displayShape, which is
	 * DisplayShape.createDefaultDisplayShape() for a device without a shape spec */
	public DisplayShape getShape() {
		return DisplayShape.createDefaultDisplayShape(getWidth(), getHeight(), false);
	}

	public long getAppVsyncOffsetNanos() {
		return 0; // what else would we return here?
	}

	/* AOSP 14 Display: the desktop display has no HDR capabilities (DisplayInfo.hdrCapabilities null),
	 * no HDR/SDR ratio and no rounded corners */
	public HdrCapabilities getHdrCapabilities() {
		return null;
	}

	public boolean isHdr() {
		HdrCapabilities hdrCapabilities = getHdrCapabilities();
		if (hdrCapabilities == null) {
			return false;
		}
		return !(hdrCapabilities.getSupportedHdrTypes().length == 0);
	}

	public float getHdrSdrRatio() {
		return 1.0f;
	}

	/* AOSP Display.isHdrSdrRatioAvailable(): DisplayInfo.hdrSdrRatio is NaN for a display without HDR */
	public boolean isHdrSdrRatioAvailable() {
		return false;
	}

	/* AOSP 16 Display.getHighestHdrSdrRatio(): 1 when isHdrSdrRatioAvailable() is false */
	public float getHighestHdrSdrRatio() {
		return 1.0f;
	}

	/* AOSP 16 Display.hasArrSupport(): DisplayInfo.hasArrSupport, false for a display without adaptive refresh
	 * rate (ATL's one mode) */
	public boolean hasArrSupport() {
		return false;
	}

	/* AOSP Display.getOrientation() (deprecated) */
	public int getOrientation() {
		return getRotation();
	}

	/* AOSP Display.getSupportedRefreshRates(): the rates of the modes of the default resolution; ATL has one mode */
	public float[] getSupportedRefreshRates() {
		return new float[] {getRefreshRate()};
	}

	/* AOSP Display.isWideColorGamut()/getPreferredWideGamutColorSpace(): ATL draws in sRGB, so the display has no
	 * wide colour gamut mode and the preferred wide gamut colour space is null */
	public boolean isWideColorGamut() {
		return false;
	}

	public android.graphics.ColorSpace getPreferredWideGamutColorSpace() {
		return null;
	}

	/* AOSP Display.isMinimalPostProcessingSupported(): DisplayInfo.minimalPostProcessingSupported, false unless the
	 * display (an HDMI sink with ALLM/game content type) says so */
	public boolean isMinimalPostProcessingSupported() {
		return false;
	}

	public void registerHdrSdrRatioChangedListener(java.util.concurrent.Executor executor, java.util.function.Consumer<Display> listener) {
		if (!isHdrSdrRatioAvailable()) {
			throw new IllegalStateException("HDR/SDR ratio changed not available");
		}
	}

	public void unregisterHdrSdrRatioChangedListener(java.util.function.Consumer<Display> listener) {
	}

	public RoundedCorner getRoundedCorner(int position) {
		return null;
	}

	/* AOSP Display.HdrCapabilities */
	public static final class HdrCapabilities implements android.os.Parcelable {
		public static final float INVALID_LUMINANCE = -1;
		public static final int HDR_TYPE_INVALID = -1;
		public static final int HDR_TYPE_DOLBY_VISION = 1;
		public static final int HDR_TYPE_HDR10 = 2;
		public static final int HDR_TYPE_HLG = 3;
		public static final int HDR_TYPE_HDR10_PLUS = 4;

		private int[] mSupportedHdrTypes = new int[0];
		private float mMaxLuminance = INVALID_LUMINANCE;
		private float mMaxAverageLuminance = INVALID_LUMINANCE;
		private float mMinLuminance = INVALID_LUMINANCE;

		public HdrCapabilities() {
		}

		public HdrCapabilities(int[] supportedHdrTypes, float maxLuminance, float maxAverageLuminance, float minLuminance) {
			mSupportedHdrTypes = supportedHdrTypes;
			java.util.Arrays.sort(mSupportedHdrTypes);
			mMaxLuminance = maxLuminance;
			mMaxAverageLuminance = maxAverageLuminance;
			mMinLuminance = minLuminance;
		}

		public int[] getSupportedHdrTypes() {
			return java.util.Arrays.copyOf(mSupportedHdrTypes, mSupportedHdrTypes.length);
		}

		public float getDesiredMaxLuminance() {
			return mMaxLuminance;
		}

		public float getDesiredMaxAverageLuminance() {
			return mMaxAverageLuminance;
		}

		public float getDesiredMinLuminance() {
			return mMinLuminance;
		}

		@Override
		public boolean equals(Object other) {
			if (this == other) {
				return true;
			}
			if (!(other instanceof HdrCapabilities)) {
				return false;
			}
			HdrCapabilities that = (HdrCapabilities)other;
			return java.util.Arrays.equals(mSupportedHdrTypes, that.mSupportedHdrTypes) && mMaxLuminance == that.mMaxLuminance
			    && mMaxAverageLuminance == that.mMaxAverageLuminance && mMinLuminance == that.mMinLuminance;
		}

		@Override
		public int hashCode() {
			int hash = 23;
			hash = hash * 17 + java.util.Arrays.hashCode(mSupportedHdrTypes);
			hash = hash * 17 + Float.floatToIntBits(mMaxLuminance);
			hash = hash * 17 + Float.floatToIntBits(mMaxAverageLuminance);
			hash = hash * 17 + Float.floatToIntBits(mMinLuminance);
			return hash;
		}

		public static final android.os.Parcelable.Creator<HdrCapabilities> CREATOR = new android.os.Parcelable.Creator<HdrCapabilities>() {
			@Override
			public HdrCapabilities createFromParcel(android.os.Parcel source) {
				return new HdrCapabilities(source);
			}

			@Override
			public HdrCapabilities[] newArray(int size) {
				return new HdrCapabilities[size];
			}
		};

		private HdrCapabilities(android.os.Parcel source) {
			int types = source.readInt();
			mSupportedHdrTypes = new int[types];
			for (int i = 0; i < types; ++i) {
				mSupportedHdrTypes[i] = source.readInt();
			}
			mMaxLuminance = source.readFloat();
			mMaxAverageLuminance = source.readFloat();
			mMinLuminance = source.readFloat();
		}

		@Override
		public int describeContents() {
			return 0;
		}

		@Override
		public void writeToParcel(android.os.Parcel dest, int flags) {
			dest.writeInt(mSupportedHdrTypes.length);
			for (int i = 0; i < mSupportedHdrTypes.length; ++i) {
				dest.writeInt(mSupportedHdrTypes[i]);
			}
			dest.writeFloat(mMaxLuminance);
			dest.writeFloat(mMaxAverageLuminance);
			dest.writeFloat(mMinLuminance);
		}
	}

	/* AOSP 14: deprecated, always RGBA_8888 */
	public int getPixelFormat() {
		return android.graphics.PixelFormat.RGBA_8888;
	}

	public int getDisplayId() {
		return 0;
	}

	public long getPresentationDeadlineNanos() {
		// ATL presents through GTK with no separate composition offset.
		return frameIntervalNanos();
	}

	public void getSize(Point size) {
		size.set(getWidth(), getHeight());
	}

	public void getRealSize(Point size) {
		getSize(size);
	}

	public void getRectSize(Rect rect) {
		rect.set(0, 0, getWidth(), getHeight());
	}

	public DisplayCutout getCutout() {
		return DisplayCutout.NO_CUTOUT;
	}

	public Display.Mode getMode() {
		return new Mode(1, window_width, window_height, sRefreshMilliHz / 1000f);
	}

	public static final class Mode implements android.os.Parcelable {

		/* Retained modes, including ones sent through a Parcel, are snapshots. */
		public static final int INVALID_MODE_ID = -1;
		private final int mModeId;
		private final int mParentModeId;
		private final int mFlags;
		private final int mWidth;
		private final int mHeight;
		private final float mPeakRefreshRate;
		private final float mVsyncRate;
		private final float[] mAlternativeRefreshRates;
		private final int[] mSupportedHdrTypes;

		public Mode(int width, int height, float refreshRate) {
			this(INVALID_MODE_ID, width, height, refreshRate);
		}

		public Mode(int modeId, int width, int height, float refreshRate) {
			this(modeId, width, height, refreshRate, new float[0], new int[0]);
		}

		public Mode(int modeId, int width, int height, float refreshRate,
		            float[] alternativeRefreshRates, int[] supportedHdrTypes) {
			this(modeId, width, height, refreshRate, refreshRate, alternativeRefreshRates, supportedHdrTypes);
		}

		public Mode(int modeId, int width, int height, float refreshRate, float vsyncRate,
		            float[] alternativeRefreshRates, int[] supportedHdrTypes) {
			this(modeId, INVALID_MODE_ID, 0, width, height, refreshRate, vsyncRate, alternativeRefreshRates, supportedHdrTypes);
		}

		private Mode(int modeId, int parentModeId, int flags, int width, int height, float refreshRate, float vsyncRate,
		             float[] alternativeRefreshRates, int[] supportedHdrTypes) {
			mModeId = modeId;
			mParentModeId = parentModeId;
			mFlags = flags;
			mWidth = width;
			mHeight = height;
			mPeakRefreshRate = refreshRate;
			mVsyncRate = vsyncRate;
			mAlternativeRefreshRates = java.util.Arrays.copyOf(alternativeRefreshRates, alternativeRefreshRates.length);
			java.util.Arrays.sort(mAlternativeRefreshRates);
			mSupportedHdrTypes = java.util.Arrays.copyOf(supportedHdrTypes, supportedHdrTypes.length);
			java.util.Arrays.sort(mSupportedHdrTypes);
		}

		private Mode(android.os.Parcel in) {
			this(in.readInt(), in.readInt(), in.readInt(), in.readInt(), in.readInt(), in.readFloat(), in.readFloat(),
			     in.createFloatArray(), in.createIntArray());
		}

		@Override
		public int describeContents() {
			return 0;
		}

		/* AOSP Display.Mode.writeToParcel() */
		@Override
		public void writeToParcel(android.os.Parcel out, int parcelableFlags) {
			out.writeInt(getModeId());
			out.writeInt(mParentModeId);
			out.writeInt(mFlags);
			out.writeInt(getPhysicalWidth());
			out.writeInt(getPhysicalHeight());
			out.writeFloat(getRefreshRate());
			out.writeFloat(mVsyncRate);
			out.writeFloatArray(mAlternativeRefreshRates);
			out.writeIntArray(mSupportedHdrTypes);
		}

		public static final android.os.Parcelable.Creator<Mode> CREATOR = new android.os.Parcelable.Creator<Mode>() {
			@Override
			public Mode createFromParcel(android.os.Parcel in) {
				return new Mode(in);
			}

			@Override
			public Mode[] newArray(int size) {
				return new Mode[size];
			}
		};

		/* AOSP Display.Mode.getModeId(); ATL has a single valid mode (AOSP INVALID_MODE_ID is -1) */
		public int getModeId() {
			return mModeId;
		}

		/* AOSP Display.Mode.getRefreshRate(); the same rate Display.getRefreshRate() reports */
		public float getRefreshRate() {
			return mPeakRefreshRate;
		}

		public float getVsyncRate() {
			return mVsyncRate;
		}

		public int getPhysicalWidth() {
			return mWidth;
		}

		public int getPhysicalHeight() {
			return mHeight;
		}

		/* AOSP Display.Mode.getAlternativeRefreshRates(): the other rates of the same resolution; ATL has one mode */
		public float[] getAlternativeRefreshRates() {
			return mAlternativeRefreshRates.clone();
		}

		/* AOSP 16 Display.Mode.getSupportedHdrTypes(): a copy of mSupportedHdrTypes; ATL's display has no
		 * HDR (getHdrCapabilities() is null, isHdr() false), so the mode supports none */
		public int[] getSupportedHdrTypes() {
			return mSupportedHdrTypes.clone();
		}

		public boolean matches(int width, int height, float refreshRate) {
			return mWidth == width && mHeight == height && Float.compare(mPeakRefreshRate, refreshRate) == 0;
		}

		public boolean isResolutionSet() {
			return mWidth != INVALID_DISPLAY_WIDTH && mHeight != INVALID_DISPLAY_HEIGHT;
		}

		public boolean isRefreshRateSet() {
			return mPeakRefreshRate != INVALID_DISPLAY_REFRESH_RATE;
		}

		@Override
		public boolean equals(Object obj) {
			if (this == obj) return true;
			if (!(obj instanceof Mode)) return false;
			Mode other = (Mode) obj;
			return mModeId == other.mModeId && matches(other.mWidth, other.mHeight, other.mPeakRefreshRate)
					&& java.util.Arrays.equals(mAlternativeRefreshRates, other.mAlternativeRefreshRates)
					&& java.util.Arrays.equals(mSupportedHdrTypes, other.mSupportedHdrTypes);
		}

		@Override
		public int hashCode() {
			int hash = 17 + mModeId;
			hash = 17 * hash + mWidth;
			hash = 17 * hash + mHeight;
			hash = 17 * hash + Float.floatToIntBits(mPeakRefreshRate);
			hash = 17 * hash + java.util.Arrays.hashCode(mAlternativeRefreshRates);
			return 17 * hash + java.util.Arrays.hashCode(mSupportedHdrTypes);
		}
	}

	public Mode[] getSupportedModes() {
		return new Mode[] {getMode()};
	}
}
