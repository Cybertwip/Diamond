// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.app.ActivityThread;
import android.atl.ATLLoadedApp;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.PathPermission;
import android.content.pm.ProviderInfo;
import android.content.res.Configuration;
import android.content.res.Resources;
import android.database.AbstractCursor;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.PatternMatcher;
import android.os.Process;
import android.os.UserHandle;
import android.view.Display;
import java.util.ArrayList;
import java.util.Collections;
import junit.framework.TestCase;

public class ContentProviderAccessTest extends TestCase {
	private static final int READ = Intent.FLAG_GRANT_READ_URI_PERMISSION;
	private static final int WRITE = Intent.FLAG_GRANT_WRITE_URI_PERMISSION;
	private static final Uri OPEN = Uri.parse("content://org.example.store/open");
	private static final Uri PRIVATE = Uri.parse("content://org.example.store/private/key");
	private final Provider provider = new Provider();
	private final ProviderInfo info = new ProviderInfo();
	private Context app;
	private String allowed;
	private int grant;

	private static final class Provider extends ContentProvider {
		Uri last;
		int writes;
		@Override public boolean onCreate() { return true; }
		@Override public String getType(Uri uri) { last = uri; return "text/plain"; }
		@Override public Cursor query(Uri uri, String[] projection, String where, String[] args, String order) {
			last = uri;
			return null;
		}
		@Override public Uri insert(Uri uri, ContentValues values) { writes++; return last = uri; }
		@Override public int delete(Uri uri, String where, String[] args) { writes++; last = uri; return 1; }
		@Override public int update(Uri uri, ContentValues values, String where, String[] args) {
			writes++;
			last = uri;
			return 1;
		}
	}

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		app = ActivityThread.currentApplication();
		info.authority = "org.example.store;org.example.alias";
		info.exported = true;
		info.packageName = "org.example.foreign";
		info.applicationInfo = new ApplicationInfo();
		info.applicationInfo.uid = Process.myUid();
	}

	private void attach() {
		provider.attachInfo(new ContextWrapper(app) {
			@Override public int checkPermission(String name, int pid, int uid) {
				return name.equals(allowed) ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
			}
			@Override public int checkUriPermission(Uri uri, int pid, int uid, int mode) {
				return PRIVATE.equals(uri) && (grant & mode) == mode
				    ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
			}
		}, info);
	}

	private interface Call { void run() throws Exception; }
	private static void denied(Call call) throws Exception {
		try {
			call.run();
			fail("Unauthorized provider operation");
		} catch (SecurityException expected) {}
	}

	public void testAuthorityUserAndNormalization() throws Exception {
		attach();
		assertSame(OPEN, provider.validateIncomingUri(OPEN));
		Uri encoded = Uri.parse("content://org.example.alias//a///b%2Fc?q=//foo#part");
		assertEquals("content://org.example.alias/a/b%2Fc?q=//foo#part", provider.validateIncomingUri(encoded).toString());
		denied(() -> provider.validateIncomingUri(Uri.parse("content://another/open")));
		denied(() -> provider.validateIncomingUri(Uri.parse("content://x@org.example.store/open")));
		denied(() -> provider.validateIncomingUri(Uri.parse("content://" + (UserHandle.myUserId() + 1) + "@org.example.store/open")));
		ContentResolver resolver = ContentResolver.wrap(provider);
		resolver.query(Uri.parse("content://" + UserHandle.myUserId() + "@org.example.store//open"), null, null, null);
		assertEquals(OPEN, provider.last);
		denied(() -> resolver.call("another", "ignored", null, null));
	}

	public void testComponentAndPathPermissions() throws Exception {
		info.writePermission = "write.all";
		info.pathPermissions = new PathPermission[]{
			new PathPermission("/private", PatternMatcher.PATTERN_PREFIX, "read.private", "write.private")};
		attach();
		ContentResolver resolver = ContentResolver.wrap(provider);
		resolver.query(OPEN, null, null, null);
		assertEquals(OPEN, provider.last);
		denied(() -> resolver.query(PRIVATE, null, null, null));
		denied(() -> resolver.query(Uri.parse("content://org.example.store//private//key"), null, null, null));
		denied(() -> resolver.delete(OPEN, null));
		assertEquals(0, provider.writes);
		allowed = "read.private";
		assertEquals(0, provider.enforceReadPermissionInner(PRIVATE));
		denied(() -> provider.enforceWritePermissionInner(PRIVATE));
		allowed = "write.private";
		assertEquals(1, resolver.delete(PRIVATE, null));
		denied(() -> resolver.delete(OPEN, null));
		allowed = "write.all";
		assertEquals(1, resolver.delete(PRIVATE, null));
		assertEquals(1, resolver.delete(OPEN, null));
	}

	public void testSharedProcessDoesNotConferOwnership() throws Exception {
		info.exported = false;
		attach();
		try (ContentProviderClient client = new ContentProviderClient(provider, info.authority)) {
			assertNull(client.getLocalContentProvider());
			denied(() -> client.query(OPEN, null, null, null));
			denied(() -> client.insert(PRIVATE, new ContentValues()));
			grant = READ;
			client.query(PRIVATE, null, null, null);
			assertEquals(PRIVATE, provider.last);
			denied(() -> client.delete(PRIVATE, null));
			grant = WRITE;
			assertEquals(1, client.delete(PRIVATE, null));
			denied(() -> client.delete(OPEN, null));
			denied(() -> client.query(PRIVATE, null, null, null));
		}
	}

	public void testBatchChecksAllOperationsBeforeWriting() throws Exception {
		info.pathPermissions = new PathPermission[]{
			new PathPermission("/private", PatternMatcher.PATTERN_PREFIX, null, "write.private")};
		attach();
		ArrayList<ContentProviderOperation> operations = new ArrayList<>();
		operations.add(ContentProviderOperation.newDelete(OPEN).build());
		operations.add(ContentProviderOperation.newDelete(Uri.parse("content://org.example.store//private/key")).build());
		ContentResolver resolver = ContentResolver.wrap(provider);
		denied(() -> resolver.applyBatch(OPEN.getAuthority(), operations));
		assertEquals(0, provider.writes);
		allowed = "write.private";
		assertEquals(2, resolver.applyBatch(OPEN.getAuthority(), operations).length);
		assertEquals(2, provider.writes);
		assertEquals(PRIVATE, provider.last);
	}

	public void testProviderOwnerAccessAndLocalBinderDenials() throws Exception {
		assertEquals(Process.myUid(), android.os.Binder.getCallingUid());
		assertEquals(Process.myUid(), app.getApplicationInfo().uid);
		info.exported = false;
		info.packageName = app.getPackageName();
		attach();
		assertEquals(0, provider.enforceReadPermissionInner(PRIVATE));
		assertEquals(0, provider.enforceWritePermissionInner(PRIVATE));
		assertEquals(-1, app.checkCallingPermission("android.permission.READ_PHONE_STATE"));
		assertEquals(-1, app.checkCallingUriPermission(OPEN, READ));
		assertEquals(-1, app.checkCallingOrSelfUriPermission(OPEN, WRITE));
		assertEquals(-1, app.checkCallingOrSelfUriPermissions(Collections.singletonList(OPEN), READ)[0]);
		assertEquals(-1, app.checkPermission("android.permission.READ_PHONE_STATE", Process.myPid(), Process.myUid() + 1));
		denied(() -> app.grantUriPermission(app.getPackageName(), OPEN, READ));
		try {
			app.checkCallingPermission(null);
			fail();
		} catch (IllegalArgumentException expected) {}
	}

	// Exercise the Context defaults independently from ContextImpl and ContextWrapper overrides.
	private static final class Base extends Context {
		@Override public Resources.Theme getTheme() { return null; }
		@Override public ApplicationInfo getApplicationInfo() { return null; }
		@Override public Object getSystemService(String name) { return null; }
		@Override public String getSystemServiceName(Class<?> type) { return null; }
		@Override public Resources getResources() { return null; }
		@Override public ClassLoader getClassLoader() { return null; }
		@Override public ComponentName startService(Intent i) { return null; }
		@Override public boolean stopService(Intent i) { return false; }
		@Override public boolean bindService(Intent i, ServiceConnection c, int flags) { return false; }
		@Override public void startActivity(Intent i) {}
		@Override public void setTheme(int theme) {}
		@Override public boolean isRestricted() { return false; }
		@Override public Context createPackageContext(String name, int flags) { return null; }
		@Override public Context createConfigurationContext(Configuration config) { return null; }
		@Override public Context createDisplayContext(Display display) { return null; }
		@Override public Context createContextForSplit(String split) { return null; }
		@Override public boolean isDeviceProtectedStorage() { return false; }
		@Override public Context createDeviceProtectedStorageContext() { return null; }
		@Override public Context createCredentialProtectedStorageContext() { return null; }
		@Override public int getThemeResId() { return 0; }
		@Override public ATLLoadedApp get_atl_loaded_app() { return null; }
	}

	private static void mustOverride(Call call) throws Exception {
		try {
			call.run();
			fail();
		} catch (RuntimeException expected) {
			assertEquals("Not implemented. Must override in a subclass.", expected.getMessage());
		}
	}

	public void testUnmanagedApplicationRestrictions() {
		RestrictionsManager manager = new RestrictionsManager();
		assertFalse(manager.hasRestrictionsProvider());
		Bundle first = manager.getApplicationRestrictions();
		assertTrue(first.isEmpty());
		first.putBoolean("policy", true);
		assertTrue(manager.getApplicationRestrictions().isEmpty());
	}

	public void testDefaultCursorRespondLeavesExtrasAlone() {
		try (AbstractCursor cursor = new MatrixCursor(new String[]{"column"})) {
			Bundle extras = new Bundle();
			extras.putInt("key", 1);
			cursor.setExtras(extras);
			Bundle request = new Bundle();
			request.putInt("key", 2);
			assertSame(Bundle.EMPTY, cursor.respond(request));
			assertEquals(1, cursor.getExtras().getInt("key"));
		}
	}

	public void testBaseContextAndServiceBindings() throws Exception {
		Base base = new Base();
		mustOverride(() -> base.isUiContext());
		mustOverride(() -> base.getDisplay());
		mustOverride(() -> base.createWindowContext(1, null));
		mustOverride(() -> base.createWindowContext(null, 1, null));
		assertEquals(Context.DEVICE_ID_DEFAULT, base.getDeviceId());
		app.revokeSelfPermissionsOnKill(Collections.emptyList());
		try {
			app.revokeSelfPermissionOnKill("org.example.nonexistent");
			fail();
		} catch (IllegalArgumentException expected) {}
		ServiceConnection connection = (name, binder) -> fail("Unexpected service connection");
		connection.onServiceDisconnected(new ComponentName(app, "org.example.Missing"));
		try {
			app.updateServiceGroup(connection, 2, 1);
			fail();
		} catch (IllegalArgumentException expected) {}
		try {
			base.unbindService(connection);
			fail();
		} catch (IllegalArgumentException expected) {}
		assertFalse(app.startInstrumentation(new ComponentName(app, "org.example.Missing"), null, null));
	}
}
