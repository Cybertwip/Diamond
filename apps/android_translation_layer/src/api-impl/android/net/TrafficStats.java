package android.net;

import dalvik.system.SocketTagger;
import java.io.BufferedReader;
import java.io.FileDescriptor;
import java.io.FileReader;
import java.io.IOException;
import java.net.DatagramSocket;
import java.net.Socket;
import java.net.SocketException;
import java.util.HashMap;
import java.util.Objects;
import java.util.StringTokenizer;

public class TrafficStats {
	public static final int UNSUPPORTED = -1;
	public static final int TAG_SYSTEM_DOWNLOAD = 0xFFFFFF01;

	private static final ThreadLocal<Integer> sThreadTag = ThreadLocal.withInitial(() -> -1);
	private static final ThreadLocal<Integer> sThreadUid = ThreadLocal.withInitial(() -> -1);

	public static void setThreadStatsTag(int tag) { sThreadTag.set(tag); }
	public static int getThreadStatsTag() { return sThreadTag.get(); }
	public static int getAndSetThreadStatsTag(int tag) {
		int previous = getThreadStatsTag();
		setThreadStatsTag(tag);
		return previous;
	}
	public static void clearThreadStatsTag() { sThreadTag.remove(); }
	public static void setThreadStatsUid(int uid) { sThreadUid.set(uid); }
	public static int getThreadStatsUid() { return sThreadUid.get(); }
	public static void clearThreadStatsUid() { sThreadUid.remove(); }

	public static void tagSocket(Socket socket) throws SocketException { SocketTagger.get().tag(socket); }
	public static void untagSocket(Socket socket) throws SocketException { SocketTagger.get().untag(socket); }
	public static void tagDatagramSocket(DatagramSocket socket) throws SocketException { SocketTagger.get().tag(socket); }
	public static void untagDatagramSocket(DatagramSocket socket) throws SocketException { SocketTagger.get().untag(socket); }
	public static void tagFileDescriptor(FileDescriptor fd) throws IOException { SocketTagger.get().tag(fd); }
	public static void untagFileDescriptor(FileDescriptor fd) throws IOException { SocketTagger.get().untag(fd); }

	/* /proc/net/dev has eight receive columns followed by eight transmit columns.
	 * Match the exact name in the table, never interpolate app input into a path. */
	private static final int RX_BYTES = 0, RX_PACKETS = 1, TX_BYTES = 8, TX_PACKETS = 9;

	private static long counter(String iface, boolean mobile, int column) {
		try (BufferedReader input = new BufferedReader(new FileReader("/proc/net/dev"))) {
			return readCounter(input, iface, mobile, column);
		} catch (IOException | SecurityException e) {
			return UNSUPPORTED;
		}
	}

	static long readCounter(BufferedReader input, String iface, boolean mobile, int column) throws IOException {
		boolean found = false;
		long sum = 0;
		for (String line; (line = input.readLine()) != null;) {
			int separator = line.lastIndexOf(':');
			if (separator < 0)
				continue;
			String name = line.substring(0, separator).trim();
			if (name.isEmpty() || (iface != null ? !name.equals(iface) : name.equals("lo")))
				continue;
			// ATL has no telephony service. Only include known cellular data devices.
			if (mobile && !(name.startsWith("rmnet") || name.startsWith("ccmni") || name.startsWith("wwan")))
				continue;
			StringTokenizer fields = new StringTokenizer(line.substring(separator + 1));
			if (fields.countTokens() < 16)
				return UNSUPPORTED;
			for (int i = 0; i < column; ++i)
				fields.nextToken();
			try {
				long value = Long.parseLong(fields.nextToken());
				if (value < 0 || value > Long.MAX_VALUE - sum)
					return UNSUPPORTED;
				sum += value;
				found = true;
			} catch (NumberFormatException e) {
				return UNSUPPORTED;
			}
		}
		return found ? sum : UNSUPPORTED;
	}

	public static long getRxBytes(String iface) { return counter(Objects.requireNonNull(iface), false, RX_BYTES); }
	public static long getRxPackets(String iface) { return counter(Objects.requireNonNull(iface), false, RX_PACKETS); }
	public static long getTxBytes(String iface) { return counter(Objects.requireNonNull(iface), false, TX_BYTES); }
	public static long getTxPackets(String iface) { return counter(Objects.requireNonNull(iface), false, TX_PACKETS); }
	public static long getTotalTxBytes() { return counter(null, false, TX_BYTES); }
	public static long getTotalRxBytes() { return counter(null, false, RX_BYTES); }
	public static long getTotalTxPackets() { return counter(null, false, TX_PACKETS); }
	public static long getTotalRxPackets() { return counter(null, false, RX_PACKETS); }
	public static long getMobileTxBytes() { return counter(null, true, TX_BYTES); }
	public static long getMobileRxBytes() { return counter(null, true, RX_BYTES); }
	public static long getMobileTxPackets() { return counter(null, true, TX_PACKETS); }
	public static long getMobileRxPackets() { return counter(null, true, RX_PACKETS); }

	/* The host's UID may cover several apps. It cannot provide Android per-app accounting. */
	public static long getUidRxBytes(int uid) { return UNSUPPORTED; }
	public static long getUidTxBytes(int uid) { return UNSUPPORTED; }
	public static long getUidTxPackets(int uid) { return UNSUPPORTED; }
	public static long getUidRxPackets(int uid) { return UNSUPPORTED; }
	public static long getUidTcpTxBytes(int uid) { return UNSUPPORTED; }
	public static long getUidTcpRxBytes(int uid) { return UNSUPPORTED; }
	public static long getUidUdpTxBytes(int uid) { return UNSUPPORTED; }
	public static long getUidUdpRxBytes(int uid) { return UNSUPPORTED; }
	public static long getUidTcpRxSegments(int uid) { return UNSUPPORTED; }
	public static long getUidTcpTxSegments(int uid) { return UNSUPPORTED; }
	public static long getUidUdpRxPackets(int uid) { return UNSUPPORTED; }
	public static long getUidUdpTxPackets(int uid) { return UNSUPPORTED; }

	/* Android charges operations to the calling app, even with a thread UID override.
	 * ATL runs one app per process, so keep tag totals local. They do not imply any
	 * number of bytes or packets on a shared interface. */
	private static final HashMap<Integer, Long> sOperations = new HashMap<>();

	public static void incrementOperationCount(int operationCount) {
		incrementOperationCount(getThreadStatsTag(), operationCount);
	}

	public static void incrementOperationCount(int tag, int operationCount) {
		if (operationCount < 0) throw new IllegalArgumentException("operation count can only be incremented");
		if (tag == 0) throw new IllegalArgumentException("operation count must have specific tag");
		if (operationCount == 0) return;
		synchronized (sOperations) {
			sOperations.merge(tag, (long) operationCount, Long::sum);
		}
	}

	static long getOperationCount(int tag) {
		synchronized (sOperations) {
			return sOperations.getOrDefault(tag, 0L);
		}
	}
}
