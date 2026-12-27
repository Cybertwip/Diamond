// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.accounts.Account;
import android.accounts.AccountManager;
import android.app.SharedPreferencesImpl;
import android.atl.ATLProvider;
import android.content.pm.PackageManager;
import android.database.ContentObserver;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import java.io.File;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.function.BooleanSupplier;
import junit.framework.TestCase;
import static android.content.ContentResolver.*;

/** Real resolver, binder callbacks, provider clients and worker threads with a controlled wall clock. */
public class ContentSyncTest extends TestCase {
	private static final String INBOX = "tests.inbox";
	private static final String READ_ONLY = "tests.readonly";
	private static final Uri ROOT = Uri.parse("content://" + INBOX);
	private static final Account FIRST = new Account("first", "tests");
	private static final Account SECOND = new Account("second", "tests");
	private static final ComponentName SERVICE = new ComponentName("tests", "tests.Adapter");
	private final Map<SyncAdapterType, ComponentName> services = new LinkedHashMap<>();
	private final List<Bundle> calls = new CopyOnWriteArrayList<>();
	private final List<Account> targets = new CopyOnWriteArrayList<>();
	private volatile Account[] accounts = {FIRST, SECOND};
	private Handler main;
	private File file;
	private SharedPreferences preferences;
	private ATLSyncManager manager;
	private Field singleton;
	private Object previous;
	private ATLProvider previousProvider;
	private Adapter adapter;
	private long now = 1000000;
	private int bound, unbound;
	private boolean canReadAccounts = true;
	private boolean canReadStats = true;
	private Host host;
	private ContentResolver resolver;
	private final ContentProvider provider = new ContentProvider() {
		@Override public boolean onCreate() { return true; }
		@Override public Cursor query(Uri u, String[] p, String s, String[] args, String order) { return null; }
		@Override public Uri insert(Uri u, ContentValues v) { return u; }
		@Override public int update(Uri u, ContentValues v, String s, String[] args) { return 0; }
		@Override public int delete(Uri u, String s, String[] args) { return 0; }
		@Override public String getType(Uri u) { return "text/plain"; }
	};

	private final class Host extends ContextWrapper {
		Host() { super(null); }
		@Override public ContentResolver getContentResolver() { return resolver; }
		@Override public SharedPreferences getSharedPreferences(String name, int mode) { return preferences; }
		@Override public void enforceCallingOrSelfPermission(String permission, String message) {
			if (!canReadStats && android.Manifest.permission.READ_SYNC_STATS.equals(permission))
				throw new SecurityException(permission);
		}
		@Override public int checkCallingOrSelfPermission(String permission) {
			return canReadAccounts ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
		}
		@Override public Object getSystemService(String name) {
			assertEquals(ACCOUNT_SERVICE, name);
			return new AccountManager(this) {
				@Override public Account[] getAccountsByType(String type) {
					assertEquals("tests", type);
					assertFalse(Looper.getMainLooper().isCurrentThread());
					return accounts;
				}
			};
		}
	}

	private interface Behavior {
		void sync(Bundle extras, SyncResult result);
	}

	private final class Adapter extends AbstractThreadedSyncAdapter {
		volatile Behavior behavior;
		boolean ready = true;
		int checks;
		Adapter(boolean autoInitialize) { super(host, autoInitialize); }
		@Override public boolean onUnsyncableAccount() {
			assertTrue(Looper.getMainLooper().isCurrentThread());
			checks++;
			return ready;
		}
		@Override public void onPerformSync(Account account, Bundle extras, String authority,
		                                    ContentProviderClient client, SyncResult result) {
			assertFalse(Looper.getMainLooper().isCurrentThread());
			assertSame(provider, client.getLocalContentProvider());
			assertEquals(INBOX, authority);
			targets.add(account);
			calls.add(new Bundle(extras));
			if (behavior != null)
				behavior.sync(extras, result);
		}
	}

	private void install() throws Exception {
		manager = new ATLSyncManager(host, services, () -> now, (intent, connection) -> {
			assertEquals(SERVICE, intent.getComponent());
			assertEquals("android.content.SyncAdapter", intent.getAction());
			bound++;
			main.post(() -> connection.onServiceConnected(SERVICE, adapter.getSyncAdapterBinder()));
			return SERVICE;
		}, connection -> unbound++);
		singleton.set(null, manager);
	}

