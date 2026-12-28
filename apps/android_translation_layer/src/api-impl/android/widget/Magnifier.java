package android.widget;

import android.graphics.Point;
import android.graphics.Rect;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.PixelCopy;
import android.view.SurfaceView;
import android.view.View;
import java.util.Objects;

/**
 * android-14 frameworks/base core/java/android/widget/Magnifier.java: parameters, Builder defaults
 * (core/res/res/values/dimens.xml default_magnifier_*) and argument checks as in AOSP.
 * ATL uses PixelCopy and a non-interactive PopupWindow. SurfaceView content requires
 * a readable backing surface, so copy failures dismiss the popup.
 */
public final class Magnifier {

	public static final int SOURCE_BOUND_MAX_IN_SURFACE = 0;
	public static final int SOURCE_BOUND_MAX_VISIBLE = 1;

	private final View mView;
	private final int mWindowWidth;
	private final int mWindowHeight;
	private float mZoom;
	private int mSourceWidth;
	private int mSourceHeight;
	private final float mWindowElevation;
	private final float mWindowCornerRadius;
	private final Drawable mOverlay;
	private final int mDefaultHorizontalSourceToMagnifierOffset;
	private final int mDefaultVerticalSourceToMagnifierOffset;
	private final boolean mClippingEnabled;
	private final int mLeftContentBound, mTopContentBound, mRightContentBound, mBottomContentBound;
	private PopupWindow mWindow;
	private ImageView mImage;
	private Point mPosition, mSourcePosition;
	private float mSourceX, mSourceY, mCenterX, mCenterY;
	private int mRequestId;

	@Deprecated
	public Magnifier(View view) {
		this(createBuilderWithOldMagnifierDefaults(view));
	}

	/* AOSP createBuilderWithOldMagnifierDefaults(): Widget.Magnifier (core/res/res/values/styles.xml) has the
	 * Builder's sizes, zoom and offsets, overlay #0EFFFFFF, top/bottom bound MAX_IN_SURFACE; the corner radius
	 * (AOSP: the theme's dialogCornerRadius) stays at the Builder default */
	static Builder createBuilderWithOldMagnifierDefaults(final View view) {
		final Builder params = new Builder(view);
		params.mOverlay = new ColorDrawable(0x0EFFFFFF);
		params.mTopContentBound = SOURCE_BOUND_MAX_IN_SURFACE;
		params.mBottomContentBound = SOURCE_BOUND_MAX_IN_SURFACE;
		return params;
	}

	private Magnifier(Builder params) {
		mView = params.mView;
		mWindowWidth = params.mWidth;
		mWindowHeight = params.mHeight;
		mZoom = params.mZoom;
		mSourceWidth = Math.round(mWindowWidth / mZoom);
		mSourceHeight = Math.round(mWindowHeight / mZoom);
		mWindowElevation = params.mElevation;
		mWindowCornerRadius = params.mCornerRadius;
		mOverlay = params.mOverlay;
		mDefaultHorizontalSourceToMagnifierOffset = params.mHorizontalDefaultSourceToMagnifierOffset;
		mDefaultVerticalSourceToMagnifierOffset = params.mVerticalDefaultSourceToMagnifierOffset;
		mClippingEnabled = params.mClippingEnabled;
		mLeftContentBound = params.mLeftContentBound;
		mTopContentBound = params.mTopContentBound;
		mRightContentBound = params.mRightContentBound;
		mBottomContentBound = params.mBottomContentBound;
	}

	public void show(float sourceCenterX, float sourceCenterY) {
		show(sourceCenterX, sourceCenterY,
		     sourceCenterX + mDefaultHorizontalSourceToMagnifierOffset,
		     sourceCenterY + mDefaultVerticalSourceToMagnifierOffset);
	}

