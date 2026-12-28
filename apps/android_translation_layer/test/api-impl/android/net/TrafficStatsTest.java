// SPDX-License-Identifier: GPL-3.0-only
package android.net;

import dalvik.system.SocketTagger;
import java.io.BufferedReader;
import java.io.FileDescriptor;
import java.io.StringReader;
import junit.framework.TestCase;

public class TrafficStatsTest extends TestCase {
	private static final String SAMPLE =
			"Inter-| Receive | Transmit\n" +
			"      lo: 900 90 0 0 0 0 0 0 900 90 0 0 0 0 0 0\n" +
			"   wlan0: 4294967296 10 1 2 3 4 5 6 200 20 0 0 0 0 0 0\n" +
			"rmnet0: 300 30 0 0 0 0 0 0 400 40 0 0 0 0 0 0\n";

	private static long counter(String data, String name, boolean mobile, int column) throws Exception {
		return TrafficStats.readCounter(new BufferedReader(new StringReader(data)), name, mobile, column);
	}

	public void testCounters() throws Exception {
		assertEquals(4294967596L, counter(SAMPLE, null, false, 0));
		assertEquals(600L, counter(SAMPLE, null, false, 8));
		assertEquals(40L, counter(SAMPLE, null, true, 9));
		assertEquals(10L, counter(SAMPLE, "wlan0", false, 1));
		assertEquals(900L, counter(SAMPLE, "lo", false, 0));
		assertEquals(-1L, counter(SAMPLE, "wlan", false, 8));
		assertEquals(-1L, counter(SAMPLE, "../../etc", false, 8));
		assertEquals(-1L, counter("eth0: 100", null, false, 0));
		assertEquals(-1L, counter(SAMPLE.replace("300", "bad"), null, false, 0));
		assertEquals(-1L, counter(SAMPLE.replace("300", "9223372036854775807"), null, false, 0));
		assertEquals(-1L, counter(SAMPLE.replace("rmnet", "eth"), null, true, 0));
	}

	public void testIndependentThreadTags() throws Exception {
		TrafficStats.clearThreadStatsTag();
		try {
			assertEquals(-1, TrafficStats.getAndSetThreadStatsTag(20));
			int[] tags = new int[2];
			Thread other = new Thread(() -> {
				tags[0] = TrafficStats.getAndSetThreadStatsTag(10);
				tags[1] = TrafficStats.getThreadStatsTag();
			});
			other.start();
			other.join();
			assertEquals(-1, tags[0]);
			assertEquals(10, tags[1]);
			assertEquals(20, TrafficStats.getThreadStatsTag());
		} finally {
			TrafficStats.clearThreadStatsTag();
		}
		assertEquals(-1, TrafficStats.getThreadStatsTag());
	}

	public void testUidTotalsDoNotLeakSharedInterfaceTraffic() {
		int uid = android.os.Process.myUid();
		for (int user : new int[] {uid, uid + 1}) {
			assertEquals(-1L, TrafficStats.getUidRxBytes(user));
			assertEquals(-1L, TrafficStats.getUidTxBytes(user));
			assertEquals(-1L, TrafficStats.getUidRxPackets(user));
			assertEquals(-1L, TrafficStats.getUidTxPackets(user));
		}
	}

	public void testOperationCountsAcrossThreadsAndTags() throws Exception {
		int prior = TrafficStats.getAndSetThreadStatsTag(17);
		try {
			long a = TrafficStats.getOperationCount(17);
			long b = TrafficStats.getOperationCount(23);
			Thread other = new Thread(() -> {
				TrafficStats.setThreadStatsTag(23);
				TrafficStats.incrementOperationCount(6);
				TrafficStats.incrementOperationCount(17, 2);
			});
			other.start();
			TrafficStats.incrementOperationCount(Integer.MAX_VALUE);
			other.join();
			try { TrafficStats.incrementOperationCount(-1); fail(); } catch (IllegalArgumentException expected) {}
			try { TrafficStats.incrementOperationCount(0, 1); fail(); } catch (IllegalArgumentException expected) {}
			assertEquals(a + Integer.MAX_VALUE + 2L, TrafficStats.getOperationCount(17));
			assertEquals(b + 6L, TrafficStats.getOperationCount(23));
		} finally {
			TrafficStats.setThreadStatsTag(prior);
		}
	}

	public void testDescriptorDispatch() throws Exception {
		SocketTagger saved = SocketTagger.get();
		FileDescriptor[] calls = new FileDescriptor[2];
		try {
			SocketTagger.set(new SocketTagger() {
				public void tag(FileDescriptor fd) { calls[0] = fd; }
				public void untag(FileDescriptor fd) { calls[1] = fd; }
			});
			FileDescriptor fd = new FileDescriptor();
			TrafficStats.tagFileDescriptor(fd);
			TrafficStats.untagFileDescriptor(fd);
			assertSame(fd, calls[0]);
			assertSame(fd, calls[1]);
		} finally {
			SocketTagger.set(saved);
		}
	}
}
