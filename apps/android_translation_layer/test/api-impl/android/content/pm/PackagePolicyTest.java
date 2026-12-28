// SPDX-License-Identifier: GPL-3.0-only
package android.content.pm;

import android.app.ActivityThread;
import android.app.usage.NetworkStats;
import android.app.usage.NetworkStatsManager;
import android.app.usage.UsageStatsManager;
import android.net.ConnectivityManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.IntentFilter;
import android.graphics.drawable.ColorDrawable;
import android.os.Parcel;
import android.os.Process;
import android.os.UserHandle;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import junit.framework.TestCase;

public class PackagePolicyTest extends TestCase {
	private static final String APP = "org.example.registry";
	private final Registry pm = new Registry();

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	private static final class Registry extends PackageManager {
		final PackageParser.Package app = new PackageParser.Package(APP);
		String allowed;

		Registry() {
			app.applicationInfo.targetSdkVersion = 36;
		}

		@Override PackageParser.Package callingPackage() { return app; }
		@Override PackageParser.Package parsedPackage(String name) { return APP.equals(name) ? app : null; }
		@Override List<String> visiblePackageNames() { return Collections.singletonList(APP); }
		@Override public int checkPermission(String permission, String pkg) {
			return APP.equals(pkg) && permission.equals(allowed) ? PERMISSION_GRANTED : PERMISSION_DENIED;
		}
	}

	private interface Call { void run() throws Exception; }
	private static void denied(Call call) throws Exception {
		try {
			call.run();
			fail("Privileged package operation was accepted");
		} catch (SecurityException expected) {}
	}

	public void testPermissionTreeOwnershipAndDefensiveCopies() throws Exception {
		PermissionInfo info = new PermissionInfo();
		info.name = APP + ".tree.child";
		info.packageName = "org.example.other";
		info.nonLocalizedLabel = "View history";
		denied(() -> pm.addPermission(info));
		denied(() -> pm.removePermission(info.name));
		PackageParser.Permission tree = new PackageParser.Permission(pm.app);
		tree.info.name = APP + ".tree";
		tree.tree = true;
		pm.app.permissions.add(tree);
		info.nonLocalizedLabel = null;
		denied(() -> pm.addPermission(info));
		info.nonLocalizedLabel = "View history";
		assertTrue(pm.addPermission(info));
		info.nonLocalizedLabel = "Updated";
		assertEquals("View history", pm.getPermissionInfo(info.name, 0).nonLocalizedLabel);
		assertFalse(pm.addPermissionAsync(info));
		PermissionInfo snapshot = pm.getPermissionInfo(info.name, 0);
		assertEquals(APP, snapshot.packageName);
		snapshot.nonLocalizedLabel = "modified copy";
		assertEquals("Updated", pm.queryPermissionsByGroup(null, 0).get(0).nonLocalizedLabel);
		denied(() -> pm.removePermission(tree.info.name));
		denied(() -> pm.removePermission(APP + ".treehouse.child"));
		pm.removePermission(info.name);
		assertTrue(pm.queryPermissionsByGroup(null, 0).isEmpty());
		PackageParser.Permission declared = new PackageParser.Permission(pm.app);
		declared.info.name = info.name;
		pm.app.permissions.add(declared);
		denied(() -> pm.addPermission(info));
		denied(() -> pm.removePermission(info.name));
	}