	public void show(float sourceCenterX, float sourceCenterY, float magnifierCenterX, float magnifierCenterY) {
		View root = mView.getRootView();
		boolean surface = mView instanceof SurfaceView;
		int width = surface ? mView.getWidth() : root.getWidth();
		int height = surface ? mView.getHeight() : root.getHeight();
		Rect visible = new Rect();
		if (!mView.isAttachedToWindow() || !mView.getGlobalVisibleRect(visible)
				|| mSourceWidth <= 0 || mSourceHeight <= 0 || width < mSourceWidth || height < mSourceHeight
				|| (surface && !((SurfaceView)mView).getHolder().getSurface().isValid())) {
			dismiss();
			return;
		}
		int[] location = new int[2];
		mView.getLocationInWindow(location);
		if (surface)
			visible.offset(-location[0], -location[1]);
		int left = sourceStart(Math.round(sourceCenterX) + (surface ? 0 : location[0]), mSourceWidth, width,
				mLeftContentBound == SOURCE_BOUND_MAX_VISIBLE ? visible.left : 0,
				mRightContentBound == SOURCE_BOUND_MAX_VISIBLE ? visible.right : width);
		int top = sourceStart(Math.round(sourceCenterY) + (surface ? 0 : location[1]), mSourceHeight, height,
				mTopContentBound == SOURCE_BOUND_MAX_VISIBLE ? visible.top : 0,
				mBottomContentBound == SOURCE_BOUND_MAX_VISIBLE ? visible.bottom : height);
		Point position = new Point(location[0] + Math.round(magnifierCenterX) - mWindowWidth / 2,
				location[1] + Math.round(magnifierCenterY) - mWindowHeight / 2);
		if (mClippingEnabled) {
			position.x = Math.max(0, Math.min(position.x, root.getWidth() - mWindowWidth));
			position.y = Math.max(0, Math.min(position.y, root.getHeight() - mWindowHeight));
		}
		mSourceX = sourceCenterX;
		mSourceY = sourceCenterY;
		mCenterX = magnifierCenterX;
		mCenterY = magnifierCenterY;
		int requestId = ++mRequestId;
		PixelCopy.Request.Builder copy = surface ? PixelCopy.Request.Builder.ofSurface((SurfaceView)mView)
				: PixelCopy.Request.Builder.ofWindow(mView);
		Rect source = new Rect(left, top, left + mSourceWidth, top + mSourceHeight);
		PixelCopy.request(copy.setSourceRect(source).build(), Runnable::run, result -> {
			if (requestId != mRequestId)
				return;
			if (result.getStatus() != PixelCopy.SUCCESS || !mView.isAttachedToWindow()) {
				dismiss();
				return;
			}
			if (mWindow == null) {
				mImage = new ImageView(mView.getContext());
				mImage.setScaleType(ImageView.ScaleType.FIT_XY);
				mImage.setForeground(mOverlay);
				mImage.setElevation(mWindowElevation);
				mImage.setOutlineProvider(new RemoteViews.RemoteViewOutlineProvider(mWindowCornerRadius));
				mImage.setClipToOutline(true);
				mWindow = new PopupWindow(mImage, mWindowWidth, mWindowHeight, false);
				mWindow.setTouchable(false);
				mWindow.setTouchModal(false);
				mWindow.setInputMethodMode(PopupWindow.INPUT_METHOD_NOT_NEEDED);
				mWindow.setClippingEnabled(mClippingEnabled);
				mWindow.setAnimationStyle(0);
			}
			mImage.setImageBitmap(result.getBitmap());
			mSourcePosition = new Point(left, top);
			mPosition = position;
			if (mWindow.isShowing())
				mWindow.update(position.x, position.y, -1, -1);
			else
				mWindow.showAtLocation(mView, Gravity.TOP | Gravity.LEFT, position.x, position.y);
		});
	}

	// A visible region narrower than the requested crop can expand up to the surface edge.
	static int sourceStart(int center, int size, int extent, int low, int high) {
		low = Math.min(Math.max(0, low), extent - size);
		high = Math.max(Math.min(extent, high), low + size);
		return Math.max(low, Math.min(center - size / 2, high - size));
	}

	public void dismiss() {
		mRequestId++;
		if (mWindow != null) {
			mWindow.dismiss();
			mWindow = null;
			mImage = null;
			mPosition = mSourcePosition = null;
		}
	}

	public void update() {
		if (mWindow != null)
			show(mSourceX, mSourceY, mCenterX, mCenterY);
	}

	public int getWidth() {
		return mWindowWidth;
	}

	public int getHeight() {
		return mWindowHeight;
	}

	public int getSourceWidth() {
		return mSourceWidth;
	}

	public int getSourceHeight() {
		return mSourceHeight;
	}

	public void setZoom(float zoom) {
		checkArgumentPositive(zoom, "Zoom should be positive");
		mZoom = zoom;
		mSourceWidth = Math.round(mWindowWidth / mZoom);
		mSourceHeight = Math.round(mWindowHeight / mZoom);
	}

	public float getZoom() {
		return mZoom;
	}

	public float getElevation() {
		return mWindowElevation;
	}

	public float getCornerRadius() {
		return mWindowCornerRadius;
	}

	public int getDefaultHorizontalSourceToMagnifierOffset() {
		return mDefaultHorizontalSourceToMagnifierOffset;
	}

