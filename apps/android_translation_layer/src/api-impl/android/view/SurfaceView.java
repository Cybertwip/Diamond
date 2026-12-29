package android.view;

import android.atl.GskCanvas;
import android.atl.annotation.Export;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.util.AttributeSet;
import java.util.ArrayList;

public class SurfaceView extends View {

	final ArrayList<SurfaceHolder.Callback> mCallbacks = new ArrayList<SurfaceHolder.Callback>();

	public SurfaceView(Context context) {
		this(context, null);
	}

	public SurfaceView(Context context, AttributeSet attrs) {
		this(context, attrs, 0);
	}

	public SurfaceView(Context context, AttributeSet attrs, int defStyleAttr) {
		this(context, attrs, defStyleAttr, 0);
	}

	public SurfaceView(Context context, AttributeSet attrs, int defStyleAttr, int defStyleRes) {
		this(context, attrs, defStyleAttr, defStyleRes, false);
	}

	/** @hide AOSP: disableBackgroundLayer only controls the background layer of the window compositor, which ATL does not have */
	public SurfaceView(Context context, AttributeSet attrs, int defStyleAttr, int defStyleRes, boolean disableBackgroundLayer) {
		super(context, attrs, defStyleAttr, defStyleRes);
		setWillNotDraw(true);

		gtk(() -> mSurface.widget = widget); // the SurfaceViewWidget is made on the main thread
		mSurface.atl_format = mRequestedFormat;
		mSurface.atlView = this;
	}

	@Export
	private void surfaceChanged(int format, int width, int height) {
		if (!mSurfaceCreated) return;
		if (fixedWidth > 0) { width = fixedWidth; height = fixedHeight; }
		if (width == reportedWidth && height == reportedHeight && reportedFormat == mRequestedFormat) return;
		reportedWidth = width;
		reportedHeight = height;
		reportedFormat = mRequestedFormat;
		for (SurfaceHolder.Callback c : getSurfaceCallbacks()) {
			c.surfaceChanged(mSurfaceHolder, mRequestedFormat, width, height);
		}
	}

	/* AOSP: a copy, a callback may add or remove callbacks (SurfaceHolder.removeCallback() in surfaceDestroyed()) */
	private SurfaceHolder.Callback[] getSurfaceCallbacks() {
		SurfaceHolder.Callback[] callbacks;
		synchronized (mCallbacks) {
			callbacks = new SurfaceHolder.Callback[mCallbacks.size()];
			mCallbacks.toArray(callbacks);
		}
		return callbacks;
	}

	private boolean mSurfaceCreated, creating;
	private int fixedWidth, fixedHeight, reportedWidth, reportedHeight, reportedFormat;

	@Override protected void onMeasure(int widthSpec, int heightSpec) {
		if (fixedWidth > 0) setMeasuredDimension(resolveSize(fixedWidth, widthSpec), resolveSize(fixedHeight, heightSpec));
		else super.onMeasure(widthSpec, heightSpec);
	}

	private void setBufferSize(int width, int height) {
		if (fixedWidth == width && fixedHeight == height) return;
		fixedWidth = width;
		fixedHeight = height;
		requestLayout();
		gtk(() -> {
			nativeSetBufferSize(widget, fixedWidth, fixedHeight);
			if (mSurfaceCreated && !creating) surfaceChanged(mRequestedFormat, getWidth(), getHeight());
		});
	}

	static native void nativeUpdateLayer(long widget, long parent, float x, float y, int width, int height,
			int z, float opacity);

	private static native void nativeSetBufferSize(long widget, int width, int height);

	int bufferWidth() { return fixedWidth > 0 ? fixedWidth : getWidth(); }
	int bufferHeight() { return fixedHeight > 0 ? fixedHeight : getHeight(); }

	GskCanvas beginFrame() {
		GskCanvas canvas = new GskCanvas(native_createSnapshot());
		canvas.width = bufferWidth();
		canvas.height = bufferHeight();
		return canvas;
	}

	/* called when the widget is realized, or when the window is visible again (onWindowVisibilityChanged) */
	@Export
	private void surfaceCreated() {
		if (mSurfaceCreated)
			return;
		mSurfaceCreated = true;
		mSurface.widget = widget;
		mSurface.atlView = this;
		reportedWidth = reportedHeight = -1;
		creating = true;
		try {
			for (SurfaceHolder.Callback c : getSurfaceCallbacks()) c.surfaceCreated(mSurfaceHolder);
		} finally {
			creating = false;
		}
	}

	/* AOSP SurfaceView: surfaceDestroyed() before the surface goes away (the view leaves the window or is hidden);
	 * a later surfaceCreated() follows only after it */
	@Export
	private void surfaceDestroyed() {
		if (!mSurfaceCreated)
			return;
		mSurfaceCreated = false;
		for (SurfaceHolder.Callback c : getSurfaceCallbacks()) {
			c.surfaceDestroyed(mSurfaceHolder);
		}
	}

