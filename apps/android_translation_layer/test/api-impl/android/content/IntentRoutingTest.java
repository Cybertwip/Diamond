// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.net.Uri;
import android.os.Parcel;
import android.os.PatternMatcher;
import junit.framework.TestCase;

public class IntentRoutingTest extends TestCase {
	public void testChooserCarriesOnlyUriGrants() {
		Uri uri = Uri.parse("content://example/items/7");
		Intent target = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, "text/plain")
				.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_GRANT_READ_URI_PERMISSION);
		Intent chooser = Intent.createChooser(target, "Pick");
		assertEquals(Intent.ACTION_CHOOSER, chooser.getAction());
		assertSame(target, chooser.getParcelableExtra(Intent.EXTRA_INTENT));
		assertEquals("Pick", chooser.getCharSequenceExtra(Intent.EXTRA_TITLE));
		assertEquals(Intent.FLAG_GRANT_READ_URI_PERMISSION, chooser.getFlags());
		assertEquals(uri, chooser.getClipData().getItemAt(0).getUri());
		assertEquals("text/plain", chooser.getClipData().getDescription().getMimeType(0));
		assertNull(target.getClipData());
		assertEquals(Intent.ACTION_VIEW, target.getAction());
		target.setClipData(chooser.getClipData());
		assertSame(target.getClipData(), Intent.createChooser(target, null).getClipData());
		target.setFlags(0);
		assertNull(Intent.createChooser(target, null).getClipData());
	}

	public void testSchemeSpecificPartPrecedenceAndParcel() {
		IntentFilter filter = new IntentFilter(Intent.ACTION_VIEW);
		filter.addDataScheme("tel");
		filter.addDataSchemeSpecificPart("+123", PatternMatcher.PATTERN_PREFIX);
		IntentFilter copy = new IntentFilter(filter);
		filter.addDataSchemeSpecificPart("555", PatternMatcher.PATTERN_LITERAL);
		assertEquals(1, copy.countDataSchemeSpecificParts());
		assertEquals(IntentFilter.NO_MATCH_DATA, copy.matchData(null, "tel", Uri.parse("tel:555")));
		assertEquals(IntentFilter.MATCH_CATEGORY_SCHEME_SPECIFIC_PART | IntentFilter.MATCH_ADJUSTMENT_NORMAL,
				copy.matchData(null, "tel", Uri.parse("tel:%2B1234567")));
		filter.addDataScheme("test");
		filter.addDataAuthority("example", null);
		Parcel p = Parcel.obtain();
		try {
			filter.writeToParcel(p, 0);
			p.setDataPosition(0);
			IntentFilter restored = IntentFilter.CREATOR.createFromParcel(p);
			assertEquals(0, p.dataAvail());
			assertTrue(restored.hasDataSchemeSpecificPart("555"));
			assertFalse(restored.hasDataSchemeSpecificPart("5555"));
			assertEquals(IntentFilter.MATCH_CATEGORY_HOST | IntentFilter.MATCH_ADJUSTMENT_NORMAL,
					restored.matchData(null, "test", Uri.parse("test://example/home")));
		} finally { p.recycle(); }
	}
}
