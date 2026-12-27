// SPDX-License-Identifier: GPL-3.0-only
package android.view;

import junit.framework.TestCase;

public class SubwindowMeasureTest extends TestCase {
	public void testWindowSizingBeforeAndAfterKeyboard() {
		for (int extent : new int[]{640, 480, 250}) {
			int fill = Window.rootMeasureSpec(extent, ViewGroup.LayoutParams.MATCH_PARENT);
			int wrap = Window.rootMeasureSpec(extent, ViewGroup.LayoutParams.WRAP_CONTENT);
			assertEquals(View.MeasureSpec.EXACTLY, View.MeasureSpec.getMode(fill));
			assertEquals(extent, View.MeasureSpec.getSize(fill));
			assertEquals(View.MeasureSpec.AT_MOST, View.MeasureSpec.getMode(wrap));
			assertEquals(extent, View.MeasureSpec.getSize(wrap));
			assertEquals(View.MeasureSpec.makeMeasureSpec(140, View.MeasureSpec.EXACTLY),
			             Window.rootMeasureSpec(extent, 140));
		}
	}
}