	/* AOSP SurfaceView.onWindowVisibilityChanged(): the surface exists only while the window is visible; when its
	 * activity stops the surface is destroyed, when it starts again a new one is created */
	@Override
	protected void onWindowVisibilityChanged(int visibility) {
		super.onWindowVisibilityChanged(visibility);
		if (visibility != VISIBLE) {
			if (mRequestedSurfaceLifecycleStrategy != SURFACE_LIFECYCLE_FOLLOWS_ATTACHMENT)
				surfaceDestroyed();
		} else if (!mSurfaceCreated && getWidth() > 0 && getHeight() > 0) {
			surfaceCreated();
			surfaceChanged(mRequestedFormat, getWidth(), getHeight());
		}
	}

	@Override
	protected native long native_constructor(Context context, AttributeSet attrs);

	protected static native long native_createSnapshot();
	protected static native void native_postSnapshot(long surfaceView, long snapshot);
	/* for an EGL window on this view's surface in another process (Surface.Endpoint): the socket for its buffers */
	static native int native_connectRemote(long surfaceView);
	/* the same for a SurfaceTexture: its frames are queued to it (SurfaceTexture.queueBuffer()) */
	static native int native_connectRemoteTexture(android.graphics.SurfaceTexture surfaceTexture);
	/** @hide SurfaceTexture.setDefaultBufferSize(): tells the producers of the SurfaceTexture the new size */
	public static native void native_resizeRemoteTexture(android.graphics.SurfaceTexture surfaceTexture, int width, int height);

	public SurfaceHolder getHolder() {
		return mSurfaceHolder;
	}

	private volatile SurfaceControl mSurfaceControl;

	SurfaceControl frameControl() { return mSurfaceControl; }

	/* AOSP SurfaceView.getSurfaceControl() (API 29): the layer of this view's surface */
	public SurfaceControl getSurfaceControl() {
		if (mSurfaceControl == null)
			mSurfaceControl = new SurfaceControl(this, null, "SurfaceView");
		return mSurfaceControl;
	}

	final Surface mSurface = new Surface();
	/* AOSP SurfaceView: RGB_565 until SurfaceHolder.setFormat() */
	int mRequestedFormat = PixelFormat.RGB_565;

	private final SurfaceHolder mSurfaceHolder = new SurfaceHolder() {
		@Override
		public boolean isCreating() {
			return creating;
		}

		@Override
		public void addCallback(Callback callback) {
			synchronized (mCallbacks) {
				if (mCallbacks.contains(callback) == false) {
					mCallbacks.add(callback);
				}
			}
		}

		@Override
		public void removeCallback(Callback callback) {
			synchronized (mCallbacks) {
				mCallbacks.remove(callback);
			}
		}

		@Override
		public void setFixedSize(int width, int height) {
			if (width <= 0 || height <= 0) throw new IllegalArgumentException("size");
			setBufferSize(width, height);
		}

		@Override
		public void setSizeFromLayout() {
			setBufferSize(0, 0);
		}

		@Override
		public void setFormat(int format) {
			// for backward compatibility reason, OPAQUE always means 565 for SurfaceView (AOSP)
			if (format == PixelFormat.OPAQUE)
				format = PixelFormat.RGB_565;
			if (mRequestedFormat == format) return;
			mRequestedFormat = format;
			mSurface.atl_format = format;
			if (mSurfaceCreated && !creating) gtk(() -> surfaceChanged(mRequestedFormat, getWidth(), getHeight()));
		}


		/**
		 * @deprecated setType is now ignored.
		 */
		@Override
		@Deprecated
		public void setType(int type) {}

		@Override
		public void setKeepScreenOn(boolean screenOn) {
			SurfaceView.this.post(() -> SurfaceView.this.setKeepScreenOn(screenOn));
		}

		/**
		 * Gets a {@link Canvas} for drawing into the SurfaceView's Surface
		 *
		 * After drawing into the provided {@link Canvas}, the caller must
		 * invoke {@link #unlockCanvasAndPost} to post the new contents to the surface.
		 *
		 * The caller must redraw the entire surface.
		 * @return A canvas for drawing into the surface.
		 */
		@Override
		public Canvas lockCanvas() {
			return internalLockCanvas(null);
		}

		/**
		 * Gets a {@link Canvas} for drawing into the SurfaceView's Surface
		 *
		 * After drawing into the provided {@link Canvas}, the caller must
		 * invoke {@link #unlockCanvasAndPost} to post the new contents to the surface.
		 *
		 * @param inOutDirty A rectangle that represents the dirty region that the caller wants
		 * to redraw.  This function may choose to expand the dirty rectangle if for example
		 * the surface has been resized or if the previous contents of the surface were
		 * not available.  The caller must redraw the entire dirty region as represented
		 * by the contents of the inOutDirty rectangle upon return from this function.
		 * The caller may also pass <code>null</code> instead, in the case where the
		 * entire surface should be redrawn.
		 * @return A canvas for drawing into the surface.
		 */
		@Override
		public Canvas lockCanvas(Rect inOutDirty) {
			return internalLockCanvas(inOutDirty);
		}

		private final Canvas internalLockCanvas(Rect dirty) {
			if (getWidth() <= 0 || getHeight() <= 0 || !mSurface.isValid()) return null;
			return mSurface.lockCanvas(dirty);
		}

		/**
		 * Posts the new contents of the {@link Canvas} to the surface and
		 * releases the {@link Canvas}.
		 *
		 * @param canvas The canvas previously obtained from {@link #lockCanvas}.
		 */
		@Override
		public void unlockCanvasAndPost(Canvas canvas) {
			mSurface.unlockCanvasAndPost(canvas);
		}

		@Override
		public Surface getSurface() {
			return mSurface;
		}

		@Override
		public Rect getSurfaceFrame() {
			return new Rect(0, 0, bufferWidth(), bufferHeight());
		}
	};