	@Override protected void setUp() throws Exception {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		host = new Host();
		resolver = new ContentResolver(host);
		main = new Handler(Looper.getMainLooper());
		file = File.createTempFile("sync-prefs", ".xml");
		assertTrue(file.delete());
		preferences = new SharedPreferencesImpl(file, 0);
		adapter = new Adapter(true);
		services.put(new SyncAdapterType(INBOX, "tests", true, true), SERVICE);
		services.put(new SyncAdapterType(READ_ONLY, "tests", true, false), SERVICE);
		singleton = ATLSyncManager.class.getDeclaredField("instance");
		singleton.setAccessible(true);
		previous = singleton.get(null);
		previousProvider = ContentProvider.atl_providers.put(INBOX, new ATLProvider(provider));
		install();
	}

	@Override protected void tearDown() throws Exception {
		try {
			manager.cancel(null, null, null);
			manager.master(false);
			pump(() -> bound == unbound);
			preferences.edit().clear().commit();
		} finally {
			singleton.set(null, previous);
			if (previousProvider == null)
				ContentProvider.atl_providers.remove(INBOX);
			else
				ContentProvider.atl_providers.put(INBOX, previousProvider);
			file.delete();
			new File(file + ".bak").delete();
		}
	}

	private void pump(BooleanSupplier done) throws Exception {
		Method next = MessageQueue.class.getDeclaredMethod("next");
		next.setAccessible(true);
		Runnable timeout = () -> fail("Sync timeout, bindings " + bound + ", unbound " + unbound + ", calls " + calls.size());
		main.postDelayed(timeout, 8000);
		try {
			while (!done.getAsBoolean()) {
				Message msg = (Message)next.invoke(Looper.myQueue());
				msg.getTarget().dispatchMessage(msg);
			}
		} finally {
			main.removeCallbacks(timeout);
		}
	}

	private void advance(long millis) {
		now += millis;
		manager.runDue();
	}

	private void restart() throws Exception {
		// Stop the old process's timer without canceling its saved requests.
		Field handler = ATLSyncManager.class.getDeclaredField("main");
		Field tick = ATLSyncManager.class.getDeclaredField("tick");
		handler.setAccessible(true);
		tick.setAccessible(true);
		((Handler)handler.get(manager)).removeCallbacks((Runnable)tick.get(manager));
		assertTrue(preferences.edit().putBoolean("flush", true).commit());
		preferences = new SharedPreferencesImpl(file, 0);
		install();
	}

	private void enable(Account account) throws Exception {
		int before = unbound;
		setIsSyncable(account, INBOX, 1);
		setSyncAutomatically(account, INBOX, true);
		pump(() -> unbound == before + 1);
		calls.clear();
		targets.clear();
	}

	public void testChangeBatchAndIndependentObserverDelivery() throws Exception {
		enable(FIRST);
		enable(SECOND);
		int initial = bound;
		ArrayList<Uri> changes = new ArrayList<>();
		ContentObserver observer = new ContentObserver(null) {
			@Override public void onChange(boolean self, Collection<Uri> uris, int flags) {
				assertFalse(self);
				changes.addAll(uris);
			}
		};
		resolver.registerContentObserver(ROOT, true, observer);
		try {
			Uri row = Uri.withAppendedPath(ROOT, "1");
			resolver.notifyChange(row, null, false);
			assertEquals(Arrays.asList(row), changes);
			assertFalse(isSyncPending(null, INBOX));
			resolver.notifyChange(Arrays.asList(row, ROOT, Uri.parse("content://unrelated/x")), null,
			    NOTIFY_UPDATE | NOTIFY_SYNC_TO_NETWORK);
			assertEquals(Arrays.asList(row, row, ROOT), changes);
			assertTrue(isSyncPending(FIRST, INBOX));
			assertTrue(isSyncPending(SECOND, INBOX));
			assertFalse(isSyncPending(FIRST, "unrelated"));
			advance(29999);
			resolver.notifyChange(ROOT, observer);
			assertEquals(3, changes.size());
			assertEquals(initial, bound);
			advance(1);
			pump(() -> unbound == initial + 2);
			assertEquals(Arrays.asList(FIRST, SECOND), targets);
			for (Bundle extras : calls)
				assertTrue(extras.getBoolean(SYNC_EXTRAS_UPLOAD));
			assertFalse(isSyncPending(null, INBOX));
		} finally {
			resolver.unregisterContentObserver(observer);
		}
	}

