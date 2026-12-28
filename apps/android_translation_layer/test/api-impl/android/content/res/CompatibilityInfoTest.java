// SPDX-License-Identifier: GPL-3.0-only
package android.content.res;

import android.graphics.PointF;
import android.graphics.Rect;
import android.graphics.Region;
import android.view.MotionEvent;
import android.view.WindowManager;
import junit.framework.TestCase;

public class CompatibilityInfoTest extends TestCase {
	private CompatibilityInfo.Translator translator;

	@Override protected void setUp() {
		String lib = System.getProperty("atl.activity.native");
		if (lib != null) System.load(lib);
		translator = CompatibilityInfo.DEFAULT_COMPATIBILITY_INFO.new Translator(2, 0.5f);
	}

	public void testInsetsAndRectangles() {
		Rect original = new Rect(1, 2, 3, 4);
		Rect content = translator.getTranslatedContentInsets(original);
		Rect visible = translator.getTranslatedVisibleInsets(original);
		assertNotSame(content, visible);
		assertEquals(new Rect(2, 4, 6, 8), content);
		assertEquals(new Rect(1, 2, 3, 4), original);
		translator.translateRectInScreenToAppWinFrame(content);
		assertEquals(original, content);
		assertEquals(new Rect(2, 4, 6, 8), visible);
		assertSame(content, translator.getTranslatedContentInsets(original));
		translator.translateRectInScreenToAppWindow(null);
	}

	public void testMotionAndLayout() {
		MotionEvent event = MotionEvent.obtain(2, 3, MotionEvent.ACTION_MOVE, 14f, 20f, 0);
		try {
			translator.translateEventInScreenToAppWindow(event);
			assertEquals(7f, event.getX(), 0f);
			assertEquals(10f, event.getY(), 0f);
		} finally { event.recycle(); }
		PointF p = new PointF(4, 8);
		translator.translatePointInScreenToAppWindow(p);
		assertEquals(2f, p.x, 0f);
		WindowManager.LayoutParams params = new WindowManager.LayoutParams();
		params.width = 20;
		params.height = WindowManager.LayoutParams.WRAP_CONTENT;
		params.x = 7;
		translator.translateLayoutParamsInAppWindowToScreen(params);
		assertEquals(40, params.width);
		assertEquals(WindowManager.LayoutParams.WRAP_CONTENT, params.height);
		assertEquals(14, params.x);
	}

	public void testTouchRegionIsACopy() {
		Region source = new Region(1, 2, 3, 4);
		Region copy = translator.getTranslatedTouchableArea(source);
		assertEquals(new Rect(2, 4, 6, 8), copy.getBounds());
		assertEquals(new Rect(1, 2, 3, 4), source.getBounds());
	}
}
