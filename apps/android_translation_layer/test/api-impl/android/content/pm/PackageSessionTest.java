// SPDX-License-Identifier: GPL-3.0-only
package android.content.pm;

import android.app.AppOpsManager;
import android.content.ContextWrapper;
import android.content.pm.PackageInstaller.SessionCallback;
import android.content.pm.PackageInstaller.SessionInfo;
import android.content.pm.PackageInstaller.SessionParams;
import android.os.Looper;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import junit.framework.TestCase;

public class PackageSessionTest extends TestCase {
	private static final String CALL = "android.permission.CALL_PHONE";
	private static final String SMS = "android.permission.READ_SMS";
	private final PackageInstaller installer = new PackageInstaller("org.example.installer");

	private LauncherApps launcher() {
		return new LauncherApps(new ContextWrapper(null) {
			@Override public PackageManager getPackageManager() {
				return new PackageManager() {
					@Override public PackageInstaller getPackageInstaller() { return installer; }
				};
			}
		});
	}

	public void testParamsCopyAndPermissionRequests() {
		SessionParams params = new SessionParams(SessionParams.MODE_FULL_INSTALL);
		params.setInstallScenario(PackageManager.INSTALL_SCENARIO_BULK);
		params.setDontKillApp(true);
		params.setGrantedRuntimePermissions(new String[]{CALL, SMS, CALL});
		params.setPermissionState(SMS, SessionParams.PERMISSION_STATE_DENIED);
		Set<String> restricted = new HashSet<>(Collections.singleton(SMS));
		params.setWhitelistedRestrictedPermissions(restricted);
		restricted.clear();
		params.setAutoRevokePermissionsMode(false);
		SessionParams copy = params.copy();
		params.setDontKillApp(false);
		params.setGrantedRuntimePermissions(null);
		params.whitelistedRestrictedPermissions.clear();
		params.setAutoRevokePermissionsMode(true);
		assertNull(params.getLegacyGrantedRuntimePermissions());
		assertTrue(params.getPermissionStates().isEmpty());
		assertEquals(0, params.installFlags & PackageManager.INSTALL_DONT_KILL_APP);
		assertEquals(PackageManager.INSTALL_SCENARIO_BULK, copy.installScenario);
		assertTrue((copy.installFlags & PackageManager.INSTALL_DONT_KILL_APP) != 0);
		assertEquals(Collections.singletonList(CALL), Arrays.asList(copy.getLegacyGrantedRuntimePermissions()));
		assertEquals(Collections.singletonList(SMS), copy.whitelistedRestrictedPermissions);
		assertEquals(AppOpsManager.MODE_IGNORED, copy.autoRevokePermissionsMode);
		assertEquals(AppOpsManager.MODE_ALLOWED, params.autoRevokePermissionsMode);
		copy.setPermissionState(CALL, SessionParams.PERMISSION_STATE_DEFAULT);
		assertEquals(0, copy.getLegacyGrantedRuntimePermissions().length);
		try {
			copy.setPermissionState(CALL, 77);
			fail();
		} catch (IllegalArgumentException expected) {}
	}

	public void testUnsupportedParentNeverCreatesASession() throws Exception {
		SessionParams params = new SessionParams(SessionParams.MODE_FULL_INSTALL);
		params.setMultiPackage();
		assertTrue(params.copy().isMultiPackage);
		int count = installer.getAllSessions().size();
		try {
			installer.createSession(params);
			fail();
		} catch (UnsupportedOperationException expected) {}
		assertEquals(count, installer.getAllSessions().size());
	}

	public void testLauncherTracksSessionsOnSuppliedExecutor() throws Exception {
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		LauncherApps launcher = launcher();
		List<String> events = new ArrayList<>();
		List<Runnable> queued = new ArrayList<>();
		SessionCallback callback = new SessionCallback() {
			@Override public void onCreated(int id) { events.add("created " + id); }
			@Override public void onBadgingChanged(int id) { events.add("badge"); }
			@Override public void onActiveChanged(int id, boolean active) { events.add("active " + active); }
			@Override public void onProgressChanged(int id, float p) { events.add("progress " + p); }
			@Override public void onFinished(int id, boolean success) { events.add("finished " + success); }
		};
		SessionParams params = new SessionParams(SessionParams.MODE_FULL_INSTALL);
		params.setDontKillApp(true);
		params.setInstallScenario(PackageManager.INSTALL_SCENARIO_FAST);
		params.setPackageSource(PackageInstaller.PACKAGE_SOURCE_STORE);
		params.setAutoRevokePermissionsMode(true);
		params.setWhitelistedRestrictedPermissions(Collections.singleton(SMS));
		params.setGrantedRuntimePermissions(new String[]{CALL});
		launcher.registerPackageInstallerSessionCallback(queued::add, callback);
		int id = SessionInfo.INVALID_ID;
		try {
			id = installer.createSession(params);
			params.setDontKillApp(false);
			params.setGrantedRuntimePermissions(null);
			installer.updateSessionAppLabel(id, "example");
			try (PackageInstaller.Session session = installer.openSession(id)) {
				session.setStagingProgress(0.5f);
				SessionInfo snapshot = null;
				for (SessionInfo info : launcher.getAllPackageInstallerSessions())
					if (info.getSessionId() == id) snapshot = info;
				assertNotNull(snapshot);
				assertTrue(snapshot.isActive());
				assertFalse(snapshot.isMultiPackage());
				assertEquals("example", snapshot.getAppLabel());
				assertTrue(snapshot.getDontKillApp());
				assertEquals(PackageManager.INSTALL_SCENARIO_FAST, snapshot.installScenario);
				assertEquals(PackageInstaller.PACKAGE_SOURCE_STORE, snapshot.getPackageSource());
				assertEquals(AppOpsManager.MODE_ALLOWED, snapshot.getAutoRevokePermissionsMode());
				assertEquals(Collections.singleton(SMS), snapshot.getWhitelistedRestrictedPermissions());
				assertEquals(CALL, snapshot.getGrantedRuntimePermissions()[0]);
				snapshot.getGrantedRuntimePermissions()[0] = SMS;
				snapshot.whitelistedRestrictedPermissions.clear();
				assertEquals(CALL, installer.getSessionInfo(id).getGrantedRuntimePermissions()[0]);
				assertEquals(Collections.singleton(SMS), installer.getSessionInfo(id).getWhitelistedRestrictedPermissions());
			}
			installer.abandonSession(id);
			assertTrue(events.isEmpty());
			for (Runnable event : queued) event.run();
			assertEquals(Arrays.asList("created " + id, "badge", "active true", "progress 0.5", "active false", "finished false"), events);
			for (SessionInfo info : launcher.getAllPackageInstallerSessions())
				assertTrue(id != info.getSessionId());
			launcher.unregisterPackageInstallerSessionCallback(callback);
			queued.clear();
			id = installer.createSession(params);
			assertTrue(queued.isEmpty());
		} finally {
			launcher.unregisterPackageInstallerSessionCallback(callback);
			if (installer.getSessionInfo(id) != null) installer.abandonSession(id);
		}
	}
}
