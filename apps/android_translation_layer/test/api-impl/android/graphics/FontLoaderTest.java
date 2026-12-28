// SPDX-License-Identifier: GPL-3.0-only
package android.graphics;

import java.io.File;
import java.nio.ByteBuffer;
import junit.framework.TestCase;

public class FontLoaderTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	public void testInvalidInputAndAbort() {
		FontFamily family = new FontFamily();
		assertFalse(family.addFontFromBuffer(ByteBuffer.allocate(0), 0, null, -1, -1));
		assertFalse(family.freeze());
		FontFamily discarded = new FontFamily();
		discarded.abortCreation();
		try { discarded.freeze(); fail(); } catch (IllegalStateException expected) {}
	}

	public void testApplicationFont() {
		String file = System.getProperty("atl.test.font");
		if (file == null) return;
		assertTrue(new File(file).isFile());
		FontFamily family = new FontFamily();
		family.addFontWeightStyle(file, 600, true);
		assertTrue(family.freeze());
		Typeface face = Typeface.createFromFamiliesWithDefault(new FontFamily[]{family});
		assertTrue(face.isItalic());
		assertEquals(600, face.getWeight());
	}
}
