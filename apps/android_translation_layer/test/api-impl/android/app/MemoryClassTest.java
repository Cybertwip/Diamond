// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.os.SystemProperties;
import junit.framework.TestCase;

/** Run with -Ddalvik.vm.heapgrowthlimit=256m -Ddalvik.vm.heapsize=512m -Dro.config.low_ram=true
 * to exercise the Diamond handheld profile, or without properties to test standalone ART. */
public class MemoryClassTest extends TestCase {
	public void testHeapSizes() {
		ActivityManager manager = new ActivityManager();
		String limit = System.getProperty("dalvik.vm.heapgrowthlimit");
		String size = System.getProperty("dalvik.vm.heapsize");
		int large = size == null ? (int)(Runtime.getRuntime().maxMemory() >> 20)
				: Integer.parseInt(size.substring(0, size.length() - 1));
		assertEquals(large, manager.getLargeMemoryClass());
		assertEquals(limit == null ? large : Integer.parseInt(limit.substring(0, limit.length() - 1)),
				manager.getMemoryClass());
	}

	public void testLowRamProfile() {
		boolean lowRam = Boolean.getBoolean("ro.config.low_ram");
		assertEquals(lowRam, SystemProperties.getBoolean("ro.config.low_ram", false));
		assertEquals(lowRam, ActivityManager.isLowRamDeviceStatic());
		assertEquals(lowRam, new ActivityManager().isLowRamDevice());
	}
}
