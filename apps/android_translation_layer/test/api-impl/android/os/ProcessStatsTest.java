// SPDX-License-Identifier: GPL-3.0-only
package android.os;

import android.app.ActivityManager;
import java.io.BufferedReader;
import java.io.StringReader;
import java.nio.charset.StandardCharsets;
import junit.framework.TestCase;

public class ProcessStatsTest extends TestCase {
	public void testNativeHeap() {
		String library = System.getProperty("atl.test.process");
		if (library != null) System.load(library);
		long live = Debug.getNativeHeapAllocatedSize();
		long free = Debug.getNativeHeapFreeSize();
		long total = Debug.getNativeHeapSize();
		assertTrue(live > 0);
		assertTrue(free >= 0);
		// Background threads may allocate between samples.
		assertTrue(total > 0 && total >= Math.min(live, free));
	}

	public void testThreadPriorityIsLocalToWorker() throws Exception {
		String library = System.getProperty("atl.test.process");
		if (library != null) System.load(library);
		int original = Process.getThreadPriority(0);
		java.util.concurrent.FutureTask<Integer> task = new java.util.concurrent.FutureTask<>(() -> {
			int priority = Math.max(Process.getThreadPriority(0), Process.THREAD_PRIORITY_BACKGROUND);
			Process.setThreadPriority(priority);
			assertEquals(priority, Process.getThreadPriority(Process.myTid()));
			Process.setThreadPriority(Process.myTid(), 19);
			if ("1".equals(System.getenv("DIAMOND_APK_ENVIRONMENT"))) {
				// A background worker trying to restore its priority with a zero nice limit.
				Process.setThreadPriority(0);
				Process.setThreadPriority(Process.myTid(), -1);
				assertTrue(Process.getThreadPriority(0) >= -1);
				Process.setThreadPriority(19);
			}
			return Process.getThreadPriority(0);
		});
		new Thread(task).start();
		assertEquals(19, task.get().intValue());
		assertEquals(original, Process.getThreadPriority(0));
		try {
			Process.setThreadPriority(-1, 10);
			fail("negative tid");
		} catch (IllegalArgumentException expected) {}
	}

	public void testOwnIdentity() {
		assertEquals(android.system.Os.getuid(), Process.myUid());
		assertEquals(Process.myUid(), Process.getUidForPid(Process.myPid()));
		assertEquals(Process.myPpid(), Process.getParentPid(Process.myPid()));
		assertEquals(Process.myPid(), Process.getThreadGroupLeader(Process.myTid()));
		assertEquals(-1, Process.getUidForPid(-7));
		assertEquals(UserHandle.myUserId(), Process.myUserHandle().getIdentifier());
	}

	public void testUserAndAppRanges() {
		int uid = UserHandle.getUid(7, 10024);
		assertEquals(7, UserHandle.getUserId(uid));
		assertTrue(Process.isApplicationUid(uid));
		assertFalse(Process.isApplicationUid(0));
		assertFalse(Process.isApplicationUid(-1));
		assertFalse(Process.isApplicationUid(UserHandle.getUid(7, 20000)));
		assertEquals(uid, Process.getAppUidForSdkSandboxUid(Process.getSdkSandboxUidForAppUid(uid)));
		assertEquals(50024, UserHandle.getSharedAppGid(uid));
		assertEquals(1000, UserHandle.getSharedAppGid(1000));
		assertEquals(-1, UserHandle.getSharedAppGid(30000));
		assertTrue(UserHandle.isIsolated(UserHandle.getUid(2, 99013)));
		assertFalse(UserHandle.isIsolated(uid));
		assertEquals("u7a24", UserHandle.formatUid(uid));
		assertEquals("u7s1000", UserHandle.formatUid(UserHandle.getUid(7, 1000)));
		assertEquals("u2i13", UserHandle.formatUid(UserHandle.getUid(2, 99013)));
	}

