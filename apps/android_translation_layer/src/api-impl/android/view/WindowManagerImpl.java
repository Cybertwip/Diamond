package android.view;

import android.content.res.Resources;
import android.graphics.Rect;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityManager;
import com.android.internal.view.menu.MenuBuilder;
import com.android.internal.view.menu.MenuPopupHelper;

public class WindowManagerImpl implements WindowManager, ViewManager {

	// A popup has one root. If its token belongs to a local window, that window's
	// decor can also handle nested scrolling, context menus and action modes.
	static final class WindowViewParent implements ViewParent, Runnable {
		private final View root;
		private final ViewGroup host;
		private boolean traversalScheduled;
		private boolean transientState;
		private View focused, scroller;

		WindowViewParent(View root, ViewGroup host) {
			this.root = root;
			this.host = host;
		}

		private static ViewGroup findHost(View view, WindowManager.LayoutParams params) {
			if (params.token == null || params.type < WindowManager.LayoutParams.FIRST_SUB_WINDOW
					|| params.type > WindowManager.LayoutParams.LAST_SUB_WINDOW) return null;
			android.content.Context context = view.getContext();
			while (context instanceof android.content.ContextWrapper) {
				if (context instanceof android.app.Activity) {
					Window window = ((android.app.Activity)context).getWindow();
					View decor = window == null ? null : window.peekDecorView();
					if (decor instanceof ViewGroup && decor != view && decor.getWindowToken() == params.token)
						return (ViewGroup)decor;
					break;
				}
				context = ((android.content.ContextWrapper)context).getBaseContext();
			}
			return WindowManagerGlobal.getInstance().findWindowRoot(params.token);
		}

		@Override public boolean getChildVisibleRect(View child, Rect r, android.graphics.Point offset) {
			return child == root && r.intersect(0, 0, child.getWidth(), child.getHeight());
		}

		@Override public void bringChildToFront(View child) {
			if (child == root) WindowManagerGlobal.getInstance().bringWindowToFront(root);
		}

		@Override public ViewParent getParent() {
			return host;
		}

		@Override public boolean isLayoutRequested() {
			return traversalScheduled || root.isLayoutRequested();
		}

		@Override public void childHasTransientStateChanged(View child, boolean hasTransientState) {
			if (child != root || host == null || transientState == hasTransientState) return;
			transientState = hasTransientState;
			host.childHasTransientStateChanged(child, hasTransientState);
		}

		@Override public void requestDisallowInterceptTouchEvent(boolean disallowIntercept) {
			if (host != null) host.requestDisallowInterceptTouchEvent(disallowIntercept);
		}

		@Override public boolean onStartNestedScroll(View child, View target, int axes) {
			return child == root && host != null && host.startNestedScroll(axes);
		}

		@Override public boolean onNestedPreFling(View target, float velocityX, float velocityY) {
			return target == scroller && host != null && host.dispatchNestedPreFling(velocityX, velocityY);
		}

		@Override public boolean onNestedFling(View target, float velocityX, float velocityY, boolean consumed) {
			return target == scroller && host != null && host.dispatchNestedFling(velocityX, velocityY, consumed);
		}

		@Override public void onNestedScrollAccepted(View child, View target, int axes) {
			if (child == root && host != null) scroller = target;
		}

		@Override public void onNestedPreScroll(View target, int dx, int dy, int[] consumed) {
			if (target == scroller && host != null) host.dispatchNestedPreScroll(dx, dy, consumed, null);
		}

		@Override public void onNestedScroll(View target, int dxConsumed, int dyConsumed, int dxUnconsumed, int dyUnconsumed) {
			if (target == scroller && host != null)
				host.dispatchNestedScroll(dxConsumed, dyConsumed, dxUnconsumed, dyUnconsumed, null);
		}

		@Override public void onStopNestedScroll(View target) {
			if (target != scroller || host == null) return;
			scroller = null;
			host.stopNestedScroll();
		}