	public void testPrivilegedPackageOperationsFailClosed() throws Exception {
		denied(() -> pm.grantPermission(APP, "android.permission.CAMERA"));
		denied(() -> pm.revokePermission(APP, "android.permission.CAMERA"));
		denied(() -> pm.installPackage(null, null, 0, APP));
		denied(() -> pm.installPackageWithVerification(null, null, 0, APP, null, null, null));
		denied(() -> pm.installPackageWithVerificationAndEncryption(null, null, 0, APP, null, null));
		denied(() -> pm.installExistingPackage(APP));
		denied(() -> pm.deletePackage(APP, null, 0));
		denied(() -> pm.movePackage(APP, null, 0));
		denied(() -> pm.setApplicationBlockedSettingAsUser(APP, true, Process.myUserHandle()));
		denied(() -> pm.clearApplicationUserData(APP, null));
		denied(() -> pm.deleteApplicationCacheFiles(APP, null));
		denied(() -> pm.freeStorage(1, null));
		denied(() -> pm.freeStorageAndNotify(1, null));
		denied(() -> pm.verifyPendingInstall(7, 1));
		denied(() -> pm.extendVerificationTimeout(7, 1, 100));
		denied(() -> pm.getVerifierDeviceIdentity());
		denied(() -> pm.setInstallerPackageName(APP, APP));
		try {
			pm.setInstallerPackageName("org.example.missing", APP);
			fail();
		} catch (IllegalArgumentException expected) {}
		pm.allowed = "android.permission.PACKAGE_VERIFICATION_AGENT";
		pm.verifyPendingInstall(7, 1);
		pm.extendVerificationTimeout(7, 1, 100);
		denied(() -> pm.deletePackage(APP, null, 0));
		try {
			pm.getVerifierDeviceIdentity();
			fail();
		} catch (UnsupportedOperationException expected) {}
	}

	public void testLegacyStatsObserver() {
		try {
			pm.getPackageSizeInfo(APP, 0, null);
			fail();
		} catch (UnsupportedOperationException expected) {}
		pm.app.applicationInfo.targetSdkVersion = 25;
		boolean[] called = {false};
		pm.getPackageSizeInfo(APP, new IPackageStatsObserver() {
			@Override public void onGetStatsCompleted(PackageStats stats, boolean success) {
				called[0] = true;
				assertNull(stats);
				assertFalse(success);
			}
		});
		assertTrue(called[0]);
	}

	public void testPreferredActivityPolicy() throws Exception {
		IntentFilter filter = new IntentFilter(Intent.ACTION_MAIN);
		ComponentName component = new ComponentName(APP, APP + ".Launcher");
		ComponentName[] options = {component};
		denied(() -> pm.addPreferredActivity(filter, 0, options, component));
		denied(() -> pm.addPreferredActivity(filter, 0, options, component, UserHandle.myUserId() + 1));
		denied(() -> pm.replacePreferredActivity(filter, 0, options, component));
		denied(() -> pm.clearPackagePreferredActivities("org.example.other"));
		pm.clearPackagePreferredActivities(APP);
		try {
			pm.replacePreferredActivity(new IntentFilter(), 0, options, component);
			fail();
		} catch (IllegalArgumentException expected) {}
		ArrayList<IntentFilter> filters = new ArrayList<>(Collections.singletonList(filter));
		ArrayList<ComponentName> activities = new ArrayList<>(Collections.singletonList(component));
		assertEquals(0, pm.getPreferredActivities(filters, activities, APP));
		assertTrue(filters.isEmpty());
		assertTrue(activities.isEmpty());
		pm.addPackageToPreferred(APP);
		assertTrue(pm.getPreferredPackages(0).isEmpty());
		pm.removePackageFromPreferred(APP);
		assertTrue(pm.getPreferredPackages(0).isEmpty());
	}

