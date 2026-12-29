// SPDX-License-Identifier: GPL-3.0-only
package android.view;

import android.app.Activity;
import android.atl.ATLLoadedApp;
import android.content.Context;
import android.graphics.Insets;
import android.graphics.Rect;
import android.os.Looper;
import android.view.animation.AlphaAnimation;
import android.view.animation.AnimationSet;
import android.view.animation.ExtendAnimation;
import android.view.textclassifier.TextClassificationContext;
import android.view.textclassifier.TextClassificationManager;
import android.view.textclassifier.TextClassifier;
import android.view.textclassifier.TextLinks;
import android.window.SystemOnBackInvokedCallbacks;
import android.window.SystemOverrideOnBackInvokedCallback;
import java.util.Collections;
import java.util.List;
import junit.framework.TestCase;

public class ViewLifecycleTest extends TestCase {
	private Context context;
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		context = ATLLoadedApp.getPrimaryApplication().getApplication();
	}

	public void testDisplayAndWindowState() {
		View detached = new View(context);
		assertNull(detached.getDisplay());
		View attached = new View(context) {
			@Override public boolean isAttachedToWindow() { return true; }
		};
		WindowManagerImpl manager = new WindowManagerImpl();
		assertSame(Display.DEFAULT, manager.getDefaultDisplay());
		assertSame(manager.getDefaultDisplay(), attached.getDisplay());
		assertFalse(manager.isCrossWindowBlurEnabled());
		java.util.ArrayList<Boolean> blur = new java.util.ArrayList<>();
		manager.addCrossWindowBlurEnabledListener(Runnable::run, blur::add);
		assertEquals(Collections.singletonList(false), blur);

		Window owner = new Window(context);
		Window first = new Window(context);
		Window second = new Window(context);
		first.setContainer(owner);
		second.setContainer(owner);
		first.makeActive();
		assertTrue(first.isActive());
		second.makeActive();
		assertFalse(first.isActive());
		assertTrue(second.isActive());

		InsetsController insets = new InsetsController(owner);
		java.util.ArrayList<Integer> types = new java.util.ArrayList<>();
		WindowInsetsController.OnControllableInsetsChangedListener listener = (controller, mask) -> types.add(mask);
		insets.addOnControllableInsetsChangedListener(listener);
		insets.removeOnControllableInsetsChangedListener(listener);
		try { insets.removeOnControllableInsetsChangedListener(null); fail(); } catch (NullPointerException expected) {}
		insets.hide(WindowInsets.Type.statusBars());
		insets.show(WindowInsets.Type.statusBars());
		assertEquals(Collections.singletonList(0), types);
	}

	public void testUnbufferedRequestsPropagateOnlyChanges() {
		int[] calls = {0};
		ViewGroup outer = new ViewGroup(context) {
			@Override public void onDescendantUnbufferedRequested() { calls[0]++; }
		};
		ViewGroup middle = new ViewGroup(context);
		View child = new View(context);
		outer.addView(middle);
		middle.addView(child);
		calls[0] = 0;
		child.requestUnbufferedDispatch(InputDevice.SOURCE_CLASS_POINTER);
		child.requestUnbufferedDispatch(InputDevice.SOURCE_CLASS_POINTER);
		assertEquals(1, calls[0]);
		MotionEvent down = MotionEvent.obtain(1, 1, MotionEvent.ACTION_DOWN, 0, 0, 0);
		try {
			child.requestUnbufferedDispatch(down);
			assertEquals(InputDevice.SOURCE_CLASS_POINTER, child.mUnbufferedInputSource);
			assertEquals(MotionEvent.ACTION_DOWN, down.getAction());
		} finally {
			down.recycle();
		}
		child.requestUnbufferedDispatch(InputDevice.SOURCE_CLASS_NONE);
		assertEquals(2, calls[0]);
		try { child.requestUnbufferedDispatch(null); fail(); } catch (NullPointerException expected) {}
	}

	public void testDrawingRolesAndAnimationLayers() {
		View child = new View(context);
		ViewGroup group = new ViewGroup(context);
		group.addView(child);
		// Leaf views have no child snapshot, groups have no native content of their own.
		child.native_drawChildren(0, 0);
		group.native_drawContent(0, 0);
		assertSame(child, group.getChildAt(0));
		child.setLayerType(View.LAYER_TYPE_SOFTWARE, null);
		ViewPropertyAnimator animator = child.animate().withLayer().setDuration(1000).alpha(0.5f);
		try {
			animator.start();
			assertEquals(View.LAYER_TYPE_HARDWARE, child.getLayerType());
		} finally {
			animator.cancel();
		}
		assertEquals(View.LAYER_TYPE_SOFTWARE, child.getLayerType());
		AnimationSet set = new AnimationSet(false);
		set.addAnimation(new AlphaAnimation(0, 1));
		assertFalse(set.hasExtension());
		ExtendAnimation extend = new ExtendAnimation(0, 0, 0, 0, 4, 0, 0, 0);
		extend.initialize(10, 10, 10, 10);
		set.addAnimation(extend);
		assertTrue(set.hasExtension());
		assertEquals(WindowInsets.Side.LEFT, set.getExtensionEdges());
		ExtendAnimation second = new ExtendAnimation(0, 8, 0, 0, 0, 0, 0, 2);
		second.initialize(10, 10, 10, 10);
		set.addAnimation(second);
		assertEquals(WindowInsets.Side.LEFT | WindowInsets.Side.TOP | WindowInsets.Side.BOTTOM, set.getExtensionEdges());
	}

	public void testFrameCallbackTokens() throws Exception {
		for (String name : new String[] {"FRAME_CALLBACK_TOKEN", "VSYNC_CALLBACK_TOKEN"}) {
			java.lang.reflect.Field token = Choreographer.class.getDeclaredField(name);
			token.setAccessible(true);
			assertEquals(name, token.get(null).toString());
		}
	}

	public void testBackCallbackOverridesAndLegacyPreferences() {
		StringBuilder actions = new StringBuilder();
		Activity owner = new Activity() {
			@Override public boolean moveTaskToBack(boolean nonRoot) {
				assertTrue(nonRoot);
				actions.append('M');
				return true;
			}
			@Override public void finishAndRemoveTask() { actions.append('F'); }
		};
		SystemOverrideOnBackInvokedCallback move = (SystemOverrideOnBackInvokedCallback)
				SystemOnBackInvokedCallbacks.moveTaskToBackCallback(owner);
		SystemOverrideOnBackInvokedCallback finish = (SystemOverrideOnBackInvokedCallback)
				SystemOnBackInvokedCallbacks.finishAndRemoveTaskCallback(owner);
		assertSame(move, SystemOnBackInvokedCallbacks.moveTaskToBackCallback(owner));
		assertSame(finish, SystemOnBackInvokedCallbacks.finishAndRemoveTaskCallback(owner));
		assertEquals(SystemOverrideOnBackInvokedCallback.OVERRIDE_MOVE_TASK_TO_BACK, move.overrideBehavior());
		assertEquals(SystemOverrideOnBackInvokedCallback.OVERRIDE_FINISH_AND_REMOVE_TASK, finish.overrideBehavior());
		move.onBackInvoked();
		finish.onBackInvoked();
		new android.preference.PreferenceActivity() {
			@Override public boolean isTaskRoot() { return false; }
			@Override public void finish() { actions.append('P'); }
		}.onBackPressed();
		assertEquals("MFP", actions.toString());
	}

	public void testTextLinkSession() {
		TextClassificationManager manager = new TextClassificationManager(context);
		assertEquals("TextClassifier.NO_OP", String.valueOf(manager.getTextClassifier()));
		assertEquals(Integer.MAX_VALUE, manager.getTextClassifier().getMaxGenerateLinksTextLength());
		TextLinks.Request request = new TextLinks.Request.Builder("sample").build();
		TextLinks result = new TextLinks.Builder("sample").build();
		TextClassifier classifier = manager.createTextClassificationSession(
				new TextClassificationContext.Builder("pkg", TextClassifier.WIDGET_TYPE_TEXTVIEW).build(),
				new TextClassifier() {
					@Override public TextLinks generateLinks(TextLinks.Request input) {
						assertSame(request, input);
						return result;
					}
				});
		assertSame(result, classifier.generateLinks(request));
		classifier.destroy();
		try { classifier.generateLinks(request); fail(); } catch (IllegalStateException expected) {}
	}

	public void testVisibilityInvalidationAndScrollbar() {
		ViewGroup group = new ViewGroup(context);
		View child = new View(context);
		group.addView(child);
		group.dispatchWindowVisibilityChanged(View.INVISIBLE);
		assertEquals(View.INVISIBLE, child.getWindowVisibility());
		group.dispatchWindowVisibilityChanged(View.VISIBLE);
		assertEquals(View.VISIBLE, child.getWindowVisibility());
		child.invalidate();
		assertTrue(child.isDirty());
		assertTrue(group.isDirty());
		child.setScrollBarSize(9);
		child.setVerticalScrollBarEnabled(true);
		child.setScrollbarFadingEnabled(true);
		assertEquals(9, child.getVerticalScrollbarWidth());
		assertTrue(child.awakenScrollBars(0, false));
		child.setVerticalScrollBarEnabled(false);
		assertFalse(child.awakenScrollBars());
		assertFalse(child.showContextMenu());
	}

	public void testContextMenuListenerAndChildOrder() {
		ViewGroup group = new ViewGroup(context) {
			@Override protected int getChildDrawingOrder(int count, int index) { return count - 1 - index; }
		};
		View first = new View(context);
		group.addView(first);
		group.addView(new View(context));
		assertEquals(1, group.getChildDrawingOrder(0));
		first.setOnCreateContextMenuListener((menu, view, info) -> menu.add(1, 27, 0, "entry"));
		WindowManagerImpl.ContextMenuBuilder menu = new WindowManagerImpl.ContextMenuBuilder(context);
		first.createContextMenu(menu);
		assertEquals(27, menu.getItem(0).getItemId());
	}

	public void testInsetsConsumptionAndAnimationPropagation() {
		ViewGroup group = new ViewGroup(context);
		View child = new View(context);
		group.addView(child);
		WindowInsets insets = new WindowInsets.Builder()
				.setInsets(WindowInsets.Type.statusBars(), Insets.of(0, 18, 0, 0)).build();
		Rect local = new Rect();
		WindowInsets remaining = child.computeSystemWindowInsets(insets, local);
		assertEquals(18, local.top);
		assertEquals(0, remaining.getInsets(WindowInsets.Type.statusBars()).top);
		StringBuilder calls = new StringBuilder();
		group.setWindowInsetsAnimationCallback(callback(1, "parent", calls));
		child.setWindowInsetsAnimationCallback(callback(1, "child", calls));
		WindowInsetsAnimation animation = new WindowInsetsAnimation(WindowInsets.Type.ime(), null, 50);
		group.dispatchWindowInsetsAnimationPrepare(animation);
		group.dispatchWindowInsetsAnimationProgress(insets, Collections.singletonList(animation));
		assertEquals("parentchild", calls.toString());
		group.setWindowInsetsAnimationCallback(callback(0, "stop", calls));
		group.dispatchWindowInsetsAnimationProgress(insets, Collections.singletonList(animation));
		assertEquals("parentchildstop", calls.toString());
	}

	private static WindowInsetsAnimation.Callback callback(int mode, String name, StringBuilder calls) {
		return new WindowInsetsAnimation.Callback(mode) {
			@Override public WindowInsets onProgress(WindowInsets insets, List<WindowInsetsAnimation> animations) {
				calls.append(name);
				return insets;
			}
		};
	}

	public void testWindowParentCoalescesLayoutAndFocus() {
		View root = new View(context);
		WindowManagerImpl.WindowViewParent parent = new WindowManagerImpl.WindowViewParent(root, null);
		root.parent = parent;
		try {
			final int[] count = new int[1];
			root.getViewTreeObserver().addOnGlobalFocusChangeListener((oldView, newView) -> count[0]++);
			parent.requestChildFocus(root, root);
			parent.requestChildFocus(root, root);
			parent.clearChildFocus(root);
			assertEquals(2, count[0]);
			assertNull(parent.getParent());
			assertFalse(parent.onStartNestedScroll(root, root, View.SCROLL_AXIS_VERTICAL));
			parent.requestLayout();
			parent.requestLayout();
			assertTrue(parent.isLayoutRequested());
		} finally {
			parent.detach();
			root.parent = null;
		}
	}

	public void testWindowParentDispatchesNestedScrollToHost() {
		View root = new View(context);
		final int[] stops = new int[1];
		ViewGroup outer = new ViewGroup(context) {
			@Override public boolean onStartNestedScroll(View child, View target, int axes) {
				return axes == View.SCROLL_AXIS_VERTICAL;
			}
			@Override public void onNestedPreScroll(View target, int dx, int dy, int[] consumed) {
				consumed[1] = dy / 2;
			}
			@Override public void onStopNestedScroll(View target) {
				stops[0]++;
				super.onStopNestedScroll(target);
			}
		};
		ViewGroup host = new ViewGroup(context);
		outer.addView(host);
		host.setNestedScrollingEnabled(true);
		WindowManagerImpl.WindowViewParent parent = new WindowManagerImpl.WindowViewParent(root, host);
		root.parent = parent;
		try {
			root.setNestedScrollingEnabled(true);
			assertTrue(root.startNestedScroll(View.SCROLL_AXIS_VERTICAL));
			int[] consumed = new int[2];
			assertTrue(root.dispatchNestedPreScroll(0, 20, consumed, null));
			assertEquals(10, consumed[1]);
			root.stopNestedScroll();
			assertEquals(1, stops[0]);
		} finally {
			parent.detach();
			root.parent = null;
		}
	}
}