	public void testMixedProcLine() {
		int space = Process.PROC_SPACE_TERM | Process.PROC_COMBINE;
		byte[] data = "x:15  (worker name) S \"a b\" 2.5".getBytes(StandardCharsets.UTF_8);
		int[] format = {space | Process.PROC_OUT_LONG, space | Process.PROC_PARENS | Process.PROC_OUT_STRING,
				space | Process.PROC_OUT_LONG | Process.PROC_CHAR, space | Process.PROC_QUOTES | Process.PROC_OUT_STRING,
				space | Process.PROC_OUT_FLOAT};
		String[] names = new String[4];
		long[] numbers = new long[3];
		float[] values = new float[5];
		assertTrue(Process.parseProcLine(data, 2, data.length, format, names, numbers, values));
		assertEquals(15, numbers[0]);
		assertEquals("worker name", names[1]);
		assertEquals('S', numbers[2]);
		assertEquals("a b", names[3]);
		assertEquals(2.5f, values[4], 0f);
		assertFalse(Process.parseProcLine(data, 2, 6, format, names, numbers, values));
	}

	public void testThreadListAndRam() {
		int[] pids = Process.getPids("/proc/self/task", new int[1]);
		assertNotNull(pids);
		assertTrue(java.util.Arrays.stream(pids).anyMatch(tid -> tid == Process.myTid()));
		assertTrue(Process.getTotalMemory() > 0);
		assertTrue(Process.getFreeMemory() > 0);
		ActivityManager.MemoryInfo mem = new ActivityManager.MemoryInfo();
		new ActivityManager().getMemoryInfo(mem);
		assertEquals(Process.getTotalMemory(), mem.totalMem);
		assertTrue(mem.availMem > 0 && mem.availMem <= mem.totalMem);
	}

	public void testProcessStartIsStable() {
		String lib = System.getProperty("atl.native");
		if (lib != null)
			System.load(lib);
		long start = Process.getStartElapsedRealtime();
		assertTrue(start > 0 && start <= SystemClock.elapsedRealtime());
		assertEquals(start, Process.getStartRequestedElapsedRealtime());
		assertTrue(Process.getStartUptimeMillis() <= SystemClock.uptimeMillis());
		assertEquals(Process.getStartUptimeMillis(), Process.getStartRequestedUptimeMillis());
	}

	public void testMemoryBreakdown() throws Exception {
		Debug.MemoryInfo info = Debug.MemoryInfo.parseSmaps(new BufferedReader(new StringReader(
				"1000-2000 rw-p 00000000 00:00 0  [heap]\nPss: 4 kB\nRss: 6 kB\nPrivate_Dirty: 2 kB\n" +
				"2000-3000 rw-p 00000000 00:00 0  [anon:dalvik-main space]\nPss: 7 kB\nRss: 8 kB\nSwapPss: 3 kB\n" +
				"3000-4000 r-xp 00000000 00:01 1 /path/with spaces/libtest.so (deleted)\n" +
				"Private_Clean: 1 kB\nShared_Clean: 8 kB\nShared_Dirty: 2 kB\nPss: 6 kB\nRss: 11 kB\n")));
		assertEquals(4, info.nativePss);
		assertEquals(7, info.dalvikPss);
		assertEquals(6, info.getOtherPss(Debug.MemoryInfo.OTHER_SO));
		assertEquals(5, info.getTotalSwappablePss());
		assertEquals(20, info.getTotalPss());
		assertEquals(25, info.getTotalRss());
		assertTrue(info.hasSwappedOutPss());
		assertEquals(3, info.getTotalUss());
	}

	public void testMemoryForRequestedPids() {
		Debug.MemoryInfo[] results = new ActivityManager().getProcessMemoryInfo(new int[]{Process.myPid(), -1});
		assertEquals(2, results.length);
		assertTrue(results[0].getTotalRss() > 0);
		assertTrue(results[0].getTotalPss() > 0);
		assertEquals(0, results[1].getTotalRss());
		assertTrue(Debug.getRss() > 0);
		assertTrue(Process.getPss(Process.myPid()) > 0);
		assertEquals(-1, Process.getPss(-1));
	}
}
