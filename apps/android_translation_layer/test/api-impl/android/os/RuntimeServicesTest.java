// SPDX-License-Identifier: GPL-3.0-only
package android.os;

import android.app.ActivityThread;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.os.health.HealthStats;
import android.os.health.SystemHealthManager;
import android.system.ErrnoException;
import android.system.OsConstants;
import java.io.ByteArrayInputStream;
import java.io.FileDescriptor;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import junit.framework.TestCase;

public class RuntimeServicesTest extends TestCase {
	private Context app;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		app = ActivityThread.currentApplication();
	}

	public void testWriteSealsAndMappedAliases() throws Exception {
		try (SharedMemory memory = SharedMemory.create("seals", 4096);
		     SharedMemory other = SharedMemory.fromFileDescriptor(memory.getFdDup())) {
			ByteBuffer original = memory.mapReadWrite();
			try {
				original.putInt(0, 72);
				assertTrue(memory.setProtect(OsConstants.PROT_READ));
				assertTrue(other.setProtect(OsConstants.PROT_READ));
				assertFalse(other.setProtect(OsConstants.PROT_READ | OsConstants.PROT_WRITE));
				original.putInt(0, 91);
				ByteBuffer read = other.mapReadOnly();
				try {
					assertTrue(read.isReadOnly());
					assertEquals(91, read.getInt(0));
				} finally {
					SharedMemory.unmap(read);
				}
				try {
					other.mapReadWrite();
					fail("Write access after a seal");
				} catch (ErrnoException expected) {}
				try {
					memory.map(OsConstants.PROT_READ, Integer.MAX_VALUE, 2);
					fail();
				} catch (IllegalArgumentException expected) {}
			} finally {
				SharedMemory.unmap(original);
			}
		}
	}

	public void testDropBoxOrderingTagsAndReadPermission() throws Exception {
		DropBoxManager.Store isolated = new DropBoxManager.Store();
		byte[] first = "one".getBytes(StandardCharsets.UTF_8);
		isolated.add("x", first, DropBoxManager.IS_TEXT);
		first[0] = '!';
		isolated.add("y", "two".getBytes(StandardCharsets.UTF_8), DropBoxManager.IS_TEXT);
		isolated.add("x", null, 0);
		DropBoxManager.Entry entry = isolated.next(null, 0);
		assertEquals("one", entry.getText(3));
		assertEquals("y", isolated.next(null, entry.getTimeMillis()).getTag());
		DropBoxManager.Entry empty = isolated.next("x", entry.getTimeMillis());
		assertEquals(DropBoxManager.IS_EMPTY, empty.getFlags());
		assertNull(isolated.next(null, empty.getTimeMillis()));
		assertFalse(DropBoxManager.tagEnabled("data_app_wtf", null));
		assertTrue(DropBoxManager.tagEnabled("data_app_wtf", "enabled"));
		assertFalse(DropBoxManager.tagEnabled("x", "disabled"));
		assertTrue(DropBoxManager.tagEnabled("x", null));

		DropBoxManager box = app.getSystemService(DropBoxManager.class);
		assertTrue(box.isTagEnabled("org.example.test"));
		assertFalse(box.isTagEnabled("system_server_wtf"));
		try {
			box.addData("x", new byte[]{1}, DropBoxManager.IS_EMPTY);
			fail();
		} catch (IllegalArgumentException expected) {}
		ContextWrapper caller = new ContextWrapper(app) {
			@Override public int checkSelfPermission(String name) { return PackageManager.PERMISSION_DENIED; }
			@Override public ApplicationInfo getApplicationInfo() {
				ApplicationInfo info = new ApplicationInfo();
				info.targetSdkVersion = 36;
				return info;
			}
		};
		try {
			DropBoxManager.canRead(caller);
			fail("Missing read permission");
		} catch (SecurityException expected) {
			assertTrue(expected.getMessage().contains("READ_DROPBOX_DATA"));
		}
		assertTrue(DropBoxManager.canRead(new ContextWrapper(caller) {
			@Override public int checkSelfPermission(String name) {
				return name.equals("android.permission.PEEK_DROPBOX_DATA") ? 0 : -1;
			}
		}));
		try {
			assertNull(box.getNextEntry("org.example.test", Long.MAX_VALUE));
			assertTrue(app.getApplicationInfo().targetSdkVersion < 28 || DropBoxManager.canRead(app));
		} catch (SecurityException expected) {
			assertTrue(app.getApplicationInfo().targetSdkVersion >= 28);
		}
	}

	public void testPowerAllowListAndHealthSnapshot() throws Exception {
		PowerWhitelistManager.AllowList rules = new PowerWhitelistManager.AllowList();
		String src = "<config><allow-in-power-save package='app.full'/>"
		    + "<allow-in-power-save-except-idle package='app.partial'/></config>";
		rules.read(new ByteArrayInputStream(src.getBytes(StandardCharsets.UTF_8)));
		assertTrue(rules.contains("app.full", true));
		assertTrue(rules.contains("app.full", false));
		assertFalse(rules.contains("app.partial", true));
		assertTrue(rules.contains("app.partial", false));
		PowerWhitelistManager list = app.getSystemService(PowerWhitelistManager.class);
		assertFalse(list.isWhitelisted("org.example.missing", false));
		assertFalse(app.getSystemService(PowerManager.class).isIgnoringBatteryOptimizations("org.example.missing"));
		SystemHealthManager manager = app.getSystemService(SystemHealthManager.class);
		HealthStats stats = manager.takeMyUidSnapshot();
		assertNotNull(stats);
		assertEquals("UidHealthStats", stats.getDataType());
		assertTrue(stats.getMeasurement(10062) >= 0);
		assertTrue(stats.getMeasurement(10063) >= 0);
		assertFalse(stats.hasMeasurement(10064));
	}

	public void testStorageAndRuntimeDefaults() {
		assertEquals(SystemProperties.getBoolean("persist.security.efs.enabled", false),
		    Environment.isEncryptedFilesystemEnabled());
		assertEquals(Environment.isExternalStorageLegacy(), Environment.isExternalStorageLegacy(app.getFilesDir()));
		ContextWrapper sandbox = new ContextWrapper(app) {
			@Override public ApplicationInfo getApplicationInfo() {
				ApplicationInfo info = new ApplicationInfo();
				info.uid = 20001;
				return info;
			}
		};
		assertFalse(Environment.isLegacyStorageAllowed(sandbox));
		assertNull(FileUtils.convertToModernFd(new FileDescriptor()));
		Debug.enableEmulatorTraceOutput();
		Debug.startNativeTracing();
		Debug.stopNativeTracing();
		int pid = Binder.getCallingPid();
		Binder.flushPendingCommands();
		assertEquals(pid, Binder.getCallingPid());
	}
}
