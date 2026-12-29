// SPDX-License-Identifier: GPL-3.0-only
package android.atl;

import android.graphics.Bitmap;
import android.view.KeyEvent;
import junit.framework.TestCase;

public class BridgeContractsTest extends TestCase {
	public void testProviderStartup() {
		assertTrue(new ATLMediaContentProvider().onCreate());
		assertTrue(new ATLRemoteContentProvider("app:remote", "org.example.test").onCreate());
	}

	public void testParcelDirection() {
		try { new GVariantBuilderParcel(0).readByte(); fail(); }
		catch (UnsupportedOperationException expected) { assertEquals("parcel is write-only", expected.getMessage()); }
		try { new GVariantIterParcel(0).writeByte((byte)1); fail(); }
		catch (UnsupportedOperationException expected) { assertEquals("parcel is read-only", expected.getMessage()); }
	}

	public void testBlendBackend() {
		assertFalse(new GskCanvas(0).drawsBlendMode());
		Bitmap bitmap = Bitmap.createBitmap(2, 2, Bitmap.Config.ARGB_8888);
		assertTrue(new CairoCanvas(bitmap.getSurface()).drawsBlendMode());
	}

	public void testTraceHooks() {
		// Debugger breakpoints must not require or dispatch to a live window.
		assertEquals(0, InputTrace.CLICK);
		assertEquals(1, InputTrace.LONG_CLICK);
		InputTrace.userTouch(null, InputTrace.CLICK);
		InputTrace.textChanged(null, 1);
		InputTrace.key(KeyEvent.KEYCODE_BACK, KeyEvent.ACTION_DOWN);
		InputTrace.scroll(null, -100, 100);
	}
}