	/* A following-attachment surface stays alive until the GTK widget is unrealized. */
	public static final int SURFACE_LIFECYCLE_DEFAULT = 0;
	public static final int SURFACE_LIFECYCLE_FOLLOWS_VISIBILITY = 1;
	public static final int SURFACE_LIFECYCLE_FOLLOWS_ATTACHMENT = 2;

	private int mRequestedSurfaceLifecycleStrategy = SURFACE_LIFECYCLE_DEFAULT;

	public void setSurfaceLifecycle(int lifecycleStrategy) {
		if (lifecycleStrategy < SURFACE_LIFECYCLE_DEFAULT || lifecycleStrategy > SURFACE_LIFECYCLE_FOLLOWS_ATTACHMENT)
			throw new IllegalArgumentException("lifecycleStrategy");
		mRequestedSurfaceLifecycleStrategy = lifecycleStrategy;
	}

	/* AOSP SurfaceView sublayer (WindowManagerPolicyConstants): below the window by default, above it on top.
	 * ATL draws the surface as a GTK widget in view order, so the requested sublayer is kept only */
	private static final int APPLICATION_MEDIA_SUBLAYER = -2;
	private static final int APPLICATION_MEDIA_OVERLAY_SUBLAYER = -1;
	private static final int APPLICATION_PANEL_SUBLAYER = 1;

	private int mRequestedSubLayer = APPLICATION_MEDIA_SUBLAYER;

	public void setZOrderOnTop(boolean onTop) {
		mRequestedSubLayer = onTop ? APPLICATION_PANEL_SUBLAYER : APPLICATION_MEDIA_SUBLAYER;
	}

	public boolean isZOrderedOnTop() {
		return mRequestedSubLayer > 0;
	}

	/* AOSP isAboveParent(): mSubLayer >= 0 */
	private boolean isAboveParent() {
		return mRequestedSubLayer >= 0;
	}

	/* AOSP SurfaceView.draw(): the surface is a layer of its own, below the window (where draw() clears a hole for
	 * it) or above it; what the view draws (background, onDraw(), children, foreground) is on the window. When ATL
	 * draws the view through Java (it draws something itself, e.g. after setWillNotDraw(false)), the surface's
	 * widget goes into the same drawing: before the view's own drawing, or after it for a surface above the window */
	@Override
	public void draw(android.graphics.Canvas canvas) {
		boolean surface = canvas instanceof GskCanvas && !(secure && ((GskCanvas)canvas).offscreen);
		if (surface && !isAboveParent())
			native_drawContent(widget, ((android.atl.GskCanvas)canvas).snapshot);
		super.draw(canvas);
		if (surface && isAboveParent())
			native_drawContent(widget, ((android.atl.GskCanvas)canvas).snapshot);
	}

	/* AOSP: View.onDraw() draws nothing; the surface is drawn in draw() */
	@Override
	public void onDraw(android.graphics.Canvas canvas) {
	}

	public void setZOrderMediaOverlay(boolean mediaOverlay) {
		mRequestedSubLayer = mediaOverlay ? APPLICATION_MEDIA_OVERLAY_SUBLAYER : APPLICATION_MEDIA_SUBLAYER;
	}

	// ATL can exclude a layer from its own offscreen drawing and PixelCopy.
	// GTK does not control the desktop compositor's capture policy.
	private volatile boolean secure;

	final boolean isSecureSurface() { return secure; }

	public void setSecure(boolean isSecure) {
		if (secure == isSecure) return;
		secure = isSecure;
		invalidate();
	}
}
