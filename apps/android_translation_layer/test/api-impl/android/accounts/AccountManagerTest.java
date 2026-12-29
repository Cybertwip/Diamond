// SPDX-License-Identifier: GPL-3.0-only
package android.accounts;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.ServiceConnection;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import com.android.server.accounts.AccountManagerService;
import java.io.IOException;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import junit.framework.TestCase;
import static android.accounts.AccountManager.*;

public class AccountManagerTest extends TestCase {
	static final String OWNER = "tests.auth";
	static final String CLIENT = "tests.reader";
	static final String LEGACY = "tests.legacy";
	static final Account FIRST = new Account("first", "tests.mail");
	static final Account SECOND = new Account("second", FIRST.type);
	static final Account OTHER = new Account("other", "tests.notes");
	private Memory store;
	private Manager owner, client;
	private Handler main;
	private final List<List<Account>> events = new ArrayList<>();
	private final OnAccountsUpdateListener listener = accounts -> events.add(Arrays.asList(accounts));

	private static final class Memory extends ATLAccountStore {
		final Map<Account, Map<String, String>> data = new LinkedHashMap<>();
		String failRead, failWrite;
		Account failDelete;
		int scans;

		@Override String read(Account account, String key) throws IOException {
			if (key.equals(failRead))
				throw new IOException("read failed");
			return data.containsKey(account) ? data.get(account).get(key) : null;
		}

		@Override boolean write(Account account, String key, String value) {
			if (key.equals(failWrite))
				return false;
			if (!data.containsKey(account))
				data.put(account, new HashMap<>());
			if (value == null)
				data.get(account).remove(key);
			else
				data.get(account).put(key, value);
			return true;
		}

		@Override boolean delete(Account account) {
			return !account.equals(failDelete) && data.remove(account) != null;
		}

		@Override String[] records() {
			scans++;
			List<String> triples = new ArrayList<>();
			for (Account account : data.keySet()) {
				triples.add(account.type);
				triples.add(account.name);
				triples.add(data.get(account).get("account"));
			}
			return triples.toArray(new String[0]);
		}
	}

	static final class Host extends ContextWrapper {
		final String name;
		Host(String name) { super(null); this.name = name; }
		@Override public String getPackageName() { return name; }
		@Override public Host getApplicationContext() { return this; }
		@Override public Looper getMainLooper() { return Looper.getMainLooper(); }
	}

	static final class Manager extends AccountManager {
		boolean declared = true, granted = true;
		Manager(String name, ATLAccountStore store) { super(new Host(name), store); }
		Manager(String name) { super(new Host(name)); }

		@Override public AuthenticatorDescription[] getAuthenticatorTypes() {
			return new AuthenticatorDescription[] {
				new AuthenticatorDescription(FIRST.type, OWNER, 0, 0, 0, 0)
			};
		}

		@Override PackageInfo packageInfo(String name) throws PackageManager.NameNotFoundException {
			if (!Arrays.asList(OWNER, CLIENT, LEGACY).contains(name))
				throw new PackageManager.NameNotFoundException(name);
			PackageInfo info = new PackageInfo();
			info.packageName = name;
			info.applicationInfo = new ApplicationInfo();
			info.applicationInfo.targetSdkVersion = LEGACY.equals(name) ? 25 : 35;
			if (declared)
				info.requestedPermissions = new String[] { android.Manifest.permission.GET_ACCOUNTS };
			return info;
		}

		@Override boolean hasAccountsPermission(String name) { return granted; }
	}

