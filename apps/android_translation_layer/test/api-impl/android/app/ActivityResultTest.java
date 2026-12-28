// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.IntentSender;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import android.system.ErrnoException;
import android.system.OsConstants;
import java.io.FileDescriptor;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.function.BooleanSupplier;
import junit.framework.TestCase;

public class ActivityResultTest extends TestCase {
	private static class Host extends Activity {
		final ArrayList<Integer> tokens = new ArrayList<>();
		final ArrayList<String> events = new ArrayList<>();
		Intent lastData;

		@Override public String getPackageName() { return "test.host"; }
		@Override public ApplicationInfo getApplicationInfo() {
			ApplicationInfo info = new ApplicationInfo();
			info.targetSdkVersion = 36;
			return info;
		}
		@Override public int checkSelfPermission(String permission) { return "allowed".equals(permission) ? 0 : -1; }
		@Override public void nativeFileChooser(int action, String[] types, String name, String folder,
				boolean multiple, int token) {
			tokens.add(token);
		}
		@Override public void nativePickImages(String[] types, int max, int token) {
			tokens.add(token);
		}
		@Override protected void onActivityResult(int code, int result, Intent data) {
			lastData = data;
			events.add("host:" + code + ":" + result);
		}
		@Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
			events.add("permission:" + code);
		}
	}

	private Host host;
	private FragmentManagerImpl fragments;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		attachHost(new Host());
	}

	private void attachHost(Host activity) {
		host = activity;
		host.mFragments.attachHost(null);
		fragments = (FragmentManagerImpl)host.getFragmentManager();
	}

	private Fragment attach(String name) {
		Fragment fragment = new Fragment() {
			@Override public void onActivityResult(int code, int result, Intent data) {
				host.events.add(name + ":" + code + ":" + result);
			}
			@Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
				host.events.add(name + ":" + permissions[0] + ":" + results[0]);
			}
		};
		fragments.makeActive(fragment);
		fragment.mHost = fragments.mHost;
		return fragment;
	}

	// Pump the real main-thread queue through an end marker, without sleeping.
	private void drain() throws Exception {
		boolean[] end = {false};
		host.mHandler.post(() -> end[0] = true);
		pumpUntil(() -> end[0]);
	}

	private void pumpUntil(BooleanSupplier done) throws Exception {
		Method next = MessageQueue.class.getDeclaredMethod("next");
		next.setAccessible(true);
		Runnable timeout = () -> fail("No result arrived before the timeout");
		host.mHandler.postDelayed(timeout, 10000);
		try {
			while (!done.getAsBoolean()) {
				Message msg = (Message)next.invoke(Looper.myQueue());
				msg.getTarget().dispatchMessage(msg);
			}
		} finally {
			host.mHandler.removeCallbacks(timeout);
		}
	}

	public void testPickersWithIdenticalCodesFinishOutOfOrder() throws Exception {
		Fragment one = attach("one"), two = attach("two");
		Intent open = new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("text/plain");
		one.startActivityForResult(Intent.createChooser(open, "Pick"), 7);
		two.startActivityForResult(open, 7);
		host.startActivityForResult(open, 7);
		assertEquals(3, host.tokens.size());
		assertFalse(host.tokens.get(0).equals(host.tokens.get(1)));
		for (int index : new int[]{1, 2, 0, 1})
			host.fileChooserResultCallback(host.tokens.get(index), null);
		assertTrue(host.events.isEmpty());
		drain();
		assertEquals(Arrays.asList("two:7:0", "host:7:0", "one:7:0"), host.events);
	}

	public void testDetachedFragmentAndNegativeCodesHaveNoFallback() throws Exception {
		Fragment fragment = attach("removed");
		Intent open = new Intent(Intent.ACTION_OPEN_DOCUMENT);
		fragment.startActivityForResult(open, 4);
		host.startActivityForResult(open, -1);
		fragments.mActive.remove(fragment.mIndex);
		for (int token : host.tokens)
			host.fileChooserResultCallback(token, null);
		drain();
		assertTrue(host.events.isEmpty());
	}

	public void testPhotoAndPermissionRequestsKeepTheirOwnRecipients() throws Exception {
		Fragment one = attach("one"), two = attach("two");
		String[] requested = {"allowed"};
		one.requestPermissions(requested, 0);
		requested[0] = "denied";
		two.requestPermissions(requested, 0);
		host.requestPermissions(requested, 0);
		one.startActivityForResult(new Intent(android.provider.MediaStore.ACTION_PICK_IMAGES), 0);
		host.pickImagesResultCallback(host.tokens.get(0), 1, new String[0]);
		drain();
		assertEquals(Arrays.asList("one:allowed:0", "two:denied:-1", "permission:0", "one:0:0"), host.events);
	}

	public void testPausedResultsSurviveRelaunchAndDeliverOnce() throws Exception {
		Host old = host;
		Fragment first = attach("old");
		Field paused = Activity.class.getDeclaredField("paused");
		paused.setAccessible(true);
		paused.setBoolean(old, true);
		first.requestPermissions(new String[]{"allowed"}, 6);
		first.startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT), 6);
		old.startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT), 6);
		old.fileChooserResultCallback(old.tokens.get(0), null);
		drain();
		assertTrue(old.events.isEmpty());

		attachHost(new Host());
		assertEquals(first.mWho, attach("restored").mWho);
		old.transferResultsTo(host);
		Method deliver = Activity.class.getDeclaredMethod("performDeliverResults");
		deliver.setAccessible(true);
		deliver.invoke(host);
		deliver.invoke(host);
		assertEquals(Arrays.asList("restored:allowed:0", "restored:6:0"), host.events);
		old.fileChooserResultCallback(old.tokens.get(1), new String[]{"file:///tmp/result.txt"});
		drain();
		assertEquals(Arrays.asList("restored:allowed:0", "restored:6:0", "host:6:-1"), host.events);
		assertEquals("content", host.lastData.getData().getScheme());
		assertTrue(old.events.isEmpty());
	}

	public void testDestroyedHostDropsAlreadyPostedResult() throws Exception {
		host.requestPermissions(new String[]{"denied"}, 3);
		host.startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT), 3);
		host.fileChooserResultCallback(host.tokens.get(0), null);
		host.destroyed = true;
		drain();
		assertTrue(host.events.isEmpty());
	}

	public void testPendingResultIdentityAndCancellation() throws Exception {
		Intent original = new Intent("install").putExtra("id", 1);
		int flags = PendingIntent.FLAG_MUTABLE;
		PendingIntent receipt = host.createPendingResult(9, original, flags);
		assertSame(receipt, host.createPendingResult(9, new Intent("install"), flags | PendingIntent.FLAG_NO_CREATE));
		assertNull(new Host().createPendingResult(9, original, flags | PendingIntent.FLAG_NO_CREATE));
		Host old = host;
		attachHost(new Host());
		old.transferResultsTo(host);
		assertSame(receipt, host.createPendingResult(9, original.putExtra("id", 2), flags | PendingIntent.FLAG_UPDATE_CURRENT));
		receipt.getIntent().putExtra("id", 3);
		receipt.send(host, 4, new Intent().putExtra("id", 5).putExtra("status", 6));
		drain();
		assertEquals(Arrays.asList("host:9:4"), host.events);
		assertTrue(old.events.isEmpty());
		assertEquals(2, host.lastData.getIntExtra("id", -1));
		assertEquals(6, host.lastData.getIntExtra("status", -1));
		assertFalse(receipt.getIntent().hasExtra("status"));
		PendingIntent replacement = host.createPendingResult(9, original, flags | PendingIntent.FLAG_CANCEL_CURRENT);
		assertNotSame(receipt, replacement);
		try {
			receipt.send();
			fail("Canceled result sent");
		} catch (PendingIntent.CanceledException expected) {}
		receipt.cancel();
		assertSame(replacement, host.createPendingResult(9, original, flags | PendingIntent.FLAG_NO_CREATE));
		replacement.cancel();
		assertNull(host.createPendingResult(9, original, flags | PendingIntent.FLAG_NO_CREATE));
	}

	public void testImmutableSenderCompletionAndOneShot() throws Exception {
		Intent data = new Intent("receipt").putExtra("id", 7);
		int flags = PendingIntent.FLAG_ONE_SHOT | PendingIntent.FLAG_IMMUTABLE;
		PendingIntent receipt = host.createPendingResult(1, data, flags);
		data.putExtra("id", 8);
		IntentSender sender = receipt.getIntentSender();
		ArrayList<Runnable> callbacks = new ArrayList<>();
		sender.sendIntent(host, 12, new Intent("other").putExtra("status", 42), null, null,
		    callbacks::add, (source, sent, code, result, extras) -> {
			    assertSame(sender, source);
			    assertEquals(0, code);
			    assertEquals("receipt", sent.getAction());
			    assertFalse(sent.hasExtra("status"));
			    sent.putExtra("id", 9);
		    });
		assertEquals(1, callbacks.size());
		callbacks.get(0).run();
		assertNull(host.createPendingResult(1, data, flags | PendingIntent.FLAG_NO_CREATE));
		try {
			sender.sendIntent(host, 13, null, (s, i, c, r, b) -> fail("Canceled sender completed"), null);
			fail("One-shot result delivered twice");
		} catch (IntentSender.SendIntentException expected) {}
		drain();
		assertEquals(Arrays.asList("host:1:12"), host.events);
		assertEquals(7, host.lastData.getIntExtra("id", -1));
		assertFalse(host.lastData.hasExtra("status"));
	}

	public void testFragmentIntentSenderAndConsumedToken() throws Exception {
		Fragment fragment = attach("fragment");
		Intent open = new Intent(Intent.ACTION_OPEN_DOCUMENT);
		PendingIntent pick = PendingIntent.getActivity(host, 90, open, PendingIntent.FLAG_ONE_SHOT | PendingIntent.FLAG_MUTABLE);
		fragment.startIntentSenderForResult(pick.getIntentSender(), 10, null, 0, 0, 0, null);
		try {
			host.startIntentSenderForResult(pick.getIntentSender(), 11, null, 0, 0, 0);
			fail("Consumed token launched again");
		} catch (IntentSender.SendIntentException expected) {}
		assertEquals(1, host.tokens.size());
		host.fileChooserResultCallback(host.tokens.get(0), null);
		drain();
		assertEquals(Arrays.asList("fragment:10:0"), host.events);
	}

	public void testHandlerReceivesCompletionAfterDelivery() throws Exception {
		IntentSender sender = host.createPendingResult(21, new Intent("test"), PendingIntent.FLAG_MUTABLE).getIntentSender();
		sender.sendIntent(host, 3, new Intent().putExtra("status", 4), (source, sent, code, message, extras) -> {
			assertSame(sender, source);
			assertEquals(4, sent.getIntExtra("status", -1));
			host.events.add("complete");
		}, host.mHandler);
		assertTrue(host.events.isEmpty());
		drain();
		assertEquals(Arrays.asList("host:21:3", "complete"), host.events);
	}

	public void testSenderFillsMissingFieldsAndPreservesGrantFlags() throws Exception {
		Intent original = new Intent("creator").addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
		PendingIntent token = PendingIntent.getActivity(host, 91, original, PendingIntent.FLAG_MUTABLE);
		int mask = Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK;
		Intent sent = token.prepareIntent(new Intent("sender").setType("text/plain"), mask,
		    Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
		assertEquals("creator", sent.getAction());
		assertEquals("text/plain", sent.getType());
		assertEquals(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK, sent.getFlags());
		assertNull(token.getIntent().getType());
		assertEquals(Intent.FLAG_GRANT_READ_URI_PERMISSION, token.getIntent().getFlags());
		token.cancel();
	}

	public void testServiceKindsHaveDistinctTokens() {
		Intent service = new Intent("download");
		PendingIntent normal = PendingIntent.getService(host, 1, service, 0);
		PendingIntent foreground = PendingIntent.getForegroundService(host, 1, service, 0);
		assertNotSame(normal, foreground);
		assertTrue(normal.isService());
		assertFalse(normal.isForegroundService());
		assertFalse(foreground.isService());
		assertTrue(foreground.isForegroundService());
		normal.cancel();
		foreground.cancel();
	}

	public void testInstallerResumesInsidePreallocatedApk() throws Exception {
		PackageInstaller installer = new PackageInstaller("test.host");
		int id = installer.createSession(new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL));
		try (PackageInstaller.Session session = installer.openSession(id)) {
			try (OutputStream first = session.openWrite("base.apk", 0, 8)) {
				first.write(new byte[]{1, 2, 3, 4});
				session.fsync(first);
			}
			try (InputStream in = session.openRead("base.apk")) {
				assertEquals(8, in.available());
			}
			try (OutputStream resumed = session.openWrite("base.apk", 2, 8)) {
				resumed.write(new byte[]{5, 6, 7, 8, 9, 10});
			}
			try (OutputStream split = session.openWrite("split.apk", 0, -1)) {
				split.write(11);
			}
			try (InputStream in = session.openRead("base.apk")) {
				for (int value : new int[]{1, 2, 5, 6, 7, 8, 9, 10})
					assertEquals(value, in.read());
				assertEquals(-1, in.read());
			}
			try (InputStream in = session.openRead("split.apk")) {
				assertEquals(11, in.read());
				assertEquals(-1, in.read());
			}
		} finally {
			installer.abandonSession(id);
		}
	}

	public void testInstallerOnlyFallsBackForUnsupportedReservation() throws Exception {
		PackageInstaller installer = new PackageInstaller("test.host");
		int id = installer.createSession(new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL));
		libcore.io.Os original = libcore.io.Libcore.os;
		try (PackageInstaller.Session session = installer.openSession(id)) {
			for (int errno : new int[] { OsConstants.EOPNOTSUPP, OsConstants.ENOSYS, OsConstants.ENOSPC, OsConstants.EIO }) {
				libcore.io.Libcore.os = new libcore.io.ForwardingOs(original) {
					@Override public void posix_fallocate(FileDescriptor fd, long offset, long length) throws ErrnoException {
						throw new ErrnoException("posix_fallocate", errno);
					}
				};
				if (errno == OsConstants.ENOSPC || errno == OsConstants.EIO) {
					try (OutputStream ignored = session.openWrite("base.apk", 0, 8)) {
						fail();
					} catch (IOException expected) {
						assertEquals(errno, ((ErrnoException)expected.getCause()).errno);
					}
					continue;
				}
				try (OutputStream output = session.openWrite("base.apk", 2, 4)) {
					output.write(17);
				}
				try (InputStream input = session.openRead("base.apk")) {
					assertEquals(4, input.available());
					assertEquals(2, input.skip(2));
					assertEquals(17, input.read());
				}
			}
		} finally {
			libcore.io.Libcore.os = original;
			installer.abandonSession(id);
		}
	}

	public void testInstallerRejectsOpenWriterAcrossSessionHandles() throws Exception {
		PackageInstaller installer = new PackageInstaller("test.host");
		int id = installer.createSession(new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL));
		PendingIntent status = host.createPendingResult(18, new Intent("status"), PendingIntent.FLAG_MUTABLE);
		try (PackageInstaller.Session first = installer.openSession(id);
		     PackageInstaller.Session second = installer.openSession(id);
		     OutputStream writer = first.openWrite("base.apk", 0, -1)) {
			try {
				second.commit(status.getIntentSender());
				fail();
			} catch (SecurityException expected) {}
			writer.write(42);
			second.abandon();
			try {
				writer.write(43);
				fail();
			} catch (IOException expected) {}
			assertNull(installer.getSessionInfo(id));
		} finally {
			status.cancel();
			if (installer.getSessionInfo(id) != null)
				installer.abandonSession(id);
		}
	}

	public void testFailedPreallocationDoesNotStrandSession() throws Exception {
		PackageInstaller installer = new PackageInstaller("test.host");
		int id = installer.createSession(new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL));
		PendingIntent status = host.createPendingResult(19, new Intent("status"), PendingIntent.FLAG_MUTABLE);
		try (PackageInstaller.Session session = installer.openSession(id)) {
			try (OutputStream ignored = session.openWrite("base.apk", 0, Long.MAX_VALUE)) {
				fail();
			} catch (IOException expected) {}
			try (OutputStream out = session.openWrite("base.apk", 0, 1)) {
				out.write(7);
			}
			session.commit(status.getIntentSender());
			session.abandon();
			pumpUntil(() -> !host.events.isEmpty());
			assertEquals(PackageInstaller.STATUS_FAILURE_ABORTED, host.lastData.getIntExtra(PackageInstaller.EXTRA_STATUS, 99));
		} finally {
			status.cancel();
			if (installer.getSessionInfo(id) != null)
				installer.abandonSession(id);
		}
	}

	// No APK is staged. The real session must report the error without invoking an installer.
	public void testInstallerStatusSurvivesConfirmation() throws Exception {
		PackageInstaller installer = new PackageInstaller("test.host");
		PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
		params.setAppPackageName("test.payload");
		int id = installer.createSession(params);
		PendingIntent status = host.createPendingResult(13, new Intent("status"), PendingIntent.FLAG_MUTABLE);
		try (PackageInstaller.Session session = installer.openSession(id)) {
			session.commit(status.getIntentSender());
			assertTrue(host.events.isEmpty());
			pumpUntil(() -> host.events.size() == 1);
			assertEquals(id, host.lastData.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, 0));
			assertEquals("test.payload", host.lastData.getStringExtra(PackageInstaller.EXTRA_PACKAGE_NAME));
			assertEquals(PackageInstaller.STATUS_PENDING_USER_ACTION, host.lastData.getIntExtra(PackageInstaller.EXTRA_STATUS, 99));
			Intent confirm = (Intent)host.lastData.getParcelableExtra(Intent.EXTRA_INTENT);
			assertTrue(PackageInstaller.handleConfirmIntent(confirm));
			assertTrue(PackageInstaller.handleConfirmIntent(confirm));
			pumpUntil(() -> host.events.size() == 2);
			drain();
			assertEquals(PackageInstaller.STATUS_FAILURE_INVALID, host.lastData.getIntExtra(PackageInstaller.EXTRA_STATUS, 99));
			assertFalse(host.lastData.hasExtra(Intent.EXTRA_INTENT));
			assertNull(installer.getSessionInfo(id));
			assertEquals(Arrays.asList("host:13:0", "host:13:0"), host.events);
		} finally {
			status.cancel();
			if (installer.getSessionInfo(id) != null)
				installer.abandonSession(id);
		}
	}

	public void testAbandonBeforeConfirmationOnlyReportsAbort() throws Exception {
		PackageInstaller installer = new PackageInstaller("test.host");
		int id = installer.createSession(new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL));
		PendingIntent status = host.createPendingResult(14, new Intent("status"), PendingIntent.FLAG_MUTABLE);
		try (PackageInstaller.Session session = installer.openSession(id)) {
			session.commit(status.getIntentSender());
			session.abandon();
			session.abandon();
			pumpUntil(() -> !host.events.isEmpty());
			drain();
			assertEquals(Arrays.asList("host:14:0"), host.events);
			assertEquals(PackageInstaller.STATUS_FAILURE_ABORTED, host.lastData.getIntExtra(PackageInstaller.EXTRA_STATUS, 99));
			assertFalse(host.lastData.hasExtra(Intent.EXTRA_INTENT));
			assertNull(installer.getSessionInfo(id));
		} finally {
			status.cancel();
		}
	}

	public void testStoreBroadcastReceivesSeparateStatusIntents() throws Exception {
		Context app = android.atl.ATLLoadedApp.getPrimaryApplication().getApplication();
		PackageInstaller installer = new PackageInstaller("test.host");
		int id = installer.createSession(new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL));
		String action = "test.host.INSTALL_STATUS";
		PendingIntent status = PendingIntent.getBroadcast(app, id, new Intent(action).putExtra("item", 4), PendingIntent.FLAG_MUTABLE);
		ArrayList<Intent> receipts = new ArrayList<>();
		BroadcastReceiver receiver = new BroadcastReceiver() {
			@Override public void onReceive(Context context, Intent intent) {
				assertEquals(0, getResultCode());
				assertEquals(4, intent.getIntExtra("item", -1));
				assertEquals(id, intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1));
				receipts.add(intent);
			}
		};
		app.registerReceiver(receiver, new IntentFilter(action));
		try (PackageInstaller.Session session = installer.openSession(id)) {
			session.commit(status.getIntentSender());
			pumpUntil(() -> !receipts.isEmpty());
			session.abandon();
			pumpUntil(() -> receipts.size() == 2);
			assertNotSame(receipts.get(0), receipts.get(1));
			assertEquals(PackageInstaller.STATUS_PENDING_USER_ACTION, receipts.get(0).getIntExtra(PackageInstaller.EXTRA_STATUS, 99));
			assertTrue(receipts.get(0).hasExtra(Intent.EXTRA_INTENT));
			assertEquals(PackageInstaller.STATUS_FAILURE_ABORTED, receipts.get(1).getIntExtra(PackageInstaller.EXTRA_STATUS, 99));
			assertFalse(receipts.get(1).hasExtra(Intent.EXTRA_INTENT));
		} finally {
			app.unregisterReceiver(receiver);
			status.cancel();
			if (installer.getSessionInfo(id) != null)
				installer.abandonSession(id);
		}
	}

	public void testCanceledReceiverDoesNotStrandSealedSession() throws Exception {
		PackageInstaller installer = new PackageInstaller("test.host");
		int id = installer.createSession(new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL));
		PendingIntent status = host.createPendingResult(15, new Intent("status"), PendingIntent.FLAG_MUTABLE);
		try (PackageInstaller.Session session = installer.openSession(id)) {
			try {
				session.commit(null);
				fail("Accepted a missing receiver");
			} catch (NullPointerException expected) {}
			session.commit(status.getIntentSender());
			status.cancel();
			drain();
			assertNull(installer.getSessionInfo(id));
			assertTrue(host.events.isEmpty());
		} finally {
			if (installer.getSessionInfo(id) != null)
				installer.abandonSession(id);
		}
	}

	public void testLegacyInstallMissingSourceReturnsToRequester() throws Exception {
		Fragment fragment = attach("installer");
		fragment.startActivityForResult(new Intent(Intent.ACTION_INSTALL_PACKAGE)
		    .putExtra(Intent.EXTRA_RETURN_RESULT, true), 16);
		assertTrue(host.events.isEmpty());
		pumpUntil(() -> !host.events.isEmpty());
		assertEquals(Arrays.asList("installer:16:1"), host.events);
		host.startActivityForResult(new Intent(Intent.ACTION_INSTALL_PACKAGE, Uri.parse("file:///no-such-path/missing.apk")), 17);
		pumpUntil(() -> host.events.size() == 2);
		assertEquals(Arrays.asList("installer:16:1", "host:17:0"), host.events);
	}
}