	public int getDefaultVerticalSourceToMagnifierOffset() {
		return mDefaultVerticalSourceToMagnifierOffset;
	}

	public Drawable getOverlay() {
		return mOverlay;
	}

	public boolean isClippingEnabled() {
		return mClippingEnabled;
	}

	/** AOSP: null while the magnifier has no window */
	public Point getPosition() {
		return mPosition == null ? null : new Point(mPosition);
	}

	/** AOSP: null while the magnifier has no window */
	public Point getSourcePosition() {
		return mSourcePosition == null ? null : new Point(mSourcePosition);
	}

	private static void checkArgumentPositive(float value, String message) {
		if (value <= 0)
			throw new IllegalArgumentException(message);
	}

	private static void checkArgumentNonNegative(float value, String message) {
		if (value < 0)
			throw new IllegalArgumentException(message);
	}

	/** AOSP Magnifier.Builder */
	public static final class Builder {
		private View mView;
		private int mWidth;
		private int mHeight;
		private float mZoom;
		private float mElevation;
		private float mCornerRadius;
		private Drawable mOverlay;
		private int mHorizontalDefaultSourceToMagnifierOffset;
		private int mVerticalDefaultSourceToMagnifierOffset;
		private boolean mClippingEnabled;
		private int mLeftContentBound;
		private int mTopContentBound;
		private int mRightContentBound;
		private int mBottomContentBound;

		public Builder(View view) {
			mView = Objects.requireNonNull(view);
			applyDefaults();
		}

		/* AOSP applyDefaults(); values of core/res/res/values/dimens.xml and colors.xml */
		private void applyDefaults() {
			android.util.DisplayMetrics dm = mView.getContext().getResources().getDisplayMetrics();
			mWidth = dpPixelSize(100, dm);
			mHeight = dpPixelSize(48, dm);
			mElevation = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, 4, dm);
			mCornerRadius = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, 2, dm);
			mZoom = 1.25f;
			mHorizontalDefaultSourceToMagnifierOffset = 0;
			mVerticalDefaultSourceToMagnifierOffset = dpPixelSize(-42, dm);
			mOverlay = new ColorDrawable(0x00FFFFFF);
			mClippingEnabled = true;
			mLeftContentBound = SOURCE_BOUND_MAX_VISIBLE;
			mTopContentBound = SOURCE_BOUND_MAX_VISIBLE;
			mRightContentBound = SOURCE_BOUND_MAX_VISIBLE;
			mBottomContentBound = SOURCE_BOUND_MAX_VISIBLE;
		}

		/* Resources.getDimensionPixelSize() rounding */
		private static int dpPixelSize(float dp, android.util.DisplayMetrics dm) {
			float f = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, dp, dm);
			int res = (int)((f >= 0) ? (f + 0.5f) : (f - 0.5f));
			return res != 0 ? res : (dp > 0 ? 1 : (dp < 0 ? -1 : 0));
		}

		public Builder setSize(int width, int height) {
			checkArgumentPositive(width, "Width should be positive");
			checkArgumentPositive(height, "Height should be positive");
			mWidth = width;
			mHeight = height;
			return this;
		}

		public Builder setInitialZoom(float zoom) {
			checkArgumentPositive(zoom, "Zoom should be positive");
			mZoom = zoom;
			return this;
		}

		public Builder setElevation(float elevation) {
			checkArgumentNonNegative(elevation, "Elevation should be non-negative");
			mElevation = elevation;
			return this;
		}

		public Builder setCornerRadius(float cornerRadius) {
			checkArgumentNonNegative(cornerRadius, "Corner radius should be non-negative");
			mCornerRadius = cornerRadius;
			return this;
		}

		public Builder setOverlay(Drawable overlay) {
			mOverlay = overlay;
			return this;
		}

		public Builder setDefaultSourceToMagnifierOffset(int horizontalOffset, int verticalOffset) {
			mHorizontalDefaultSourceToMagnifierOffset = horizontalOffset;
			mVerticalDefaultSourceToMagnifierOffset = verticalOffset;
			return this;
		}

		public Builder setClippingEnabled(boolean clip) {
			mClippingEnabled = clip;
			return this;
		}

		public Builder setSourceBounds(int left, int top, int right, int bottom) {
			mLeftContentBound = left;
			mTopContentBound = top;
			mRightContentBound = right;
			mBottomContentBound = bottom;
			return this;
		}

		public Magnifier build() {
			return new Magnifier(this);
		}
	}
}