	public void testLocalEditsRespectCancellationSettingsAndAccountRemoval() throws Exception {
		enable(FIRST);
		int initial = bound;
		resolver.notifyChange(ROOT, null);
		assertTrue(isSyncPending(FIRST, INBOX));
		cancelSync(FIRST, INBOX);
		assertFalse(isSyncPending(FIRST, INBOX));
		resolver.notifyChange(ROOT, null);
		setSyncAutomatically(FIRST, INBOX, false);
		assertFalse(isSyncPending(FIRST, INBOX));
		resolver.notifyChange(ROOT, null);
		advance(30000);
		assertEquals(initial, bound);
		enable(FIRST);
		resolver.notifyChange(ROOT, null);
		accounts = new Account[] {SECOND};
		advance(30000);
		pump(() -> unbound == initial + 2);
		assertTrue(calls.isEmpty());
	}

	public void testPendingUploadSurvivesRestartAndRunsOnce() throws Exception {
		enable(FIRST);
		resolver.notifyChange(ROOT, null);
		advance(10000);
		restart();
		assertTrue(isSyncPending(FIRST, INBOX));
		advance(19999);
		assertEquals(1, bound);
		advance(1);
		pump(() -> unbound == 2);
		assertTrue(calls.get(0).getBoolean(SYNC_EXTRAS_UPLOAD));
		assertFalse(isSyncPending(FIRST, INBOX));
		restart();
		advance(1800000);
		assertEquals(1, calls.size());
		assertFalse(isSyncPending(FIRST, INBOX));
	}

	public void testRemovingPeriodicRetryKeepsUnrelatedUpload() throws Exception {
		enable(FIRST);
		Bundle periodic = new Bundle();
		periodic.putString("key", "poll");
		addPeriodicSync(FIRST, INBOX, periodic, 900);
		adapter.behavior = (extras, result) -> {
			if (extras.containsKey("key"))
				result.stats.numIoExceptions++;
		};
		advance(900000);
		pump(() -> unbound == 2);
		assertEquals("poll", calls.get(0).getString("key"));
		assertTrue(isSyncPending(FIRST, INBOX));
		resolver.notifyChange(ROOT, null);
		removePeriodicSync(FIRST, INBOX, periodic);
		assertTrue(getPeriodicSyncs(FIRST, INBOX).isEmpty());
		assertTrue(isSyncPending(FIRST, INBOX));
		advance(30000);
		pump(() -> unbound == 3);
		assertTrue(calls.get(1).getBoolean(SYNC_EXTRAS_UPLOAD));
		assertFalse(isSyncPending(FIRST, INBOX));
	}

	public void testAlertsFollowPendingAndActiveTransitions() throws Exception {
		enable(FIRST);
		List<Integer> events = new ArrayList<>();
		Object listener = addStatusChangeListener(SYNC_OBSERVER_TYPE_PENDING | SYNC_OBSERVER_TYPE_ACTIVE,
		    events::add);
		try {
			requestSync(FIRST, INBOX, new Bundle());
			pump(() -> events.size() >= 3);
			assertEquals(Arrays.asList(SYNC_OBSERVER_TYPE_PENDING,
			    SYNC_OBSERVER_TYPE_PENDING | SYNC_OBSERVER_TYPE_ACTIVE, SYNC_OBSERVER_TYPE_ACTIVE), events);
			assertFalse(isSyncActive(FIRST, INBOX));
			assertFalse(isSyncPending(FIRST, INBOX));
			resolver.notifyChange(ROOT, null);
		} finally {
			removeStatusChangeListener(listener);
		}
		setMasterSyncAutomatically(false);
		assertFalse(isSyncPending(FIRST, INBOX));
		boolean[] drained = {false};
		main.post(() -> drained[0] = true);
		pump(() -> drained[0]);
		assertEquals(3, events.size());
	}

	public void testReadOnlyAuthorityAndMissingAuthorityCannotTriggerUploads() {
		Bundle upload = new Bundle();
		upload.putBoolean(SYNC_EXTRAS_MANUAL, true);
		upload.putBoolean(SYNC_EXTRAS_UPLOAD, true);
		requestSync(FIRST, READ_ONLY, upload);
		assertFalse(isSyncPending(FIRST, READ_ONLY));
		resolver.notifyChange(Uri.parse("file:///tmp/no-provider"), null);
		assertFalse(isSyncPending(null, null));
	}

