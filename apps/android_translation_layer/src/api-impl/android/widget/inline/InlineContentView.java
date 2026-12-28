package android.widget.inline;

import android.content.Context;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.util.AttributeSet;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.SurfaceControl;
import android.view.ViewGroup;

/* The inline surface follows its host's bounds and visibility. ATL's
 * SurfaceView supplies the backing layer and its lifecycle notifications. */
public class InlineContentView extends ViewGroup {
	public interface SurfaceControlCallback {
		void onCreated(SurfaceControl surfaceControl);

		void onDestroyed(SurfaceControl surfaceControl);
	}

	private final SurfaceView mSurfaceView;
	private SurfaceControlCallback mSurfaceControlCallback;
	private SurfaceControl mSurfaceControl;

	private final SurfaceHolder.Callback mSurfaceCallback = new SurfaceHolder.Callback() {
		@Override public void surfaceCreated(SurfaceHolder holder) {
			mSurfaceControl = mSurfaceView.getSurfaceControl();
			if (mSurfaceControlCallback != null)
				mSurfaceControlCallback.onCreated(mSurfaceControl);
		}

		@Override public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {
			invalidate();
		}

		@Override public void surfaceDestroyed(SurfaceHolder holder) {
			SurfaceControl old = mSurfaceControl;
			mSurfaceControl = null;
			if (mSurfaceControlCallback != null)
				mSurfaceControlCallback.onDestroyed(old);
		}
	};

	public InlineContentView(Context context) {
		this(context, null);
	}

	public InlineContentView(Context context, AttributeSet attrs) {
		this(context, attrs, 0);
	}

	public InlineContentView(Context context, AttributeSet attrs, int defStyleAttr) {
		this(context, attrs, defStyleAttr, 0);
	}

	public InlineContentView(Context context, AttributeSet attrs, int defStyleAttr, int defStyleRes) {
		super(context, attrs, defStyleAttr, defStyleRes);
		mSurfaceView = new SurfaceView(context, attrs, defStyleAttr, defStyleRes);
		mSurfaceView.setZOrderOnTop(true);
		mSurfaceView.getHolder().setFormat(PixelFormat.TRANSPARENT);
		mSurfaceView.getHolder().addCallback(mSurfaceCallback);
		addView(mSurfaceView, new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT));
		setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
	}

	public SurfaceControl getSurfaceControl() {
		return mSurfaceControl;
	}

	public void setSurfaceControlCallback(SurfaceControlCallback callback) {
		mSurfaceControlCallback = callback;
	}

	@Override
	public void setClipBounds(Rect bounds) {
		super.setClipBounds(bounds);
		if (mSurfaceView != null)
			mSurfaceView.setClipBounds(bounds);
	}

	@Override
	protected void onAttachedToWindow() {
		super.onAttachedToWindow();
		mSurfaceView.setVisibility(getVisibility());
	}

	@Override
	protected void onDetachedFromWindow() {
		super.onDetachedFromWindow();
		mSurfaceView.setVisibility(GONE);
	}

	@Override
	protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {
		super.onMeasure(widthMeasureSpec, heightMeasureSpec);
		mSurfaceView.measure(MeasureSpec.makeMeasureSpec(getMeasuredWidth(), MeasureSpec.EXACTLY),
		    MeasureSpec.makeMeasureSpec(getMeasuredHeight(), MeasureSpec.EXACTLY));
	}

	@Override
	public void onLayout(boolean changed, int l, int t, int r, int b) {
		mSurfaceView.layout(0, 0, getMeasuredWidth(), getMeasuredHeight());
	}
}
