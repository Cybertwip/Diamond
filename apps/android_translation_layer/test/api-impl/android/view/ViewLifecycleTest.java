// SPDX-License-Identifier: GPL-3.0-only
package android.view;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.graphics.Insets;
import android.graphics.Rect;
import android.os.Looper;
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
