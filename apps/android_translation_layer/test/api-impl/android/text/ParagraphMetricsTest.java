// SPDX-License-Identifier: GPL-3.0-only
package android.text;

import android.text.style.LeadingMarginSpan;
import junit.framework.TestCase;

public class ParagraphMetricsTest extends TestCase {
	public void testBidiMarginsAndPadding() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		TextPaint paint = new TextPaint();
		paint.setTextSize(18);
		SpannableString text = new SpannableString("ABC אב\nאב ABC");
		text.setSpan(new LeadingMarginSpan.Standard(22, 10), 0, 7, Spanned.SPAN_PARAGRAPH);
		StaticLayout layout = StaticLayout.Builder.obtain(text, 0, text.length(), paint, 300)
				.setIncludePad(false).build();
		assertEquals(2, layout.getLineCount());
		assertEquals(Layout.DIR_LEFT_TO_RIGHT, layout.getParagraphDirection(0));
		assertEquals(Layout.DIR_RIGHT_TO_LEFT, layout.getParagraphDirection(1));
		assertTrue(layout.isRtlCharAt(4));
		assertFalse(layout.isRtlCharAt(10));
		assertEquals(22, layout.getParagraphLeft(0));
		assertEquals(300, layout.getParagraphRight(1));
		assertEquals(0, layout.getTopPadding());
		assertEquals(0, layout.getBottomPadding());
	}
}