		@Override public void onDescendantInvalidated(View child, View target) {
			// The native widget already has its own redraw queued. Never invalidate
			// it recursively from its own notification.
			if (child == root) root.mPrivateFlags |= View.PFLAG_DIRTY;
		}

		@Override public void requestLayout() {
			if (!traversalScheduled && root.parent == this) {
				traversalScheduled = true;
				root.getHandler().post(this);
			}
		}

		@Override public void run() {
			traversalScheduled = false;
			if (root.parent == this) performUpdateViewLayout(root);
		}

		void detach() {
			if (traversalScheduled) root.getHandler().removeCallbacks(this);
			traversalScheduled = false;
			if (scroller != null) onStopNestedScroll(scroller);
			childHasTransientStateChanged(root, false);
			clearChildFocus(root);
		}

		@Override public View focusSearch(View v, int direction) {
			return root instanceof ViewGroup ? FocusFinder.getInstance().findNextFocus((ViewGroup)root, v, direction) : null;
		}

		@Override public void requestChildFocus(View child, View newFocus) {
			if (child != root || focused == newFocus) return;
			View old = focused;
			focused = newFocus;
			root.getViewTreeObserver().dispatchOnGlobalFocusChange(old, newFocus);
		}

		@Override public void clearChildFocus(View child) {
			requestChildFocus(child, null);
		}

		@Override public boolean requestSendAccessibilityEvent(View child, AccessibilityEvent event) {
			if (child != root || root.parent != this) return false;
			AccessibilityManager manager = AccessibilityManager.getInstance(root.getContext());
			if (!manager.isEnabled()) return false;
			manager.sendAccessibilityEvent(event);
			return true;
		}

		@Override public void notifySubtreeAccessibilityStateChanged(View child, View source, int changeType) {
			if (child != root || !AccessibilityManager.getInstance(root.getContext()).isEnabled()) return;
			AccessibilityEvent event = AccessibilityEvent.obtain(AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED);
			event.setContentChangeTypes(changeType);
			source.sendAccessibilityEventUnchecked(event);
		}

		@Override public boolean requestChildRectangleOnScreen(View child, Rect rectangle, boolean immediate) {
			if (child != root || host == null) return false;
			Rect local = new Rect(rectangle);
			int[] source = new int[2], dest = new int[2];
			root.getLocationOnScreen(source);
			host.getLocationOnScreen(dest);
			local.offset(source[0] - dest[0], source[1] - dest[1]);
			return host.requestRectangleOnScreen(local, immediate);
		}

		@Override public boolean showContextMenuForChild(View child) {
			return showContextMenuForChild(child, Float.NaN, Float.NaN);
		}

		@Override public boolean showContextMenuForChild(View child, float x, float y) {
			return showMenu(child, x, y);
		}

		@Override public ActionMode startActionModeForChild(View child, ActionMode.Callback callback) {
			return startActionModeForChild(child, callback, ActionMode.TYPE_PRIMARY);
		}

		@Override public ActionMode startActionModeForChild(View child, ActionMode.Callback callback, int type) {
			if (host != null) return host.startActionModeForChild(child, callback, type);
			Window window = root.getAttachedWindow();
			return window == null ? null : window.startDecorActionMode(child, callback, type);
		}
	}

	static final class ContextMenuBuilder extends MenuBuilder implements ContextMenu {
		ContextMenuBuilder(android.content.Context context) { super(context); }
		public ContextMenu setHeaderTitle(int title) { setHeaderTitleInt(title); return this; }
		public ContextMenu setHeaderTitle(CharSequence title) { setHeaderTitleInt(title); return this; }
		public ContextMenu setHeaderIcon(int icon) { setHeaderIconInt(icon); return this; }
		public ContextMenu setHeaderIcon(android.graphics.drawable.Drawable icon) { setHeaderIconInt(icon); return this; }
		public ContextMenu setHeaderView(View view) { setHeaderViewInt(view); return this; }
	}

