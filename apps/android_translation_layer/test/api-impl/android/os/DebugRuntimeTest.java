// SPDX-License-Identifier: GPL-3.0-only
package android.os;

import java.io.File;
import java.util.Arrays;
import java.util.Collections;
import junit.framework.TestCase;

public class DebugRuntimeTest extends TestCase {
	private static class Base {}
	private static final class Derived extends Base {}
	private volatile Object retained;

	public void testClassAndInstanceCounts() {
		assertTrue(Debug.getLoadedClassCount() > 0);
		Base[] values = {new Base(), new Derived(), new Derived()};
		retained = values;
		assertTrue(Debug.getInstanceCount(Base.class, false) >= 1);
		long[] counts = Debug.getInstanceCounts(Arrays.<Class>asList(Base.class, Derived.class), true);
		assertEquals(2, counts.length);
		assertTrue(counts[0] >= 3);
		assertTrue(counts[1] >= 2);
		assertEquals(0, Debug.getInstanceCounts(Collections.<Class>emptyList()).length);
	}

	public void testRuntimeAllocations() {
		Debug.startAllocCounting();
		try {
			Debug.resetAllCounts();
			for (int i = 0; i < 32; i++)
				retained = new byte[512];
			assertTrue(Debug.getThreadAllocCount() >= 32);
			assertTrue(Debug.getThreadAllocSize() >= 32 * 512);
			assertTrue(Debug.getGlobalAllocSize() >= 32 * 512);
			assertTrue(Debug.getGlobalAllocCount() >= 32);
			Debug.resetThreadAllocSize();
			assertTrue(Debug.getThreadAllocSize() < 32 * 512);
		} finally {
			Debug.stopAllocCounting();
		}
	}

	public void testTraceValidation() {
		try {
			Debug.startMethodTracing("/tmp/invalid", 256);
			fail();
		} catch (IllegalArgumentException expected) {}
		try {
			Debug.startMethodTracingSampling("/tmp/invalid", 4096, 0);
			fail();
		} catch (IllegalArgumentException expected) {}
	}

	public void testMethodTraceFile() throws Exception {
		File trace = File.createTempFile("debug", ".trace");
		try {
			String path = trace.getAbsolutePath();
			Debug.startMethodTracing(path.substring(0, path.length() - 6), 65536);
			try {
				assertTrue(Debug.getMethodTracingMode() != 0);
				retained = new Base();
			} finally {
				Debug.stopMethodTracing();
			}
			assertEquals(0, Debug.getMethodTracingMode());
			assertTrue(trace.length() > 0);
		} finally {
			trace.delete();
		}
	}
}
