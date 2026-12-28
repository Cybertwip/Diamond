// SPDX-License-Identifier: GPL-3.0-only
package android.widget;

import junit.framework.TestCase;

public class MagnifierTest extends TestCase {
	public void testVisibleRegionClipping() {
		assertEquals(22, Magnifier.sourceStart(28, 12, 100, 10, 60));
		assertEquals(10, Magnifier.sourceStart(-5, 12, 100, 10, 60));
		assertEquals(48, Magnifier.sourceStart(97, 12, 100, 10, 60));
		assertEquals(87, Magnifier.sourceStart(106, 13, 100, 0, 108));
		assertEquals(0, Magnifier.sourceStart(0, 13, 100, -4, 100));
	}

	public void testRegionSmallerThanSource() {
		assertEquals(15, Magnifier.sourceStart(18, 20, 100, 15, 18));
		assertEquals(80, Magnifier.sourceStart(98, 20, 100, 96, 99));
		assertEquals(0, Magnifier.sourceStart(50, 100, 100, 48, 65));
	}
}
