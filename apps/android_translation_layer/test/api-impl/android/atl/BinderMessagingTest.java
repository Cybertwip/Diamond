// SPDX-License-Identifier: GPL-3.0-only
package android.atl;

import android.os.*;
import android.system.Os;
import android.system.OsConstants;
import java.io.FileDescriptor;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

public class BinderMessagingTest extends TestCase {
	private HandlerThread thread;
	private Handler handler;
	private final CountDownLatch received = new CountDownLatch(1);
	private int value;

	@Override protected void setUp() {
		String lib = System.getProperty("atl.activity.native");
		if (lib != null) System.load(lib);
		thread = new HandlerThread("messenger-test");
		thread.start();
		handler = new Handler(thread.getLooper(), msg -> {
			value = msg.what;
			received.countDown();
			return true;
		});
	}

	@Override protected void tearDown() throws Exception {
		thread.quit();
		thread.join(3000);
	}

	public void testStableBinderAndLocalParcel() throws Exception {
		Messenger first = new Messenger(handler);
		Messenger second = new Messenger(handler);
		assertSame(first.getBinder(), second.getBinder());
		assertEquals(first, second);
		assertEquals(first.hashCode(), second.hashCode());
		assertFalse(first.equals(null));
		assertFalse(first.equals(new Messenger(new Handler(thread.getLooper()))));
		Parcel p = Parcel.obtain();
		try {
			first.writeToParcel(p, 0);
			p.setDataPosition(0);
			Messenger copy = Messenger.CREATOR.createFromParcel(p);
			assertEquals(first, copy);
			copy.send(Message.obtain(null, 123));
			assertTrue(received.await(5, TimeUnit.SECONDS));
			assertEquals(123, value);
		} finally { p.recycle(); }
	}

	public void testRemoteDeliveryAndCounters() throws Exception {
		int[] pair = ATLBinderConnection.nativeSocketPair();
		int pid = android.os.Process.myPid();
		int local = Debug.getBinderLocalObjectCount(), proxies = Debug.getBinderProxyObjectCount();
		int deaths = Debug.getBinderDeathObjectCount();
		CountDownLatch ended = new CountDownLatch(2);
		new ATLBinderConnection(pair[0], pid, new Messenger(handler).getBinder(), c -> ended.countDown());
		ATLBinderConnection client = new ATLBinderConnection(pair[1], pid, null, c -> ended.countDown());
		try {
			IBinder target = client.getContextObject();
			assertEquals(local + 1, Debug.getBinderLocalObjectCount());
			assertEquals(proxies + 1, Debug.getBinderProxyObjectCount());
			IBinder.DeathRecipient listener = () -> {};
			target.linkToDeath(listener, 0);
			assertEquals(deaths + 1, Debug.getBinderDeathObjectCount());
			assertTrue(target.unlinkToDeath(listener, 0));
			assertEquals(deaths, Debug.getBinderDeathObjectCount());
			int sent = Debug.getBinderSentTransactions(), incoming = Debug.getBinderReceivedTransactions();
			new Messenger(target).send(Message.obtain(null, 29));
			assertTrue(received.await(6, TimeUnit.SECONDS));
			assertEquals(29, value);
			assertTrue(Debug.getBinderSentTransactions() > sent);
			assertTrue(Debug.getBinderReceivedTransactions() > incoming);
		} finally {
			FileDescriptor fd = new FileDescriptor();
			fd.setInt$(pair[1]);
			Os.shutdown(fd, OsConstants.SHUT_RDWR);
			assertTrue(ended.await(5, TimeUnit.SECONDS));
		}
		assertEquals(local, Debug.getBinderLocalObjectCount());
		assertEquals(proxies, Debug.getBinderProxyObjectCount());
	}

	public void testRemoteDumpOwnsOnlyTheReceivedDescriptor() throws Exception {
		int[] pair = ATLBinderConnection.nativeSocketPair();
		int pid = android.os.Process.myPid();
		CountDownLatch ended = new CountDownLatch(2);
		Binder source = new Binder("diagnostics") {
			@Override protected void dump(FileDescriptor fd, java.io.PrintWriter out, String[] args) {
				out.print(args[0]);
			}
		};
		new ATLBinderConnection(pair[0], pid, source, c -> ended.countDown());
		ATLBinderConnection client = new ATLBinderConnection(pair[1], pid, null, c -> ended.countDown());
		try {
			IBinder remote = client.getContextObject();
			assertEquals("diagnostics", remote.getInterfaceDescriptor());
			for (boolean async : new boolean[] {false, true}) {
				ParcelFileDescriptor[] pipe = ParcelFileDescriptor.createPipe();
				try (ParcelFileDescriptor input = pipe[0]; ParcelFileDescriptor output = pipe[1]) {
					if (async) remote.dumpAsync(output.getFileDescriptor(), new String[]{"B"});
					else remote.dump(output.getFileDescriptor(), new String[]{"A"});
					assertTrue(output.getFileDescriptor().valid());
					output.close();
					byte[] bytes = new byte[2];
					assertEquals(1, Os.read(input.getFileDescriptor(), bytes, 0, bytes.length));
					assertEquals(async ? 'B' : 'A', (int)bytes[0]);
					assertEquals(0, Os.read(input.getFileDescriptor(), bytes, 0, bytes.length));
				}
			}
		} finally {
			FileDescriptor fd = new FileDescriptor();
			fd.setInt$(pair[1]);
			Os.shutdown(fd, OsConstants.SHUT_RDWR);
			assertTrue(ended.await(5, TimeUnit.SECONDS));
		}
	}
}