	static boolean showMenu(View child, float x, float y) {
		if (!child.isAttachedToWindow()) return false;
		ContextMenuBuilder menu = new ContextMenuBuilder(child.getContext());
		child.createContextMenu(menu);
		if (!menu.hasVisibleItems()) return false;
		Window window = child.getAttachedWindow();
		Window.Callback callback = window == null ? null : window.getCallback();
		MenuPopupHelper popup = new MenuPopupHelper(child.getContext(), menu, child);
		if (callback != null) {
			menu.setCallback(new MenuBuilder.Callback() {
				@Override public boolean onMenuItemSelected(MenuBuilder source, MenuItem item) {
					return callback.onMenuItemSelected(Window.FEATURE_CONTEXT_MENU, item);
				}
				@Override public void onMenuModeChange(MenuBuilder source) {
					if (!source.hasVisibleItems()) popup.dismiss();
				}
			});
			popup.setOnDismissListener(() -> callback.onPanelClosed(Window.FEATURE_CONTEXT_MENU, menu));
		}
		if (Float.isNaN(x) || Float.isNaN(y)) return popup.tryShow();
		return popup.tryShow(Math.round(x), Math.round(y) - child.getHeight());
	}

	public android.view.Display getDefaultDisplay() {
		return Display.DEFAULT;
	}

	/* the window has the size of the display (see Display) and, as a desktop window, no system
	 * bars, cutout or rounded corners, so its insets are empty */
	@Override
	public WindowMetrics getCurrentWindowMetrics() {
		return new WindowMetrics(new Rect(0, 0, Display.window_width, Display.window_height),
		                         new WindowInsets.Builder().build(),
		                         Resources.getSystem().getDisplayMetrics().density);
	}

	@Override
	public WindowMetrics getMaximumWindowMetrics() {
		return getCurrentWindowMetrics();
	}

	@Override
	public void addView(View view, android.view.ViewGroup.LayoutParams params) {
		WindowManager.LayoutParams windowParams = (WindowManager.LayoutParams)params;
		view.setLayoutParams(params);
		WindowViewParent windowParent = new WindowViewParent(view, WindowViewParent.findHost(view, windowParams));
		if (view.hasTransientState()) windowParent.childHasTransientStateChanged(view, true);
		view.parent = windowParent;
		view.dispatchAttachedToWindow();
		android.atl.ATLViewDump.addRoot(view); // debugging aid (atl-doctor)
		WindowManagerGlobal.getInstance().viewAdded(view);
		Rect displayFrame = new Rect();
		view.getWindowVisibleDisplayFrame(displayFrame);
		view.internalSetDefaultMeasureSpec(Window.rootMeasureSpec(displayFrame.width(), params.width),
		                                   Window.rootMeasureSpec(displayFrame.height(), params.height));
		/* as on AOSP, a focusable window that is not FLAG_NOT_TOUCH_MODAL takes all touches, also
		 * those outside of it (Compose's popups dismiss themselves on these) */
		boolean touchModal = (windowParams.flags & (WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL)) == 0;
		native_addView(view.gtkWidget(), view, windowParams.type, touchModal, absoluteGravity(view, windowParams), windowParams.x, windowParams.y, params.width, params.height);
	}

	/* the gravity by which x and y place the window; ATL's LayoutParams have -1 for none set */
	private static int absoluteGravity(View view, WindowManager.LayoutParams params) {
		return Gravity.getAbsoluteGravity(params.gravity == -1 ? Gravity.TOP | Gravity.LEFT : params.gravity, view.getLayoutDirection());
	}

	/* called when GTK closed a touch-modal window on a press outside of it (or Escape): on
	 * AOSP the window gets such presses, here it gets ACTION_OUTSIDE, on which Compose's popups
	 * dismiss themselves alike */
	private static void dispatchOutsideTouch(View view) {
		long now = SystemClock.uptimeMillis();
		MotionEvent event = MotionEvent.obtain(now, now, MotionEvent.ACTION_OUTSIDE, 0, 0, 0);
		view.onTouchEvent(event);
		event.recycle();
	}

