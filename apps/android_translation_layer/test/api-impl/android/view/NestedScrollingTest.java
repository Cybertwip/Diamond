// SPDX-License-Identifier: GPL-3.0-only
package android.view;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.os.Looper;
import junit.framework.TestCase;

public class NestedScrollingTest extends TestCase {
	private static final int AXES = View.SCROLL_AXIS_HORIZONTAL | View.SCROLL_AXIS_VERTICAL;
	private Parent outer;
	private ViewGroup middle;
	private View child;

	private static class Parent extends ViewGroup {
		int stops;
		View scroller;
		int[] deltas;
		float vx, vy;
		boolean consumed;

		Parent(Context context) { super(context); }

		@Override public boolean onStartNestedScroll(View direct, View target, int axes) {
			return (axes & SCROLL_AXIS_VERTICAL) != 0;
		}

		@Override public void onNestedPreScroll(View target, int dx, int dy, int[] consumed) {
			scroller = target;
			consumed[0] = dx / 2;
			consumed[1] = dy / 3;
		}

		@Override public void onNestedScroll(View target, int dx, int dy, int remainingX, int remainingY) {
			scroller = target;
			deltas = new int[] {dx, dy, remainingX, remainingY};
		}

		@Override public boolean onNestedFling(View target, float x, float y, boolean handled) {
			scroller = target;
			vx = x;
			vy = y;
			consumed = handled;
			return !handled;
		}

		@Override public void onStopNestedScroll(View target) {
			stops++;
			super.onStopNestedScroll(target);
		}
	}

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		Context context = ATLLoadedApp.getPrimaryApplication().getApplication();
		outer = new Parent(context);
		middle = new ViewGroup(context) {
			@Override public boolean onStartNestedScroll(View direct, View target, int axes) {
				return startNestedScroll(axes);
			}
		};
		child = new View(context);
		outer.addView(middle);
		middle.addView(child);
		middle.setNestedScrollingEnabled(true);
		child.setNestedScrollingEnabled(true);
	}

	public void testNestedScrollForwardsConsumptionAndRemainder() {
		assertFalse(child.startNestedScroll(View.SCROLL_AXIS_HORIZONTAL));
		assertTrue(child.startNestedScroll(AXES));
		assertEquals(AXES, outer.getNestedScrollAxes());
		assertEquals(AXES, middle.getNestedScrollAxes());
		int[] consumed = {99, 99};
		assertTrue(child.dispatchNestedPreScroll(8, -15, consumed, null));
		assertSame(middle, outer.scroller);
		assertEquals(4, consumed[0]);
		assertEquals(-5, consumed[1]);
		outer.scroller = null;
		assertTrue(child.dispatchNestedScroll(3, -4, 1, -6, null));
		assertSame(middle, outer.scroller);
		assertTrue(java.util.Arrays.equals(new int[] {3, -4, 1, -6}, outer.deltas));
		child.stopNestedScroll();
		assertStopped(1);
	}

	public void testNestedFlingPropagatesResultAndConsumption() {
		assertTrue(child.startNestedScroll(AXES));
		assertTrue(child.dispatchNestedFling(4.5f, -72f, false));
		assertSame(middle, outer.scroller);
		assertEquals(4.5f, outer.vx, 0f);
		assertEquals(-72f, outer.vy, 0f);
		assertFalse(outer.consumed);
		assertFalse(child.dispatchNestedFling(0, 8, true));
		assertTrue(outer.consumed);
		child.setNestedScrollingEnabled(false);
		assertStopped(1);
	}

	private void assertStopped(int count) {
		assertFalse(child.hasNestedScrollingParent());
		assertFalse(middle.hasNestedScrollingParent());
		assertEquals(View.SCROLL_AXIS_NONE, middle.getNestedScrollAxes());
		assertEquals(View.SCROLL_AXIS_NONE, outer.getNestedScrollAxes());
		assertEquals(count, outer.stops);
	}

	private boolean touch(int action) {
		MotionEvent event = MotionEvent.obtain(0, 10, action, 2, 3, 0);
		try {
			return child.dispatchTouchEvent(event);
		} finally {
			event.recycle();
		}
	}

	public void testTouchListenerEndsScrollOnUpCancelAndNewDown() {
		child.setOnTouchListener((view, event) -> {
			if (event.getActionMasked() == MotionEvent.ACTION_DOWN) {
				assertFalse(view.hasNestedScrollingParent());
				assertTrue(view.startNestedScroll(AXES));
			}
			assertTrue(view.hasNestedScrollingParent());
			return true;
		});
		assertTrue(child.startNestedScroll(AXES));
		assertTrue(touch(MotionEvent.ACTION_DOWN));
		assertEquals(1, outer.stops);
		assertTrue(touch(MotionEvent.ACTION_MOVE));
		assertTrue(touch(MotionEvent.ACTION_UP));
		assertStopped(2);
		assertTrue(touch(MotionEvent.ACTION_DOWN));
		assertTrue(touch(MotionEvent.ACTION_CANCEL));
		assertStopped(3);
	}

	public void testRejectedDownStopsScroll() {
		child.setOnTouchListener((view, event) -> {
			assertTrue(view.startNestedScroll(AXES));
			return false;
		});
		assertFalse(touch(MotionEvent.ACTION_DOWN));
		assertStopped(1);
	}

	public void testOffsetMovesOnlyDirectChildrenWithoutLayoutCallbacks() {
		View sibling = new View(outer.getContext());
		outer.addView(sibling);
		middle.layout(2, 5, 22, 45);
		sibling.layout(8, 50, 27, 70);
		child.layout(1, 3, 11, 13);
		sibling.addOnLayoutChangeListener((v, l, t, r, b, oldL, oldT, oldR, oldB) -> fail());
		outer.offsetChildrenTopAndBottom(-9);
		assertEquals(-4, middle.getTop());
		assertEquals(36, middle.getBottom());
		assertEquals(41, sibling.getTop());
		assertEquals(61, sibling.getBottom());
		assertEquals(8, sibling.getLeft());
		assertEquals(3, child.getTop());
		assertEquals(13, child.getBottom());
	}
}
