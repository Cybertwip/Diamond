// SPDX-License-Identifier: GPL-3.0-only
package android.text.method;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.text.AutoText;
import android.text.DynamicLayout;
import android.text.SpannableString;
import android.text.SpannableStringBuilder;
import android.text.TextPaint;
import android.text.TextUtils;
import android.text.format.DateFormat;
import android.text.style.URLSpan;
import android.text.util.Linkify;
import android.view.View;
import java.util.Locale;
import junit.framework.TestCase;

public class TextContractsTest extends TestCase {
	public void testSingleLineAndReturns() {
		String text = "a\nb\rc";
		assertEquals("a b\uFEFFc", SingleLineTransformationMethod.getInstance().getTransformation(text, null).toString());
		assertEquals("a\nb\uFEFFc", HideReturnsTransformationMethod.getInstance().getTransformation(text, null).toString());
	}

	public void testInputDefaults() {
		assertEquals("0123456789#*+-(),/N. ;", new String(DialerKeyListener.getInstance().getAcceptedChars()));
		assertEquals(15, TextKeyListener.getInstance().getPrefs(null));
		SpannableStringBuilder text = new SpannableStringBuilder("word");
		PasswordTransformationMethod.getInstance().afterTextChanged(text);
		assertEquals("word", text.toString());
		assertFalse(Linkify.addLinks(new SpannableString("a plain phrase"), Linkify.MAP_ADDRESSES));
	}

	public void testLayoutChange() {
		SpannableStringBuilder text = new SpannableStringBuilder("abc");
		DynamicLayout layout = DynamicLayout.Builder.obtain(text, new TextPaint(), 500).build();
		assertEquals(1, layout.getLineCount());
		text.append("\nxyz");
		assertEquals(2, layout.getLineCount());
	}

	public void testMapLinks() {
		String address = "1600 Amphitheatre Parkway, Mountain View, CA 94043";
		SpannableString text = new SpannableString("Visit " + address + " or " + address);
		assertTrue(Linkify.addLinks(text, Linkify.MAP_ADDRESSES));
		URLSpan[] links = text.getSpans(0, text.length(), URLSpan.class);
		assertEquals(2, links.length);
		for (URLSpan link : links) {
			assertEquals(address, text.subSequence(text.getSpanStart(link), text.getSpanEnd(link)).toString());
			assertEquals("geo:0,0?q=1600+Amphitheatre+Parkway%2C+Mountain+View%2C+CA+94043", link.getURL());
		}
	}

	public void testEscapingAndLocale() {
		assertEquals("&lt;&quot;&amp;&gt;&#39;ñ", TextUtils.htmlEncode("<\"&>'ñ"));
		Context context = ATLLoadedApp.getPrimaryApplication().getApplication();
		Locale locale = context.getResources().getConfiguration().locale;
		assertEquals(java.text.DateFormat.getDateInstance(java.text.DateFormat.SHORT, locale), DateFormat.getDateFormat(context));
		assertEquals(3, DateFormat.getDateFormatOrder(context).length);
		View view = new View(context);
		assertNull(AutoText.get("zzz", 0, 3, view));
		if (locale.getLanguage().equals("en")) {
			assertTrue(AutoText.getSize(view) > 0);
			assertEquals("achieve", AutoText.get("!acheive.", 1, 8, view));
		}
	}
}
