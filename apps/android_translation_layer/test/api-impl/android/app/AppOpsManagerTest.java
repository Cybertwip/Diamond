// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.os.Process;
import java.util.ArrayList;
import java.util.List;
import junit.framework.TestCase;
import static android.app.AppOpsManager.*;

public class AppOpsManagerTest extends TestCase {
	private int uid;
	private String pkg;
	private boolean allowed;
	private AppOpsManager manager;
	private AppOpsManager peer;

	@Override protected void setUp() {
		String lib = System.getProperty("atl.activity.native");
		if (lib != null) System.load(lib);
		uid = Process.myUid();
		pkg = "test.appops." + getName();
		allowed = true;
		ApplicationInfo info = new ApplicationInfo();
		info.uid = uid;
		ContextWrapper context = new ContextWrapper(null) {
			@Override public String getPackageName() { return pkg; }
			@Override public ApplicationInfo getApplicationInfo() { return info; }
			@Override public int checkSelfPermission(String name) {
				return allowed ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
			}
		};
		manager = new AppOpsManager(context);
		peer = new AppOpsManager(context);
	}

	private OpEntry snapshot() {
		for (PackageOps item : manager.getPackagesForOps(new String[] {OPSTR_CAMERA})) {
			if (item.getPackageName().equals(pkg)) {
				assertEquals(uid, item.getUid());
				assertEquals(1, item.getOps().size());
				return item.getOps().get(0);
			}
		}
		throw new AssertionError(pkg);
	}

	public void testIndexMatchesFirstMappedOperation() {
		for (int i = 0; i < _NUM_OP; i++) {
			String name = opToPublicName(i), permission = opToPermission(i);
			if (name != null) assertEquals(name, opToPublicName(strOpToOp(name)));
			if (permission != null) {
				assertTrue(permissionToOpCode(permission) <= i);
				assertEquals(permission, opToPermission(permissionToOpCode(permission)));
			}
		}
		assertEquals(OP_NONE, permissionToOpCode(null));
		assertNull(permissionToOp("test.missing"));
		try { manager.checkOpNoThrow("bad", uid, pkg); fail(); } catch (IllegalArgumentException expected) {}
	}

	public void testPackageChecksAndPermissionChanges() {
		manager.checkPackage(uid, pkg);
		try { manager.checkPackage(uid + 1, pkg); fail(); } catch (SecurityException expected) {}
		assertEquals(MODE_ERRORED, manager.startOpNoThrow(OPSTR_CAMERA, uid + 1, pkg));
		try { manager.noteOp(OPSTR_CAMERA, uid + 1, pkg); fail(); } catch (SecurityException expected) {}
		ArrayList<String> modes = new ArrayList<>();
		OnOpChangedListener watch = (op, name) -> modes.add(op + name);
		manager.startWatchingMode(OPSTR_CAMERA, pkg, watch);
		try {
			assertEquals(MODE_ALLOWED, peer.noteOp(OPSTR_CAMERA, uid, pkg));
			allowed = false;
			assertEquals(MODE_IGNORED, peer.startOpNoThrow(OPSTR_CAMERA, uid, pkg));
			assertEquals(MODE_IGNORED, peer.unsafeCheckOpRaw(OPSTR_CAMERA, uid, pkg));
			assertFalse(manager.isOpActive(OPSTR_CAMERA, uid, pkg));
			assertEquals(1, modes.size());
			assertEquals(OPSTR_CAMERA + pkg, modes.get(0));
			OpEntry info = snapshot();
			assertTrue(info.getLastAccessForegroundTime() > 0);
			assertTrue(info.getLastRejectTime() >= info.getTime());
			assertEquals(-1, info.getLastRejectBackgroundTime());
			assertEquals(-1, info.getLastAccessTime(OP_FLAG_TRUSTED_PROXIED));
		} finally {
			manager.stopWatchingMode(watch);
		}
		allowed = true;
		assertEquals(MODE_ALLOWED, peer.unsafeCheckOp(OPSTR_CAMERA, uid, pkg));
		assertEquals(1, modes.size());
	}

