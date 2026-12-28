package android.widget;

import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;

/** A zoom control panel anchored to the owner's window. */
@Deprecated
public class ZoomButtonsController implements View.OnTouchListener {
	private final View mOwner;
	private final FrameLayout mContainer;
	private final ZoomControls mControls;
	private PopupWindow mPopup;
	private OnZoomListener mCallback;
	private boolean mVisible, mTracking, mFocusable;
	private boolean mAutoDismiss = true;
	private final Runnable mDismiss = () -> setVisible(false);
	private final View.OnAttachStateChangeListener mAttachment = new View.OnAttachStateChangeListener() {
		@Override public void onViewAttachedToWindow(View view) {
			view.removeOnAttachStateChangeListener(this);
			setVisible(true);
		}

		@Override public void onViewDetachedFromWindow(View view) {
			setVisible(false);
		}
	};

	public ZoomButtonsController(View ownerView) {
		mOwner = ownerView;
		mContainer = new FrameLayout(ownerView.getContext());
		mControls = new ZoomControls(ownerView.getContext());
		int wrap = ViewGroup.LayoutParams.WRAP_CONTENT;
		mContainer.addView(mControls, new FrameLayout.LayoutParams(wrap, wrap, Gravity.CENTER_HORIZONTAL));
		mControls.setOnZoomInClickListener(v -> zoom(true));
		mControls.setOnZoomOutClickListener(v -> zoom(false));
	}

	private void zoom(boolean zoomIn) {
		scheduleDismissal();
		if (mCallback != null) mCallback.onZoom(zoomIn);
	}

	private void scheduleDismissal() {
		mOwner.removeCallbacks(mDismiss);
		if (mVisible && mAutoDismiss)
			mOwner.postDelayed(mDismiss, ViewConfiguration.getZoomControlsTimeout());
	}

	public void setZoomInEnabled(boolean enabled) { mControls.setIsZoomInEnabled(enabled); }
	public void setZoomOutEnabled(boolean enabled) { mControls.setIsZoomOutEnabled(enabled); }
	public void setZoomSpeed(long speed) { mControls.setZoomSpeed(speed); }
	public void setOnZoomListener(OnZoomListener listener) { mCallback = listener; }
	public ViewGroup getContainer() { return mContainer; }
	public View getZoomControls() { return mControls; }
	public boolean isVisible() { return mVisible; }
	public boolean isAutoDismissed() { return mAutoDismiss; }

	public void setAutoDismissed(boolean autoDismiss) {
		mAutoDismiss = autoDismiss;
		scheduleDismissal();
	}

	public void setFocusable(boolean focusable) {
		mFocusable = focusable;
		if (mPopup != null) mPopup.setFocusable(focusable);
	}

	public void setVisible(boolean visible) {
		mOwner.removeOnAttachStateChangeListener(mAttachment);
		if (visible) {
			mOwner.addOnAttachStateChangeListener(mAttachment);
			if (!mOwner.isAttachedToWindow()) return;
		}
		if (mVisible == visible) {
			scheduleDismissal();
			return;
		}
		if (visible) {
			if (mPopup == null) {
				int wrap = ViewGroup.LayoutParams.WRAP_CONTENT;
				mPopup = new PopupWindow(mContainer, wrap, wrap, mFocusable);
				mPopup.setTouchModal(false);
				mPopup.setOnDismissListener(() -> {
					if (mVisible && !mPopup.isShowing()) setVisible(false);
				});
			}
			mPopup.showAtLocation(mOwner, Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL, 0, 0);
			mOwner.setOnTouchListener(this);
			mVisible = true;
		} else {
			mVisible = false;
			mTracking = false;
			mOwner.setOnTouchListener(null);
			if (mPopup.isShowing()) mPopup.dismiss();
		}
		scheduleDismissal();
		if (mCallback != null) mCallback.onVisibilityChanged(visible);
	}

	/** @hide Translate owner coordinates into the zoom panel during a single-pointer gesture. */
	@Override public boolean onTouch(View owner, MotionEvent event) {
		if (!mVisible || owner != mOwner || event.getPointerCount() != 1) return false;
		scheduleDismissal();
		int[] location = new int[2];
		mContainer.getLocationOnScreen(location);
		float x = event.getRawX() - location[0], y = event.getRawY() - location[1];
		int action = event.getActionMasked();
		if (action == MotionEvent.ACTION_DOWN)
			mTracking = x >= 0 && y >= 0 && x < mContainer.getWidth() && y < mContainer.getHeight();
		if (!mTracking) return false;
		MotionEvent local = MotionEvent.obtain(event);
		try {
			local.offsetLocation(x - event.getX(), y - event.getY());
			return mContainer.dispatchTouchEvent(local);
		} finally {
			local.recycle();
			if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) mTracking = false;
		}
	}

	public interface OnZoomListener {
		void onVisibilityChanged(boolean visible);
		void onZoom(boolean zoomIn);
	}
}
