// SPDX-License-Identifier: GPL-3.0-only
package android.content.pm;

import android.content.ComponentName;
import android.content.Intent;
import android.content.res.Resources;
import android.graphics.drawable.Drawable;
import android.os.Bundle;
import android.os.UserHandle;
import java.lang.reflect.Field;
import java.util.Arrays;
import java.util.List;
import java.util.Properties;
import junit.framework.TestCase;
import static android.content.pm.PackageManager.*;

public class PackageQueryTest extends TestCase {
	private static final String APP = "org.example.store", OTHER = "org.example.reader";
	private static final String CALL = "android.permission.CALL_PHONE";
	private static final ComponentName ENTRY = new ComponentName(APP, APP + ".Entry");
	private final Registry registry = new Registry();
	private final Properties states = new Properties();
	private Field savedStates;
	private Object previous;

	private static class Registry extends PackageManager {
		final PackageParser.Package store = new PackageParser.Package(APP);
		final PackageParser.Package reader = new PackageParser.Package(OTHER);
		final ActivityInfo entry = new ActivityInfo();
		final ServiceInfo service = new ServiceInfo();
		final ProviderInfo provider = new ProviderInfo();
		final InstrumentationInfo runner = new InstrumentationInfo();
		int drawable;
		String resourcePackage;

		Registry() {
			store.applicationInfo.uid = 12345;
			store.applicationInfo.logo = 7;
			store.mAppMetaData = new Bundle();
			store.mAppMetaData.putString("channel", "release");
			for (ComponentInfo item : new ComponentInfo[]{entry, service, provider}) {
				item.name = ENTRY.getClassName();
				item.packageName = APP;
				item.applicationInfo = store.applicationInfo;
			}
			entry.logo = 9;
			entry.metaData = new Bundle(store.mAppMetaData);
			runner.packageName = APP;
			runner.name = ENTRY.getClassName();
			runner.targetPackage = OTHER;
		}

		@Override PackageParser.Package parsedPackage(String name) {
			return APP.equals(name) ? store : OTHER.equals(name) ? reader : null;
		}

		@Override List<String> visiblePackageNames() { return Arrays.asList(APP, OTHER); }

		@Override public PackageInfo getPackageInfo(String name, int flags) throws NameNotFoundException {
			PackageInfo pkg = super.getPackageInfo(name, flags);
			if (APP.equals(name)) {
				if ((flags & GET_ACTIVITIES) != 0) pkg.activities = new ActivityInfo[]{entry};
				if ((flags & GET_RECEIVERS) != 0) pkg.receivers = new ActivityInfo[]{entry};
				if ((flags & GET_SERVICES) != 0) pkg.services = new ServiceInfo[]{service};
				if ((flags & GET_PROVIDERS) != 0) pkg.providers = new ProviderInfo[]{provider};
				if ((flags & GET_INSTRUMENTATION) != 0) pkg.instrumentation = new InstrumentationInfo[]{runner};
			}
			return pkg;
		}

		@Override public Drawable getDrawable(String pkg, int id, ApplicationInfo app) {
			drawable = id;
			return null;
		}

		@Override public Resources getResourcesForApplication(ApplicationInfo info) {
			resourcePackage = info.packageName;
			return null;
		}
	}

	@Override protected void setUp() throws Exception {
		savedStates = PackageManager.class.getDeclaredField("enabledStates");
		savedStates.setAccessible(true);
		previous = savedStates.get(null);
		savedStates.set(null, states);
	}

	@Override protected void tearDown() throws Exception { savedStates.set(null, previous); }

	private interface Lookup { void query() throws Exception; }
	private void missing(Lookup lookup) throws Exception {
		try {
			lookup.query();
			fail("Expected a missing package or component");
		} catch (NameNotFoundException expected) {}
	}

	public void testApplicationSnapshots() throws Exception {
		assertEquals(12345, registry.getPackageUid(APP, PackageInfoFlags.of(0)));
		assertEquals(0, registry.getPackageGids(APP).length);
		assertEquals(0, registry.getPackageGids(APP, PackageInfoFlags.of(GET_GIDS)).length);
		assertNull(registry.getApplicationInfo(APP, 0).metaData);
		ApplicationInfo info = registry.getApplicationInfo(APP, ApplicationInfoFlags.of(GET_META_DATA));
		info.metaData.clear();
		info.uid = -1;
		assertEquals("release", registry.getPackageInfo(APP, GET_META_DATA).applicationInfo.metaData.getString("channel"));
		assertEquals(12345, registry.getPackageUid(APP, 0));
		assertFalse(registry.isPackageSuspended(APP));
		registry.store.applicationInfo.flags |= ApplicationInfo.FLAG_SUSPENDED;
		assertTrue(registry.isPackageSuspended(APP));
		missing(() -> registry.getPackageGids("missing"));
		String[] names = {APP, "missing"};
		assertNotSame(names, registry.currentToCanonicalPackageNames(names));
		assertTrue(Arrays.equals(names, registry.canonicalToCurrentPackageNames(names)));
	}

