// SPDX-License-Identifier: GPL-3.0-only
package android.content.pm;

import android.content.ComponentName;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.IntentSender;
import android.content.res.Resources;
import android.graphics.drawable.Drawable;
import android.os.Bundle;
import android.os.Parcel;
import android.os.UserHandle;
import java.io.File;
import java.lang.reflect.Field;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Properties;
import junit.framework.TestCase;
import static android.content.pm.PackageManager.*;

public class PackageQueryTest extends TestCase {
	public void testMissingIconUsesDefault() {
		PackageManager pm = new PackageManager();
		ApplicationInfo info = new ApplicationInfo();
		info.packageName = "android";
		info.icon = 0x01ffffff;
		assertNull(pm.getDrawable(info.packageName, 0, info));
		assertNull(pm.getDrawable(info.packageName, info.icon, info));
		assertNotNull(info.loadIcon(pm));
	}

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

	private static ContextWrapper context(PackageManager manager) {
		return new ContextWrapper(null) {
			@Override public PackageManager getPackageManager() { return manager; }
		};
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

	public void testInstantAndHiddenStateStayScopedToPackageAndUser() throws Exception {
		ApplicationInfo app = registry.store.applicationInfo;
		assertFalse(registry.isInstantApp(APP));
		app.privateFlags |= ApplicationInfo.PRIVATE_FLAG_INSTANT | ApplicationInfo.PRIVATE_FLAG_HIDDEN;
		assertTrue(registry.isInstantApp(APP));
		assertFalse(registry.isInstantApp(OTHER));
		assertFalse(registry.isInstantApp("absent"));
		assertTrue(registry.getApplicationBlockedSettingAsUser(APP, android.os.Process.myUserHandle()));
		assertFalse(registry.getApplicationBlockedSettingAsUser(APP, new UserHandle(UserHandle.myUserId() + 1)));
		assertSame(app, ((PackageItemInfo)app).getApplicationInfo());
		assertSame(app, ((PackageItemInfo)registry.entry).getApplicationInfo());
		assertNull(new PackageItemInfo().getApplicationInfo());
		missing(() -> registry.getInstallSourceInfo("absent"));
	}

	public void testMultiInstanceComponentOverridesApplication() throws Exception {
		String key = "android.window.PROPERTY_SUPPORTS_MULTI_INSTANCE_SYSTEM_UI";
		LauncherActivityInfo activity = new LauncherActivityInfo(context(registry), registry.entry,
		    android.os.Process.myUserHandle());
		assertFalse(activity.supportsMultiInstance());
		registry.store.addProperty(new Property(key, true, APP, null));
		assertTrue(activity.supportsMultiInstance());
		missing(() -> registry.getProperty(key, ENTRY));
		registry.store.addProperty(new Property(key, false, APP, ENTRY.getClassName()));
		assertFalse(activity.supportsMultiInstance());
		assertTrue(registry.getProperty(key, APP).getBoolean());
		assertEquals(ENTRY.getClassName(), registry.getProperty(key, ENTRY).getClassName());
		missing(() -> registry.getProperty(key, new ComponentName(OTHER, ENTRY.getClassName())));
	}

	public void testHomeActivityListAndExplicitDefault() {
		List<ResolveInfo> homes = new ArrayList<>();
		Registry manager = new Registry() {
			@Override public List<ResolveInfo> queryIntentActivities(Intent intent, int flags) {
				assertEquals(Intent.ACTION_MAIN, intent.getAction());
				assertTrue(intent.hasCategory(Intent.CATEGORY_HOME));
				assertTrue((flags & MATCH_DEFAULT_ONLY) != 0);
				return homes;
			}
			@Override public int getPreferredActivities(List<IntentFilter> filters,
			    List<ComponentName> activities, String name) {
				IntentFilter filter = new IntentFilter(Intent.ACTION_MAIN);
				filter.addCategory(Intent.CATEGORY_HOME);
				filters.add(filter);
				activities.add(ENTRY);
				return 1;
			}
		};
		ArrayList<ResolveInfo> results = new ArrayList<>();
		results.add(new ResolveInfo());
		assertNull(manager.getHomeActivities(results));
		assertTrue(results.isEmpty());
		ResolveInfo info = new ResolveInfo();
		info.activityInfo = registry.entry;
		homes.add(info);
		assertEquals(ENTRY, manager.getHomeActivities(results));
		assertEquals(homes, results);
		assertEquals(0, registry.getPreferredActivities(null, null, null));
		assertTrue(registry.getPreferredPackages(0).isEmpty());
	}

	public void testSharedLibraryNamesCollapseVersions() {
		assertNull(registry.getSystemSharedLibraryNames());
		Registry manager = new Registry() {
			@Override public List<SharedLibraryInfo> getSharedLibraries(int flags) {
				return Arrays.asList(
				    new SharedLibraryInfo(null, APP, "lib", 1, SharedLibraryInfo.TYPE_STATIC, false),
				    new SharedLibraryInfo(null, APP, "lib", 2, SharedLibraryInfo.TYPE_STATIC, false),
				    new SharedLibraryInfo(null, OTHER, "sdk", 1, SharedLibraryInfo.TYPE_SDK_PACKAGE, false));
			}
		};
		assertEquals(Arrays.asList("lib", "sdk"), Arrays.asList(manager.getSystemSharedLibraryNames()));
	}

	public void testLauncherMarketAndSystemAppsRespectUser() {
		UserHandle owner = android.os.Process.myUserHandle();
		UserHandle other = new UserHandle(UserHandle.myUserId() + 1);
		Registry manager = new Registry() {
			@Override public InstallSourceInfo getInstallSourceInfo(String name) {
				assertEquals(OTHER, name);
				return new InstallSourceInfo(APP, null, null, APP);
			}
			@Override public List<ResolveInfo> queryIntentActivities(Intent intent, int flags) {
				assertEquals(Intent.ACTION_MAIN, intent.getAction());
				assertTrue(intent.hasCategory(Intent.CATEGORY_APP_MARKET));
				if (!APP.equals(intent.getPackage())) return Collections.emptyList();
				ResolveInfo info = new ResolveInfo();
				info.activityInfo = entry;
				return Collections.singletonList(info);
			}
		};
		manager.store.applicationInfo.flags |= ApplicationInfo.FLAG_SYSTEM;
		LauncherApps launcher = new LauncherApps(context(manager));
		assertEquals(Collections.singletonList(APP), launcher.getPreInstalledSystemPackages(owner));
		assertTrue(launcher.getPreInstalledSystemPackages(other).isEmpty());
		manager.entry.exported = false;
		assertNull(launcher.getAppMarketActivityIntent(OTHER, owner));
		manager.entry.exported = true;
		assertNull(launcher.getAppMarketActivityIntent(OTHER, other));
		assertNull(launcher.getAppMarketActivityIntent("unknown", owner));
		IntentSender sender = launcher.getAppMarketActivityIntent(OTHER, owner);
		assertNotNull(sender);
		assertTrue(sender.getPendingIntent().isImmutable());
		assertEquals(ENTRY, sender.getPendingIntent().getIntent().getComponent());
	}

	public void testSigningHistoryAndSchemeSurviveCopyAndParcel() {
		Signature first = new Signature(new byte[]{1});
		Signature current = new Signature(new byte[]{2});
		Signature[] history = {first, current};
		SigningInfo signing = new SigningInfo(SigningInfo.VERSION_SIGNING_BLOCK_V3,
		    Collections.singleton(current), null, Arrays.asList(history));
		history[0] = current;
		SigningInfo copy = new SigningInfo(signing);
		copy.getSigningCertificateHistory()[0] = current;
		Parcel parcel = Parcel.obtain();
		try {
			copy.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			SigningInfo restored = SigningInfo.CREATOR.createFromParcel(parcel);
			assertEquals(SigningInfo.VERSION_SIGNING_BLOCK_V3, restored.getSchemeVersion());
			assertTrue(restored.hasPastSigningCertificates());
			assertEquals(Arrays.asList(first, current), Arrays.asList(restored.getSigningCertificateHistory()));
			assertTrue(restored.signersMatchExactly(signing));
			assertFalse(restored.signersMatchExactly(new SigningInfo(new Signature[]{first})));
		} finally {
			parcel.recycle();
		}
		SigningInfo single = new SigningInfo(1, Collections.singleton(first), null, Collections.singleton(first));
		assertFalse(single.hasPastSigningCertificates());
		assertEquals(first, single.getSigningCertificateHistory()[0]);
		SigningInfo multiple = new SigningInfo(new Signature[]{first, current});
		assertNull(multiple.getSigningCertificateHistory());
		assertTrue(multiple.signersMatchExactly(new SigningInfo(new Signature[]{current, first})));
		assertEquals(0, new SigningInfo().getSchemeVersion());
	}

	public void testSignatureQueriesDoNotTrustExtractedMetadata() {
		Registry manager = new Registry() {
			@Override public String[] getPackagesForUid(int uid) {
				if (uid == 1) return new String[]{APP};
				if (uid == 2) return new String[]{OTHER};
				if (uid == 3) return new String[]{APP, OTHER};
				return null;
			}
		};
		assertEquals(SIGNATURE_UNKNOWN_PACKAGE, manager.checkSignatures(APP, "missing"));
		assertEquals(SIGNATURE_UNKNOWN_PACKAGE, manager.checkSignatures(1, 99));
		assertEquals(SIGNATURE_NEITHER_SIGNED, manager.checkSignatures(APP, APP));
		assertEquals(SIGNATURE_NO_MATCH, manager.checkSignatures(APP, OTHER));
		manager.store.mSignatures = new Signature[]{new Signature(new byte[]{1})};
		assertEquals(SIGNATURE_MATCH, manager.checkSignatures(1, 1));
		assertEquals(SIGNATURE_FIRST_NOT_SIGNED, manager.checkSignatures(OTHER, APP));
		assertEquals(SIGNATURE_SECOND_NOT_SIGNED, manager.checkSignatures(1, 2));
		manager.reader.mSignatures = manager.store.mSignatures.clone();
		assertEquals(SIGNATURE_NO_MATCH, manager.checkSignatures(APP, OTHER));
		assertEquals(SIGNATURE_NO_MATCH, manager.checkSignatures(1, 3));
		assertEquals(SIGNATURE_NO_MATCH, manager.checkSignatures(3, 3));
	}

	public void testPackageLiteReadsOnlyTheRequestedArchive() throws Exception {
		File archive = File.createTempFile("pm-empty", ".apk");
		try {
			try (java.util.zip.ZipOutputStream output = new java.util.zip.ZipOutputStream(
			    new java.io.FileOutputStream(archive))) {
				output.putNextEntry(new java.util.zip.ZipEntry("classes.dex"));
				output.closeEntry();
			}
			assertNull(PackageParser.parsePackageLite(archive.getAbsolutePath(), 0));
			// Exercise a real compiled manifest without carrying a binary APK fixture.
			try (java.io.InputStream manifest = Resources.getSystem().getAssets().openNonAsset("AndroidManifest.xml");
			     java.util.zip.ZipOutputStream output = new java.util.zip.ZipOutputStream(
			         new java.io.FileOutputStream(archive))) {
				output.putNextEntry(new java.util.zip.ZipEntry("AndroidManifest.xml"));
				byte[] buffer = new byte[8192];
				int count;
				while ((count = manifest.read(buffer)) != -1) output.write(buffer, 0, count);
				output.closeEntry();
			}
			PackageParser.PackageLite info = PackageParser.parsePackageLite(
			    archive.getAbsolutePath(), PackageParser.PARSE_MUST_BE_APK);
			assertNotNull(info);
			assertEquals("android", info.packageName);
		} finally {
			archive.delete();
		}
	}
}