	@Override
	public void updateViewLayout(View view, android.view.ViewGroup.LayoutParams params) {
		view.setLayoutParams(params);
		/* as on AOSP (ViewRootImpl.setLayoutParams() -> scheduleTraversals()), the window is measured
		 * and placed later, not within this call: Compose's popups call it from their own layout pass,
		 * which a measure here re-enters ("performMeasureAndLayout called during measure layout") */
		if (view.parent instanceof WindowViewParent) view.parent.requestLayout();
	}

	private static void performUpdateViewLayout(View view) {
		Rect displayFrame = new Rect();
		view.getWindowVisibleDisplayFrame(displayFrame);
		WindowManager.LayoutParams windowParams = (WindowManager.LayoutParams)view.getLayoutParams();
		view.internalSetDefaultMeasureSpec(Window.rootMeasureSpec(displayFrame.width(), windowParams.width),
		                                   Window.rootMeasureSpec(displayFrame.height(), windowParams.height));
		native_updateViewLayout(view.gtkWidget(), absoluteGravity(view, windowParams), windowParams.x, windowParams.y, windowParams.width, windowParams.height);
	}

	@Override
	public void removeView(View view) {
		android.atl.ATLViewDump.removeRoot(view); // debugging aid (atl-doctor)
		WindowManagerGlobal.getInstance().viewRemoved(view);
		if (view.parent instanceof WindowViewParent) ((WindowViewParent)view.parent).detach();
		view.dispatchDetachedFromWindow();
		native_removeView(view.gtkWidget());
		view.parent = null;
	}

	@Override
	public void removeViewImmediate(View view) {
		removeView(view);
	}

	/* AOSP WindowManagerImpl -> CrossWindowBlurListeners: the compositor's blur state, and each
	 * new listener is told the current state once on its executor (notifyListener()). ATL's
	 * windows are plain toplevels without cross-window blur, so the state is always false and
	 * never changes; no listener needs to be kept. */
	@Override
	public boolean isCrossWindowBlurEnabled() {
		return false;
	}

	@Override
	public void addCrossWindowBlurEnabledListener(java.util.function.Consumer<Boolean> listener) {
		final Handler handler = new Handler(Looper.getMainLooper());
		addCrossWindowBlurEnabledListener(handler::post, listener);
	}

	@Override
	public void addCrossWindowBlurEnabledListener(java.util.concurrent.Executor executor,
			java.util.function.Consumer<Boolean> listener) {
		java.util.Objects.requireNonNull(listener, "listener cannot be null");
		java.util.Objects.requireNonNull(executor, "executor cannot be null");
		executor.execute(() -> listener.accept(false));
	}

	@Override
	public void removeCrossWindowBlurEnabledListener(java.util.function.Consumer<Boolean> listener) {
		java.util.Objects.requireNonNull(listener, "listener cannot be null");
	}

	/* AOSP 16 WindowManagerImpl.addScreenRecordingCallback() -> ScreenRecordingCallbacks: the state
	 * comes from WindowManagerService (is a window of this uid visible in an active screen
	 * recording). ATL has no window manager service that tracks recordings, so the state stays
	 * SCREEN_RECORDING_STATE_NOT_VISIBLE and never changes; no callback needs to be kept. */
	@Override
	public int addScreenRecordingCallback(java.util.concurrent.Executor executor,
			java.util.function.Consumer<Integer> callback) {
		java.util.Objects.requireNonNull(executor, "executor must not be null");
		java.util.Objects.requireNonNull(callback, "callback must not be null");
		return SCREEN_RECORDING_STATE_NOT_VISIBLE;
	}

	@Override
	public void removeScreenRecordingCallback(java.util.function.Consumer<Integer> callback) {
		java.util.Objects.requireNonNull(callback, "callback must not be null");
	}

	private static native void native_addView(long widget, View view, int type, boolean touchModal, int gravity, int x, int y, int width, int height);
	private static native void native_updateViewLayout(long widget, int gravity, int x, int y, int width, int height);
	private static native void native_removeView(long widget);
}
