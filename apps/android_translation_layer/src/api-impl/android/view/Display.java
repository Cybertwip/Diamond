package android.view;

import android.atl.annotation.Export;
import android.graphics.Point;
import android.graphics.Rect;
import android.util.DisplayMetrics;
import android.graphics.ColorSpace;
import android.hardware.display.DeviceProductInfo;
import android.os.DiamondState;
import java.util.IdentityHashMap;
import java.util.concurrent.Executor;
import java.util.function.Consumer;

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
	public static final int FLAG_ROUND = 1 << 4;

	// Metadata belongs to the output, not to each of the app's Display handles.
	// GDK currently supplies only geometry, rotation and timing. Unknown optional
	// capabilities stay absent until furnished by an output.
	static final class Output {
		final int id;
		final WindowInsets insets;
		final DeviceProductInfo product;
		final HdrCapabilities hdr;
		final ColorSpace colorSpace;
		final long vsyncOffset;
		final boolean adaptiveRefresh;
		final boolean minimalPostProcessing;
		volatile float ratio = Float.NaN;
		volatile float highestRatio = Float.NaN;
		volatile Mode mode;
		private IdentityHashMap<Consumer<Display>, Registration> listeners;

		Output(int id, WindowInsets insets, DeviceProductInfo product, HdrCapabilities hdr,
				ColorSpace colorSpace, long vsyncOffset, boolean adaptiveRefresh, boolean minimalPostProcessing) {
			this.id = id;
			this.insets = insets;
			this.product = product;
			this.hdr = hdr;
			this.colorSpace = colorSpace;
			this.vsyncOffset = vsyncOffset;
			this.adaptiveRefresh = adaptiveRefresh;
			this.minimalPostProcessing = minimalPostProcessing;
		}

		void updateHdrRatio(float value, float peak) {
			Registration[] snapshot;
			synchronized (this) {
				if (hdr == null || hdr.mSupportedHdrTypes.length == 0 || !Float.isFinite(value) || value < 1)
					value = Float.NaN;
				highestRatio = Float.isFinite(peak) ? Math.max(value, peak) : value;
				if (Float.compare(value, ratio) == 0) return;
				ratio = value;
				if (listeners == null) return;
				snapshot = listeners.values().toArray(new Registration[listeners.size()]);
			}
			for (Registration registration : snapshot)
				registration.executor.execute(registration);
		}
	}

	private static final class Registration implements Runnable {
		final Executor executor;
		final Consumer<Display> listener;
		final Display display;
		volatile boolean removed;
		Registration(Executor executor, Consumer<Display> listener, Display display) {
			this.executor = java.util.Objects.requireNonNull(executor);
			this.listener = java.util.Objects.requireNonNull(listener);
			this.display = display;
		}
		@Override public void run() {
			if (!removed) listener.accept(display);
		}
	}

	private static final Output DEFAULT_OUTPUT = new Output(DEFAULT_DISPLAY, null, null, null, null, 0, false, false);
	static final Display DEFAULT = new Display();
	private final Output output;

	public Display() { this(DEFAULT_OUTPUT); }

	Display(Output output) { this.output = output; }

	public void getMetrics(DisplayMetrics outMetrics) {
		// ATL's logical display is the GTK window. Refill density and the
		// non-compatibility fields too when the caller reuses a metrics object.
		outMetrics.setToDefaults();
	}

	public void getRealMetrics(DisplayMetrics outMetrics) {
		getMetrics(outMetrics);
	}

	public int getFlags() {
		return output.insets != null && output.insets.isRound() ? FLAG_ROUND : 0;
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

	public boolean isValid() {
		return getDisplayId() != INVALID_DISPLAY && window_width > 0 && window_height > 0;
	}

	// Poll the dashboard at most once per frame across all Display handles.
	private static volatile long sStateReadNanos;
	private static int sState;

	public int getState() {
		if (!isValid()) return STATE_UNKNOWN;
		long now = System.nanoTime();
		long previous = sStateReadNanos;
		if (previous == 0 || now - previous >= frameIntervalNanos()) {
			sState = DiamondState.read().interactive() ? STATE_ON : STATE_OFF;
			sStateReadNanos = now;
		}
		return sState;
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
	public DeviceProductInfo getDeviceProductInfo() {
		return output.product;
	}

	/* AOSP Display.getName() returns DisplayInfo.name; the built-in display is named by
	 * LocalDisplayAdapter from R.string.display_manager_built_in_display_name */
	public String getName() {
		if (output.product != null && output.product.getName() != null && !output.product.getName().isEmpty())
			return output.product.getName();
		return android.content.res.Resources.getSystem().getString(
				com.android.internal.R.string.display_manager_built_in_display_name);
	}

	/* AOSP Display.getShape(): DisplayInfo.displayShape, which is
	 * DisplayShape.createDefaultDisplayShape() for a device without a shape spec */
	public DisplayShape getShape() {
		if (output.insets != null && output.insets.getDisplayShape() != null)
			return output.insets.getDisplayShape();
		return DisplayShape.createDefaultDisplayShape(getWidth(), getHeight(), (getFlags() & FLAG_ROUND) != 0);
	}

	public long getAppVsyncOffsetNanos() {
		return output.vsyncOffset;
	}

	public HdrCapabilities getHdrCapabilities() {
		return output.hdr;
	}

	public boolean isHdr() {
		return output.hdr != null && output.hdr.mSupportedHdrTypes.length > 0;
	}

	public float getHdrSdrRatio() {
		float ratio = output.ratio;
		return Float.isNaN(ratio) ? 1.0f : ratio;
	}

	public boolean isHdrSdrRatioAvailable() {
		return !Float.isNaN(output.ratio);
	}

	public float getHighestHdrSdrRatio() {
		float highest = output.highestRatio;
		return Float.isNaN(highest) ? 1.0f : highest;
	}

	public boolean hasArrSupport() {
		return output.adaptiveRefresh;
	}

	/* AOSP Display.getOrientation() (deprecated) */
	public int getOrientation() {
		return getRotation();
	}

	/* AOSP Display.getSupportedRefreshRates(): the rates of the modes of the default resolution; ATL has one mode */
	public float[] getSupportedRefreshRates() {
		return new float[] {getRefreshRate()};
	}

	public boolean isWideColorGamut() {
		return output.colorSpace != null && output.colorSpace.isWideGamut();
	}

	public ColorSpace getPreferredWideGamutColorSpace() {
		return isWideColorGamut() ? output.colorSpace : null;
	}

	public boolean isMinimalPostProcessingSupported() {
		return output.minimalPostProcessing;
	}

	public void registerHdrSdrRatioChangedListener(Executor executor, Consumer<Display> listener) {
		synchronized (output) {
			if (!isHdrSdrRatioAvailable())
				throw new IllegalStateException("HDR/SDR ratio changed not available");
			if (output.listeners == null) output.listeners = new IdentityHashMap<>();
			if (!output.listeners.containsKey(listener))
				output.listeners.put(listener, new Registration(executor, listener, this));
		}
	}

	public void unregisterHdrSdrRatioChangedListener(Consumer<Display> listener) {
		synchronized (output) {
			if (output.listeners == null) return;
			Registration registration = output.listeners.remove(listener);
			if (registration != null) registration.removed = true;
			if (output.listeners.isEmpty()) output.listeners = null;
		}
	}

	public RoundedCorner getRoundedCorner(int position) {
		return output.insets == null ? null : output.insets.getRoundedCorner(position);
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
			mSupportedHdrTypes = supportedHdrTypes.clone();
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
		return output.id;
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
		return output.insets == null ? null : output.insets.getDisplayCutout();
	}

	public Display.Mode getMode() {
		// Mode is immutable. Reuse a snapshot until GDK changes the geometry or rate.
		int width = window_width, height = window_height;
		float rate = sRefreshMilliHz / 1000f;
		Mode mode = output.mode;
		if (mode == null || !mode.matches(width, height, rate)) {
			mode = new Mode(1, width, height, rate, new float[0],
					output.hdr == null ? new int[0] : output.hdr.mSupportedHdrTypes);
			output.mode = mode;
		}
		return mode;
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