	public void testSingleUserAndLauncherCapabilities() {
		UserHandle self = Process.myUserHandle();
		Context context = new ContextWrapper(ActivityThread.currentApplication()) {
			@Override public PackageManager getPackageManager() { return pm; }
			@Override public int checkSelfPermission(String name) { return pm.checkPermission(name, APP); }
		};
		ActivityInfo activity = new ActivityInfo();
		activity.name = APP + ".Main";
		activity.packageName = APP;
		assertEquals(1f, new LauncherActivityInfo(context, activity, self).getLoadingProgress(), 0f);
		LauncherApps launcher = new LauncherApps(context);
		assertFalse(launcher.hasShortcutHostPermission());
		pm.allowed = "android.permission.ACCESS_SHORTCUTS";
		assertTrue(launcher.hasShortcutHostPermission());
		assertNull(launcher.getPrivateSpaceSettingsIntent());
		assertNull(launcher.getSuspendedPackageLauncherExtras(APP, self));
		assertFalse(launcher.shouldHideFromSuggestions(APP, self));
		try {
			launcher.shouldHideFromSuggestions(null, self);
			fail();
		} catch (NullPointerException expected) {}
		try {
			pm.getUserBadgedIcon(null, null);
			fail();
		} catch (NullPointerException expected) {}
		try {
			pm.getUserBadgedLabel(APP, null);
			fail();
		} catch (NullPointerException expected) {}
		CrossProfileApps profiles = new CrossProfileApps();
		assertTrue(profiles.getTargetUserProfiles().isEmpty());
		assertFalse(profiles.canInteractAcrossProfiles());
		assertFalse(profiles.canRequestInteractAcrossProfiles());
		ColorDrawable icon = new ColorDrawable(0xff113355);
		assertSame(icon, pm.getUserBadgedIcon(icon, self));
		assertSame(APP, pm.getUserBadgedLabel(APP, self));
		assertFalse(pm.isPermissionRevokedByPolicy("android.permission.CAMERA", APP));
		assertFalse(pm.isSafeMode());
		assertEquals(0, new ManifestDigest(new byte[]{1, 2}).describeContents());
	}

	public void testListSliceInlineAndBinderContinuation() {
		List<ComponentName> values = java.util.Arrays.asList(new ComponentName(APP, "a"),
		    new ComponentName(APP, "b"), new ComponentName(APP, "c"));
		for (int limit : new int[]{0, 1, 3}) {
			Parcel parcel = Parcel.obtain();
			try {
				ParceledListSlice<ComponentName> slice = new ParceledListSlice<>(values);
				slice.setInlineCountLimit(limit);
				slice.writeToParcel(parcel, 0);
				assertEquals(limit < values.size() ? 1 : 0, parcel.atl_getBinders() == null ? 0 : parcel.atl_getBinders().size());
				parcel.setDataPosition(0);
				assertEquals(values, ParceledListSlice.CREATOR.createFromParcel(parcel).getList());
				try {
					slice.writeToParcel(parcel, 0);
					fail();
				} catch (IllegalStateException expected) {}
			} finally {
				parcel.recycle();
			}
		}
		Parcel incomplete = Parcel.obtain();
		try {
			incomplete.writeInt(1);
			incomplete.writeParcelableCreator(values.get(0));
			incomplete.writeInt(0);
			incomplete.writeStrongBinder(null);
			incomplete.setDataPosition(0);
			ParceledListSlice.CREATOR.createFromParcel(incomplete);
			fail();
		} catch (android.os.BadParcelableException expected) {
		} finally {
			incomplete.recycle();
		}
	}

	public void testUnprivilegedUsageQueriesWithoutHistoryService() throws Exception {
		Context context = ActivityThread.currentApplication();
		UsageStatsManager usage = new UsageStatsManager(context);
		assertTrue(usage.queryUsageStats(UsageStatsManager.INTERVAL_DAILY, 0, System.currentTimeMillis()).isEmpty());
		assertFalse(usage.isAppInactive(context.getPackageName()));
		assertEquals(UsageStatsManager.STANDBY_BUCKET_ACTIVE, usage.getAppStandbyBucket());
		NetworkStats stats = new NetworkStatsManager().querySummary(ConnectivityManager.TYPE_WIFI, null, 0, 1);
		assertFalse(stats.hasNextBucket());
		assertFalse(stats.getNextBucket(new NetworkStats.Bucket()));
		assertFalse(stats.getNextBucket(null));
		stats.close();
		stats.close();
		assertFalse(stats.hasNextBucket());
	}
}