	public void testManualRetryBackoffAndCallerExtras() throws Exception {
		setIsSyncable(FIRST, INBOX, 1);
		Bundle manual = new Bundle();
		manual.putBoolean(SYNC_EXTRAS_MANUAL, true);
		manual.putString("page", "a");
		adapter.behavior = (extras, result) -> {
			extras.clear();
			if (calls.size() <= 2)
				result.stats.numIoExceptions++;
		};
		requestSync(FIRST, INBOX, manual);
		requestSync(FIRST, INBOX, manual);
		manual.putString("page", "b");
		pump(() -> unbound == 1);
		assertFalse(manual.containsKey(SYNC_EXTRAS_IGNORE_SETTINGS));
		assertEquals("a", calls.get(0).getString("page"));
		assertTrue(calls.get(0).getBoolean(SYNC_EXTRAS_IGNORE_SETTINGS));
		assertTrue(calls.get(0).getBoolean(SYNC_EXTRAS_IGNORE_BACKOFF));
		assertTrue(isSyncPending(FIRST, INBOX));
		advance(29999);
		assertEquals(1, bound);
		advance(1);
		pump(() -> unbound == 2);
		assertFalse(calls.get(1).getBoolean(SYNC_EXTRAS_IGNORE_BACKOFF));
		assertEquals("a", calls.get(1).getString("page"));
		advance(59999);
		assertEquals(2, bound);
		advance(1);
		pump(() -> unbound == 3);
		assertFalse(isSyncPending(FIRST, INBOX));
		assertEquals(3, calls.size());
	}

	public void testUploadErrorThenDelayedFullRefresh() throws Exception {
		enable(FIRST);
		adapter.behavior = (extras, result) -> {
			if (calls.size() == 1)
				result.stats.numIoExceptions++;
			if (calls.size() == 2) {
				result.fullSyncRequested = true;
				result.delayUntil = now / 1000 + 90;
			}
		};
		resolver.notifyChange(ROOT, null);
		advance(30000);
		pump(() -> unbound == 2);
		assertTrue(calls.get(0).getBoolean(SYNC_EXTRAS_UPLOAD));
		advance(30000);
		pump(() -> unbound == 3);
		assertFalse(calls.get(1).getBoolean(SYNC_EXTRAS_UPLOAD));
		assertTrue(isSyncPending(FIRST, INBOX));
		advance(89999);
		assertEquals(3, bound);
		advance(1);
		pump(() -> unbound == 4);
		assertTrue(calls.get(2).isEmpty());
		assertFalse(isSyncPending(FIRST, INBOX));
	}

	public void testAccountReadinessAndInitialization() throws Exception {
		adapter.ready = false;
		setSyncAutomatically(FIRST, INBOX, true);
		pump(() -> unbound == 1);
		assertEquals(1, adapter.checks);
		assertTrue(calls.isEmpty());
		assertEquals(-1, getIsSyncable(FIRST, INBOX));
		adapter.ready = true;
		requestSync(FIRST, INBOX, new Bundle());
		pump(() -> unbound == 3);
		assertEquals(1, getIsSyncable(FIRST, INBOX));
		assertEquals(1, calls.size());
		assertTrue(calls.get(0).isEmpty());
		adapter = new Adapter(false);
		setSyncAutomatically(SECOND, INBOX, true);
		pump(() -> unbound == 4);
		assertTrue(calls.get(1).getBoolean(SYNC_EXTRAS_INITIALIZE));
	}

	public void testCancelActiveWorkerDoesNotRetryAndStatsAreProtected() throws Exception {
		enable(FIRST);
		CountDownLatch entered = new CountDownLatch(1);
		adapter.behavior = (extras, result) -> {
			entered.countDown();
			main.post(() -> {});
			try {
				new CountDownLatch(1).await();
			} catch (InterruptedException expected) {
				result.stats.numIoExceptions++;
				result.fullSyncRequested = true;
			}
		};
		requestSync(FIRST, INBOX, new Bundle());
		pump(() -> entered.getCount() == 0);
		assertTrue(isSyncActive(FIRST, INBOX));
		assertEquals(FIRST, getCurrentSyncs().get(0).account);
		canReadAccounts = false;
		assertFalse(FIRST.equals(getCurrentSyncs().get(0).account));
		canReadStats = false;
		try {
			getCurrentSyncs();
			fail("Missing READ_SYNC_STATS");
		} catch (SecurityException expected) {
		}
		canReadStats = true;
		cancelSync(FIRST, INBOX);
		pump(() -> unbound == 2);
		assertTrue(getCurrentSyncs().isEmpty());
		assertFalse(isSyncPending(null, null));
	}
}