	public void testExactComponentAndEnabledOverrides() throws Exception {
		assertEquals(APP, registry.getReceiverInfo(ENTRY, ComponentInfoFlags.of(0)).packageName);
		assertEquals(APP, registry.getProviderInfo(ENTRY, 0).packageName);
		assertEquals(APP, registry.getServiceInfo(ENTRY, 0).packageName);
		ActivityInfo copy = registry.getActivityInfo(ENTRY, GET_META_DATA);
		copy.metaData.clear();
		assertEquals("release", registry.entry.metaData.getString("channel"));
		assertNull(registry.getActivityInfo(ENTRY, 0).metaData);
		registry.entry.enabled = false;
		missing(() -> registry.getActivityInfo(ENTRY, 0));
		assertFalse(registry.getActivityInfo(ENTRY, GET_DISABLED_COMPONENTS).enabled);
		states.setProperty(ENTRY.flattenToString(), Integer.toString(COMPONENT_ENABLED_STATE_ENABLED));
		assertEquals(APP, registry.getActivityInfo(ENTRY, 0).packageName);
		states.setProperty("package:" + APP, Integer.toString(COMPONENT_ENABLED_STATE_DISABLED));
		missing(() -> registry.getServiceInfo(ENTRY, 0));
	}

	public void testIntentScopeAndUsers() {
		Intent intent = new Intent(Intent.ACTION_VIEW).setComponent(ENTRY);
		assertEquals(APP, registry.resolveActivityAsUser(intent, 0, UserHandle.USER_CURRENT).activityInfo.packageName);
		assertEquals(1, registry.queryIntentActivitiesAsUser(intent, 0, UserHandle.myUserId()).size());
		assertNull(registry.resolveActivityAsUser(intent, 0, UserHandle.myUserId() + 1));
		assertNull(registry.resolveActivity(intent.setComponent(new ComponentName(OTHER, ENTRY.getClassName())), 0));
		assertTrue(registry.queryIntentActivities(new Intent(Intent.ACTION_MAIN).setPackage("missing"), 0).isEmpty());
	}

	public void testResourceAndInstrumentationQueries() throws Exception {
		registry.getResourcesForActivity(ENTRY);
		assertEquals(APP, registry.resourcePackage);
		registry.getApplicationLogo(APP);
		assertEquals(7, registry.drawable);
		assertEquals(OTHER, registry.getInstrumentationInfo(ENTRY, 0).targetPackage);
		assertEquals(1, registry.queryInstrumentation(OTHER, 0).size());
		assertTrue(registry.queryInstrumentation(APP, 0).isEmpty());
		assertNotSame(registry.runner, registry.queryInstrumentation(null, 0).get(0));
		missing(() -> registry.getResourcesForActivity(new ComponentName(APP, "absent")));
	}

	public void testPermissionGroupDeclarations() throws Exception {
		PackageParser.PermissionGroup group = new PackageParser.PermissionGroup(registry.store);
		group.info.name = "test.group";
		group.metaData = new Bundle(registry.store.mAppMetaData);
		registry.store.permissionGroups.add(group);
		PackageParser.Permission permission = new PackageParser.Permission(registry.store);
		permission.info.name = "test.permission";
		permission.info.group = group.info.name;
		registry.store.permissions.add(permission);
		assertEquals(1, registry.getAllPermissionGroups(0).size());
		assertNull(registry.getPermissionGroupInfo(group.info.name, 0).metaData);
		assertEquals("release", registry.getPermissionGroupInfo(group.info.name, GET_META_DATA).metaData.getString("channel"));
		assertEquals(permission.info.name, registry.queryPermissionsByGroup(group.info.name, 0).get(0).name);
		assertTrue(registry.queryPermissionsByGroup(null, 0).isEmpty());
		missing(() -> registry.queryPermissionsByGroup("missing", 0));
	}

	public void testGrantsUseQueriedManifest() throws Exception {
		registry.store.requestedPermissions.addAll(Arrays.asList(CALL, "android.permission.ACCESS_NETWORK_STATE"));
		registry.store.requestedPermissionsRequired.addAll(Arrays.asList(true, true));
		assertEquals(PERMISSION_GRANTED, registry.checkPermission(CALL, APP));
		assertEquals(PERMISSION_DENIED, registry.checkPermission(CALL, OTHER));
		List<PackageInfo> holders = registry.getPackagesHoldingPermissions(new String[]{CALL, CALL}, 0);
		assertEquals(1, holders.size());
		assertEquals(1, holders.get(0).requestedPermissions.length);
		PackageInfo full = registry.getPackagesHoldingPermissions(new String[]{CALL}, PackageInfoFlags.of(GET_PERMISSIONS)).get(0);
		assertEquals(2, full.requestedPermissions.length);
		assertTrue((full.requestedPermissionsFlags[0] & PackageInfo.REQUESTED_PERMISSION_GRANTED) != 0);
	}
}