	public void testBackgroundRestrictionUsesCallingPackageAndCurrentMode() {
		int[] mode = { MODE_ALLOWED };
		AppOpsManager ops = new AppOpsManager() {
			@Override public int unsafeCheckOpNoThrow(String op, int who, String name) {
				assertEquals(OPSTR_RUN_ANY_IN_BACKGROUND, op);
				assertEquals(uid, who);
				assertEquals(pkg, name);
				return mode[0];
			}
		};
		ApplicationInfo info = new ApplicationInfo();
		info.uid = uid;
		info.packageName = pkg;
		ActivityManager activity = new ActivityManager(new ContextWrapper(null) {
			@Override public ApplicationInfo getApplicationInfo() { return info; }
			@Override public String getPackageName() { return pkg; }
			@Override public String getSystemServiceName(Class<?> type) {
				return type == AppOpsManager.class ? APP_OPS_SERVICE : null;
			}
			@Override public Object getSystemService(String name) {
				return APP_OPS_SERVICE.equals(name) ? ops : null;
			}
		});
		assertFalse(activity.isBackgroundRestricted());
		mode[0] = MODE_IGNORED;
		assertTrue(activity.isBackgroundRestricted());
		mode[0] = MODE_DEFAULT;
		assertFalse(activity.isBackgroundRestricted());
	}

	public void testNestedStartsAndIndependentTags() {
		ArrayList<Boolean> changes = new ArrayList<>();
		OnOpActiveChangedListener listener = (op, u, name, active) -> {
			assertEquals(active, manager.isOpActive(op, u, name));
			changes.add(active);
		};
		manager.startWatchingActive(new String[] {OPSTR_CAMERA}, Runnable::run, listener);
		try {
			manager.startOp(OPSTR_CAMERA, uid, pkg);
			manager.startOp(OPSTR_CAMERA, uid, pkg);
			peer.startOp(OPSTR_CAMERA, uid, pkg, "second", null);
			peer.finishOp(OPSTR_CAMERA, uid, pkg);
			peer.finishOp(OPSTR_CAMERA, uid, pkg, "wrong");
			assertTrue(peer.isOpActive(OPSTR_CAMERA, uid, pkg));
			OpEntry before = snapshot();
			peer.finishOp(OPSTR_CAMERA, uid, pkg);
			assertEquals(1, changes.size());
			peer.finishOp(OPSTR_CAMERA, uid, pkg, "second");
			assertEquals(java.util.Arrays.asList(true, false), changes);
			assertTrue(before.isRunning());
			assertFalse(snapshot().isRunning());
			assertTrue(snapshot().getLastForegroundDuration(OP_FLAGS_ALL) >= 0);
			assertEquals(-1, snapshot().getLastBackgroundDuration(OP_FLAGS_ALL));
		} finally {
			manager.stopWatchingActive(listener);
		}
	}

	public void testProxyAttributionAndUnregisterBeforeDelivery() {
		List<Runnable> queue = new ArrayList<>();
		OnOpActiveChangedListener watch = (op, u, name, active) -> fail();
		manager.startWatchingActive(new String[] {OPSTR_CAMERA}, queue::add, watch);
		try {
			manager.startOp(OPSTR_VIBRATE, uid, pkg);
			manager.finishOp(OPSTR_VIBRATE, uid, pkg);
			assertTrue(queue.isEmpty());
			assertEquals(MODE_ALLOWED, manager.startProxyOp(OPSTR_CAMERA, uid, pkg, "p", null));
			assertEquals(uid, snapshot().getProxyUid());
			manager.finishProxyOp(OPSTR_CAMERA, uid, pkg, "p");
			assertEquals(2, queue.size());
			assertEquals(pkg, snapshot().getProxyPackageName(UID_STATE_TOP, OP_FLAG_TRUSTED_PROXIED));
			assertEquals(-1, snapshot().getProxyUid(UID_STATE_TOP, OP_FLAG_SELF));
		} finally {
			manager.stopWatchingActive(watch);
		}
		for (Runnable r : queue) r.run();
	}

	public void testSynchronousNotingAndReentry() {
		ArrayList<String> tags = new ArrayList<>();
		manager.setOnOpNotedCallback(Runnable::run, new OnOpNotedCallback() {
			@Override public void onSelfNoted(SyncNotedAppOp op) {
				tags.add(op.getAttributionTag());
				peer.noteOp(OPSTR_VIBRATE, uid, pkg);
			}
			@Override public void onNoted(SyncNotedAppOp op) { tags.add(op.getAttributionTag()); }
			@Override public void onAsyncNoted(AsyncNotedAppOp op) { fail(); }
		});
		try {
			peer.noteOp(OPSTR_CAMERA, uid, pkg, "self", null);
			peer.noteProxyOp(OPSTR_CAMERA, pkg, uid, "proxy", null);
			assertEquals(java.util.Arrays.asList("self", "proxy"), tags);
		} finally {
			manager.setOnOpNotedCallback(null, null);
		}
	}
}