	static void prepare() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
	}

	@Override protected void setUp() {
		prepare();
		store = new Memory();
		owner = new Manager(OWNER, store);
		client = new Manager(CLIENT, store);
		main = new Handler(Looper.getMainLooper());
	}

	private void drain() throws Exception {
		Method next = MessageQueue.class.getDeclaredMethod("next");
		next.setAccessible(true);
		boolean[] done = { false };
		main.post(() -> done[0] = true);
		while (!done[0]) {
			Message message = (Message)next.invoke(Looper.myQueue());
			message.getTarget().dispatchMessage(message);
		}
	}

	private static void expect(Class<? extends Exception> type, Runnable action) {
		try {
			action.run();
			fail("Expected " + type);
		} catch (RuntimeException e) {
			if (!type.isInstance(e))
				throw e;
		}
	}

	public void testPackageAndTypeQueries() {
		Map<String, Integer> grants = new HashMap<>();
		grants.put(CLIENT, VISIBILITY_VISIBLE);
		grants.put(OWNER, VISIBILITY_NOT_VISIBLE);
		assertTrue(owner.addAccountExplicitly(FIRST, null, null, grants));
		grants.clear();
		assertTrue(owner.addAccountExplicitly(SECOND, null, null));
		assertTrue(owner.addAccountExplicitly(OTHER, null, null));
		assertTrue(owner.setAccountVisibility(OTHER, CLIENT, VISIBILITY_USER_MANAGED_VISIBLE));
		assertEquals(VISIBILITY_VISIBLE, owner.getAccountVisibility(FIRST, OWNER));
		assertEquals(Arrays.asList(FIRST, SECOND, OTHER), Arrays.asList(owner.getAccounts()));
		assertEquals(Arrays.asList(FIRST, OTHER), Arrays.asList(client.getAccounts()));
		assertEquals(Arrays.asList(FIRST), Arrays.asList(client.getAccountsByType(FIRST.type)));
		assertEquals(Arrays.asList(FIRST), Arrays.asList(owner.getAccountsByTypeForPackage(FIRST.type, CLIENT)));
		assertEquals(Arrays.asList(FIRST, OTHER), Arrays.asList(owner.getAccountsForPackage(CLIENT, 0)));
		Map<Account, Integer> map = owner.getAccountsAndVisibilityForPackage(CLIENT, FIRST.type);
		assertEquals(2, map.size());
		assertEquals(Integer.valueOf(VISIBILITY_VISIBLE), map.get(FIRST));
		assertEquals(Integer.valueOf(VISIBILITY_USER_MANAGED_NOT_VISIBLE), map.get(SECOND));
		owner.getPackagesAndVisibilityForAccount(FIRST).clear();
		assertEquals(VISIBILITY_VISIBLE, new Manager(OWNER, store).getAccountVisibility(FIRST, CLIENT));
		assertFalse(owner.addAccountExplicitly(FIRST, null, null, Collections.singletonMap(CLIENT, VISIBILITY_NOT_VISIBLE)));
		assertEquals(VISIBILITY_VISIBLE, owner.getAccountVisibility(FIRST, CLIENT));
	}

	public void testLegacyPermissionRequiresManifestAndGrant() {
		assertTrue(owner.addAccountExplicitly(FIRST, null, null));
		assertEquals(VISIBILITY_USER_MANAGED_VISIBLE, owner.getAccountVisibility(FIRST, LEGACY));
		assertEquals(VISIBILITY_USER_MANAGED_NOT_VISIBLE, owner.getAccountVisibility(FIRST, CLIENT));
		owner.declared = false;
		assertEquals(VISIBILITY_USER_MANAGED_NOT_VISIBLE, owner.getAccountVisibility(FIRST, LEGACY));
		owner.declared = true;
		owner.granted = false;
		assertEquals(VISIBILITY_USER_MANAGED_NOT_VISIBLE, owner.getAccountVisibility(FIRST, LEGACY));
		assertEquals(VISIBILITY_NOT_VISIBLE, owner.getAccountVisibility(FIRST, "unknown"));
		assertFalse(owner.setAccountVisibility(FIRST, "unknown", VISIBILITY_VISIBLE));
		assertFalse(owner.setAccountVisibility(SECOND, CLIENT, VISIBILITY_VISIBLE));
	}

	public void testLegacyKeysAndReset() {
		assertTrue(owner.addAccountExplicitly(FIRST, null, null));
		assertEquals(VISIBILITY_USER_MANAGED_VISIBLE, owner.getAccountVisibility(FIRST, PACKAGE_NAME_KEY_LEGACY_VISIBLE));
		assertEquals(VISIBILITY_USER_MANAGED_NOT_VISIBLE, owner.getAccountVisibility(FIRST, PACKAGE_NAME_KEY_LEGACY_NOT_VISIBLE));
		assertTrue(owner.setAccountVisibility(FIRST, PACKAGE_NAME_KEY_LEGACY_VISIBLE, VISIBILITY_NOT_VISIBLE));
		assertTrue(owner.setAccountVisibility(FIRST, PACKAGE_NAME_KEY_LEGACY_NOT_VISIBLE, VISIBILITY_VISIBLE));
		assertEquals(VISIBILITY_NOT_VISIBLE, owner.getAccountVisibility(FIRST, LEGACY));
		assertEquals(VISIBILITY_VISIBLE, owner.getAccountVisibility(FIRST, CLIENT));
		assertTrue(owner.setAccountVisibility(FIRST, CLIENT, VISIBILITY_NOT_VISIBLE));
		assertEquals(0, client.getAccounts().length);
		assertTrue(owner.setAccountVisibility(FIRST, CLIENT, VISIBILITY_UNDEFINED));
		assertFalse(owner.getPackagesAndVisibilityForAccount(FIRST).containsKey(CLIENT));
		assertEquals(VISIBILITY_VISIBLE, owner.getAccountVisibility(FIRST, CLIENT));
	}

	public void testLegacyAndUnreadableMarkers() {
		store.write(FIRST, "account", "");
		store.write(SECOND, "account", "{broken");
		store.write(OTHER, "account", "");
		assertEquals(Arrays.asList(FIRST), Arrays.asList(owner.getAccounts()));
		assertTrue(owner.setAccountVisibility(FIRST, CLIENT, VISIBILITY_VISIBLE));
		assertEquals(Arrays.asList(FIRST), Arrays.asList(client.getAccounts()));
		assertFalse(owner.setAccountVisibility(SECOND, CLIENT, VISIBILITY_VISIBLE));
		assertFalse(owner.addAccountExplicitly(SECOND, null, null));
		expect(SecurityException.class, () -> owner.setAccountVisibility(OTHER, CLIENT, VISIBILITY_VISIBLE));
		assertFalse(client.confirmChoice(SECOND, CLIENT));
	}

	public void testVisibleDoesNotMeanOwner() {
		assertTrue(owner.addAccountExplicitly(FIRST, "example", null, Collections.singletonMap(CLIENT, VISIBILITY_VISIBLE)));
		assertTrue(owner.addAccountExplicitly(OTHER, null, null));
		assertEquals(0, client.getAccountsByTypeForPackage(OTHER.type, OWNER).length);
		expect(SecurityException.class, () -> client.addAccountExplicitly(SECOND, null, null));
		expect(SecurityException.class, () -> client.setAccountVisibility(FIRST, CLIENT, VISIBILITY_VISIBLE));
		expect(SecurityException.class, () -> client.getAccountVisibility(FIRST, CLIENT));
		expect(SecurityException.class, () -> client.getPackagesAndVisibilityForAccount(FIRST));
		expect(SecurityException.class, () -> client.getAccountsAndVisibilityForPackage(CLIENT, FIRST.type));
		expect(SecurityException.class, () -> client.getAccountsAndVisibilityForPackage(CLIENT, null));
		expect(SecurityException.class, () -> client.getPassword(FIRST));
		expect(SecurityException.class, () -> client.clearPassword(FIRST));
		expect(SecurityException.class, () -> client.setUserData(FIRST, "key", "value"));
		expect(SecurityException.class, () -> client.peekAuthToken(FIRST, "test"));
		expect(SecurityException.class, () -> client.removeAccountExplicitly(FIRST));
		assertEquals("example", owner.getPassword(FIRST));
	}

	public void testPickerNeedsCurrentPermissionAndSuccessfulWrite() {
		assertTrue(owner.addAccountExplicitly(FIRST, null, null));
		assertTrue(owner.addAccountExplicitly(SECOND, null, null, Collections.singletonMap(CLIENT, VISIBILITY_NOT_VISIBLE)));
		assertEquals(0, client.getAccounts().length);
		assertEquals(Collections.singletonMap(FIRST, VISIBILITY_USER_MANAGED_NOT_VISIBLE), client.accountChoices(CLIENT));
		assertFalse(client.confirmChoice(SECOND, CLIENT));
		assertFalse(client.confirmChoice(OTHER, CLIENT));
		store.failWrite = "account";
		assertFalse(client.confirmChoice(FIRST, CLIENT));
		assertEquals(0, client.getAccounts().length);
		store.failWrite = null;
		assertTrue(client.confirmChoice(FIRST, CLIENT));
		assertEquals(VISIBILITY_USER_MANAGED_VISIBLE, owner.getAccountVisibility(FIRST, CLIENT));
		assertEquals(Arrays.asList(FIRST), Arrays.asList(client.getAccounts()));
		assertTrue(owner.setAccountVisibility(FIRST, CLIENT, VISIBILITY_NOT_VISIBLE));
		assertFalse(client.confirmChoice(FIRST, CLIENT));
	}

	private final class Picker extends ChooseTypeAndAccountActivity {
		int finishes;
		Picker(Account... existing) throws Exception {
			setField("mCallingPackage", CLIENT);
			setField("mPendingAccountType", FIRST.type);
			setField("mExistingAccounts", existing);
		}
		private void setField(String name, Object value) throws Exception {
			Field field = ChooseTypeAndAccountActivity.class.getDeclaredField(name);
			field.setAccessible(true);
			field.set(this, value);
		}
		@Override public Object getSystemService(String name) {
			assertEquals(ACCOUNT_SERVICE, name);
			return client;
		}
		@Override public void finish() { finishes++; }
		void checkResult(Account account) throws Exception {
			assertEquals(1, finishes);
			Field code = Activity.class.getDeclaredField("mResultCode");
			Field data = Activity.class.getDeclaredField("mResultData");
			code.setAccessible(true);
			data.setAccessible(true);
			if (account == null) {
				assertEquals(RESULT_CANCELED, code.getInt(this));
				assertNull(data.get(this));
			} else {
				assertEquals(RESULT_OK, code.getInt(this));
				Intent result = (Intent)data.get(this);
				assertEquals(account.name, result.getStringExtra(KEY_ACCOUNT_NAME));
				assertEquals(account.type, result.getStringExtra(KEY_ACCOUNT_TYPE));
			}
		}
	}

	public void testPickerHandlesDirectAuthenticatorReply() throws Exception {
		assertTrue(owner.addAccountExplicitly(FIRST, null, null));
		Bundle reply = new Bundle();
		reply.putString(KEY_ACCOUNT_NAME, FIRST.name);
		reply.putString(KEY_ACCOUNT_TYPE, FIRST.type);
		AccountManagerFuture<Bundle> done = new AccountManagerFuture<Bundle>() {
			@Override public boolean cancel(boolean mayInterrupt) { return false; }
			@Override public boolean isCancelled() { return false; }
			@Override public boolean isDone() { return true; }
			@Override public Bundle getResult() { return reply; }
			@Override public Bundle getResult(long timeout, TimeUnit unit) { return reply; }
		};
		Picker picker = new Picker();
		picker.run(done);
		picker.checkResult(FIRST);
		assertEquals(Arrays.asList(FIRST), Arrays.asList(client.getAccounts()));
		assertTrue(owner.setAccountVisibility(FIRST, CLIENT, VISIBILITY_NOT_VISIBLE));
		picker = new Picker();
		picker.run(done);
		picker.checkResult(null);
		assertEquals(0, client.getAccounts().length);
	}

	public void testPickerInfersOnlyOneNewAccountOfRequestedType() throws Exception {
		assertTrue(owner.addAccountExplicitly(FIRST, null, null));
		assertTrue(owner.addAccountExplicitly(SECOND, null, null));
		assertTrue(owner.addAccountExplicitly(OTHER, null, null));
		Picker ambiguous = new Picker();
		ambiguous.onActivityResult(Picker.REQUEST_ADD_ACCOUNT, Activity.RESULT_OK, null);
		ambiguous.checkResult(null);
		assertEquals(0, client.getAccounts().length);
		Picker single = new Picker(FIRST);
		single.onActivityResult(Picker.REQUEST_ADD_ACCOUNT, Activity.RESULT_OK, null);
		single.checkResult(SECOND);
		assertEquals(Arrays.asList(SECOND), Arrays.asList(client.getAccounts()));
	}

	public void testInvalidArgumentsAndDuplicateListeners() {
		expect(IllegalArgumentException.class, () -> owner.addAccountExplicitly(null, null, null));
		expect(IllegalArgumentException.class, () -> owner.getAccountVisibility(null, CLIENT));
		expect(IllegalArgumentException.class, () -> owner.setAccountVisibility(FIRST, "", VISIBILITY_VISIBLE));
		expect(IllegalArgumentException.class, () -> owner.setAccountVisibility(FIRST, CLIENT, 5));
		expect(IllegalArgumentException.class, () -> owner.addAccountExplicitly(FIRST, null, null, Collections.singletonMap(CLIENT, -1)));
		expect(IllegalArgumentException.class, () -> owner.removeOnAccountsUpdatedListener(null));
		expect(IllegalArgumentException.class, () -> owner.addOnAccountsUpdatedListener(null, main, false));
		owner.addOnAccountsUpdatedListener(listener, main, false);
		expect(IllegalStateException.class, () -> owner.addOnAccountsUpdatedListener(listener, null, true));
		owner.removeOnAccountsUpdatedListener(listener);
		owner.removeOnAccountsUpdatedListener(listener);
		assertTrue(store.data.isEmpty());
		assertEquals(0, store.scans);
	}

	public void testListenerFiltersAndOrderedSnapshots() throws Exception {
		String[] types = {FIRST.type};
		owner.addOnAccountsUpdatedListener(listener, null, true, types);
		types[0] = OTHER.type;
		assertTrue(owner.addAccountExplicitly(OTHER, null, null));
		assertTrue(owner.addAccountExplicitly(FIRST, null, null));
		assertFalse(owner.addAccountExplicitly(FIRST, null, null));
		assertTrue(owner.addAccountExplicitly(SECOND, null, null));
		assertTrue(owner.removeAccountExplicitly(FIRST));
		assertFalse(owner.removeAccountExplicitly(FIRST));
		assertTrue(events.isEmpty());
		drain();
		assertEquals(Arrays.asList(Collections.emptyList(), Arrays.asList(FIRST),
		        Arrays.asList(FIRST, SECOND), Arrays.asList(SECOND)), events);
	}

	public void testOnlyActualVisibilityChangesNotifyAcrossContexts() throws Exception {
		client.addOnAccountsUpdatedListener(listener, main, false);
		assertEquals(0, store.scans);
		assertTrue(owner.addAccountExplicitly(FIRST, null, null));
		assertTrue(owner.addAccountExplicitly(SECOND, null, null, Collections.singletonMap(CLIENT, VISIBILITY_NOT_VISIBLE)));
		assertTrue(owner.setAccountVisibility(FIRST, LEGACY, VISIBILITY_VISIBLE));
		assertEquals(0, store.scans);
		assertTrue(client.confirmChoice(FIRST, CLIENT));
		assertTrue(owner.setAccountVisibility(FIRST, CLIENT, VISIBILITY_VISIBLE));
		assertTrue(owner.setAccountVisibility(FIRST, CLIENT, VISIBILITY_VISIBLE));
		assertTrue(owner.setAccountVisibility(SECOND, CLIENT, VISIBILITY_USER_MANAGED_VISIBLE));
		assertTrue(owner.setAccountVisibility(FIRST, CLIENT, VISIBILITY_UNDEFINED));
		assertTrue(owner.removeAccountExplicitly(SECOND));
		assertTrue(owner.removeAccountExplicitly(FIRST));
		drain();
		assertEquals(Arrays.asList(Arrays.asList(FIRST), Arrays.asList(FIRST, SECOND),
		        Arrays.asList(SECOND), Collections.emptyList()), events);
		assertEquals(4, store.scans);
	}

	public void testRemovalInvalidatesQueuedCallbacksEvenAfterReadding() throws Exception {
		owner.addOnAccountsUpdatedListener(listener, main, true);
		assertTrue(owner.addAccountExplicitly(FIRST, null, null));
		owner.removeOnAccountsUpdatedListener(listener);
		owner.addOnAccountsUpdatedListener(listener, main, false);
		assertTrue(owner.addAccountExplicitly(SECOND, null, null));
		drain();
		assertEquals(Collections.singletonList(Arrays.asList(FIRST, SECOND)), events);
		owner.removeOnAccountsUpdatedListener(listener);
		assertTrue(store.observers.isEmpty());
	}

	public void testIndependentSnapshotsAndEmptyFilter() throws Exception {
		owner.addOnAccountsUpdatedListener(accounts -> accounts[0] = OTHER, main, false);
		owner.addOnAccountsUpdatedListener(listener, main, false);
		List<Integer> sizes = new ArrayList<>();
		owner.addOnAccountsUpdatedListener(accounts -> sizes.add(accounts.length), main, true, new String[0]);
		assertTrue(owner.addAccountExplicitly(FIRST, null, null));
		drain();
		assertEquals(Arrays.asList(0), sizes);
		assertEquals(Collections.singletonList(Arrays.asList(FIRST)), events);
		assertEquals(2, store.scans);
	}

	public void testHandlerThreadAndSelfRemoval() throws Exception {
		HandlerThread thread = new HandlerThread("accounts-test");
		thread.start();
		try {
			Handler handler = new Handler(thread.getLooper());
			CountDownLatch first = new CountDownLatch(1);
			AtomicInteger count = new AtomicInteger();
			owner.addOnAccountsUpdatedListener(new OnAccountsUpdateListener() {
				@Override public void onAccountsUpdated(Account[] accounts) {
					if (Thread.currentThread() == thread && accounts.length == 1 && FIRST.equals(accounts[0]))
						count.incrementAndGet();
					owner.removeOnAccountsUpdatedListener(this);
					first.countDown();
				}
			}, handler, false);
			assertTrue(owner.addAccountExplicitly(FIRST, null, null));
			assertTrue(first.await(5, TimeUnit.SECONDS));
			assertTrue(owner.removeAccountExplicitly(FIRST));
			CountDownLatch done = new CountDownLatch(1);
			handler.post(done::countDown);
			assertTrue(done.await(5, TimeUnit.SECONDS));
			assertEquals(1, count.get());
			assertTrue(store.observers.isEmpty());
		} finally {
			thread.quit();
			thread.join(5000);
		}
	}

	public void testRenameAndAsyncRemoval() throws Exception {
		Bundle extras = new Bundle();
		extras.putString("hint", "synthetic");
		client.addOnAccountsUpdatedListener(listener, main, false);
		assertTrue(owner.addAccountExplicitly(FIRST, "example", extras, Collections.singletonMap(CLIENT, VISIBILITY_VISIBLE)));
		owner.setAuthToken(FIRST, "test", "value");
		assertEquals(SECOND, owner.renameAccount(FIRST, SECOND.name, null, null).getResult(5, TimeUnit.SECONDS));
		assertEquals("example", owner.getPassword(SECOND));
		assertEquals("synthetic", owner.getUserData(SECOND, "hint"));
		assertEquals("value", owner.peekAuthToken(SECOND, "test"));
		assertEquals(FIRST.name, owner.getPreviousName(SECOND));
		assertEquals(VISIBILITY_VISIBLE, owner.getAccountVisibility(SECOND, CLIENT));
		assertFalse(store.data.containsKey(FIRST));
		assertTrue(owner.removeAccount(SECOND, null, null).getResult(5, TimeUnit.SECONDS));
		assertTrue(store.data.isEmpty());
		assertTrue(owner.addAccountExplicitly(SECOND, null, null));
		assertNull(owner.peekAuthToken(SECOND, "test"));
		assertNull(owner.getPassword(SECOND));
		assertEquals(0, client.getAccounts().length);
		drain();
		assertEquals(Arrays.asList(Arrays.asList(FIRST), Arrays.asList(SECOND), Collections.emptyList()), events);
	}

	public void testKeyringFailuresLeaveOriginalAndSendNoEvents() throws Exception {
		store.failRead = "account";
		assertFalse(owner.addAccountExplicitly(FIRST, "example", null));
		store.failRead = null;
		store.failWrite = "account";
		assertFalse(owner.addAccountExplicitly(FIRST, "example", null));
		assertTrue(store.data.isEmpty());
		store.failWrite = null;
		assertTrue(owner.addAccountExplicitly(FIRST, "example", null));
		owner.addOnAccountsUpdatedListener(listener, main, false);
		store.failWrite = "account";
		assertFalse(owner.setAccountVisibility(FIRST, CLIENT, VISIBILITY_VISIBLE));
		assertEquals(0, client.getAccounts().length);
		assertEquals(FIRST, owner.renameAccount(FIRST, SECOND.name, null, null).getResult(5, TimeUnit.SECONDS));
		store.failWrite = null;
		store.failRead = "userdatakeys";
		assertEquals(FIRST, owner.renameAccount(FIRST, SECOND.name, null, null).getResult(5, TimeUnit.SECONDS));
		store.failRead = null;
		store.failDelete = FIRST;
		assertEquals(FIRST, owner.renameAccount(FIRST, SECOND.name, null, null).getResult(5, TimeUnit.SECONDS));
		assertFalse(owner.removeAccountExplicitly(FIRST));
		drain();
		assertTrue(events.isEmpty());
		assertEquals(Collections.singleton(FIRST), store.data.keySet());
		assertEquals("example", owner.getPassword(FIRST));
	}

	public void testRenameCollisionDoesNotReplaceTarget() throws Exception {
		assertTrue(owner.addAccountExplicitly(FIRST, "one", null));
		assertTrue(owner.addAccountExplicitly(SECOND, "two", null));
		owner.addOnAccountsUpdatedListener(listener, null, false);
		assertEquals(FIRST, owner.renameAccount(FIRST, SECOND.name, null, null).getResult(5, TimeUnit.SECONDS));
		assertEquals(FIRST, owner.renameAccount(FIRST, FIRST.name, null, null).getResult(5, TimeUnit.SECONDS));
		assertEquals("one", owner.getPassword(FIRST));
		assertEquals("two", owner.getPassword(SECOND));
		drain();
		assertTrue(events.isEmpty());
	}

	public void testRequestContinuedKeepsAuthenticatorSessionOpen() throws Exception {
		ComponentName component = new ComponentName(OWNER, "Authenticator");
		ServiceConnection[] bound = new ServiceConnection[1];
		Context context = new ContextWrapper(null) {
			@Override public boolean bindService(Intent intent, ServiceConnection connection, int flags) {
				assertEquals(component, intent.getComponent());
				bound[0] = connection;
				return true;
			}
			@Override public void unbindService(ServiceConnection connection) {
				assertSame(bound[0], connection);
				bound[0] = null;
			}
		};

		// Install one local authenticator in a private service instance, leaving the process singleton alone.
		Constructor<AccountManagerService> ctor = AccountManagerService.class.getDeclaredConstructor(Context.class);
		ctor.setAccessible(true);
		AccountManagerService service = ctor.newInstance(context);
		Field cacheField = AccountManagerService.class.getDeclaredField("mAuthenticatorCache");
		cacheField.setAccessible(true);
		Object cache = cacheField.get(service);
		Constructor<?> entry = Class.forName(cache.getClass().getName() + "$ServiceInfo")
		        .getDeclaredConstructor(AuthenticatorDescription.class, ComponentName.class, int.class);
		entry.setAccessible(true);
		Field services = cache.getClass().getDeclaredField("mServices");
		services.setAccessible(true);
		services.set(cache, Collections.singletonList(entry.newInstance(
		        owner.getAuthenticatorTypes()[0], component, 1)));

		List<Bundle> answers = new ArrayList<>();
		service.hasFeatures(new IAccountManagerResponse.Stub() {
			@Override public void onResult(Bundle result) { answers.add(result); }
			@Override public void onError(int code, String message) { fail(message); }
		}, FIRST, new String[]{"test"});
		IAccountAuthenticatorResponse session = (IAccountAuthenticatorResponse)bound[0];
		session.onRequestContinued();
		session.onRequestContinued();
		assertTrue(answers.isEmpty());
		assertSame(session, bound[0]);
		Bundle result = new Bundle();
		result.putBoolean(KEY_BOOLEAN_RESULT, true);
		session.onResult(result);
		assertNull(bound[0]);
		assertEquals(1, answers.size());
		assertTrue(answers.get(0).getBoolean(KEY_BOOLEAN_RESULT));
	}

	public void testFeatureAndTokenRequestsUseCallingManager() throws Exception {
		Field instance = AccountManagerService.class.getDeclaredField("sInstance");
		instance.setAccessible(true);
		Object previous = instance.get(null);
		try {
			instance.set(null, null);
			AccountManagerService service = AccountManagerService.get(new Host(OWNER));
			// No installed services in this test. Only the direct cache hit should be used.
			Field cache = AccountManagerService.class.getDeclaredField("mAuthenticatorCache");
			cache.setAccessible(true);
			Object authenticators = cache.get(service);
			Field services = authenticators.getClass().getDeclaredField("mServices");
			services.setAccessible(true);
			services.set(authenticators, Collections.emptyList());
			assertTrue(owner.addAccountExplicitly(FIRST, null, null, Collections.singletonMap(CLIENT, VISIBILITY_VISIBLE)));
			assertTrue(owner.addAccountExplicitly(SECOND, null, null));
			assertEquals(Arrays.asList(FIRST), Arrays.asList(client.getAccountsByTypeAndFeatures(FIRST.type, null,
			        null, null).getResult(5, TimeUnit.SECONDS)));
			owner.setAuthToken(FIRST, "test", "value");
			assertEquals("value", client.blockingGetAuthToken(FIRST, "test", false));
			assertTrue(owner.setAccountVisibility(FIRST, CLIENT, VISIBILITY_NOT_VISIBLE));
			try {
				client.blockingGetAuthToken(FIRST, "test", false);
				fail("revoked account returned a cached token");
			} catch (IllegalArgumentException expected) {
				assertEquals("account is not visible", expected.getMessage());
			}
			assertEquals(0, client.getAccountsByTypeAndFeatures(FIRST.type, new String[0],
			        null, null).getResult(5, TimeUnit.SECONDS).length);
		} finally {
			instance.set(null, previous);
		}
	}
}
