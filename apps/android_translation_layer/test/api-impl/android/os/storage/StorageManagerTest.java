// SPDX-License-Identifier: GPL-3.0-only
package android.os.storage;

import android.app.usage.StorageStats;
import android.app.usage.StorageStatsManager;
import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Environment;
import android.os.Parcel;
import android.os.StatFs;
import android.os.UserHandle;
import android.provider.MediaStore;
import android.system.Os;
import java.io.File;
import java.io.FileDescriptor;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.file.Files;
import java.util.UUID;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

public class StorageManagerTest extends TestCase {
	private File directory;
	private StorageManager manager;

	@Override protected void setUp() throws Exception {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		directory = File.createTempFile("atl-volume", ".test");
		assertTrue(directory.delete());
		assertTrue(directory.mkdir());
		manager = new StorageManager(directory);
	}

	private static void delete(File target) {
		File[] files = Files.isSymbolicLink(target.toPath()) ? null : target.listFiles();
		if (files != null)
			for (File file : files)
				delete(file);
		target.delete();
	}

	@Override protected void tearDown() {
		delete(directory);
	}

	public void testProfileAndLegacyQueriesAgree() throws Exception {
		StorageManager storage = new StorageManager();
		File profile = Environment.getDataDirectory();
		File download = new File(profile, "Download/future.apk");
		StorageVolume volume = storage.getPrimaryStorageVolume();
		assertEquals(Environment.MEDIA_MOUNTED, Environment.getExternalStorageState());
		assertEquals(volume.getState(), Environment.getStorageState(download));
		assertEquals(volume.getState(), Environment.getExternalStorageState(download));
		assertEquals(profile, volume.getDirectory());
		assertTrue(Environment.isExternalStorageEmulated());
		assertTrue(Environment.isExternalStorageEmulated(download));
		assertEquals(volume.isRemovable(), Environment.isExternalStorageRemovable());
		assertEquals(android.os.Process.myUserHandle(), volume.getOwner());
		assertEquals(volume, storage.getStorageVolume(Uri.parse("content://media/external/file/1")));
		assertEquals(MediaStore.VOLUME_EXTERNAL_PRIMARY, MediaStore.getVolumeName(download));
		assertTrue(MediaStore.getExternalVolumeNames(null).contains(volume.getMediaStoreVolumeName()));
		assertNull(StorageManager.getStorageVolume(download, UserHandle.myUserId() + 1));
		assertEquals(volume, storage.getStorageVolumesIncludingSharedProfiles().get(0));
		assertEquals(volume, storage.getRecentStorageVolumes().get(0));
		assertEquals(StorageManager.UUID_DEFAULT, storage.getUuidForPath(download));
		assertEquals(storage.getUuidForPath(profile), storage.getUuidForPath(new File("/data")));
		StatFs mapped = new StatFs("/data");
		assertEquals(new StatFs(profile.getPath()).getTotalBytes(), mapped.getTotalBytes());
		mapped.restat("/data/");
		assertEquals(profile.getTotalSpace(), mapped.getTotalBytes());
		if ("1".equals(System.getenv("DIAMOND_APK_ENVIRONMENT"))) {
			assertTrue(volume.isRemovable());
			assertEquals(new File(profile, "cache"), Environment.getDownloadCacheDirectory());
		}
	}

	public void testFilesAccessFollowsProfile() {
		String denied = System.getenv("ATL_DENIED_PERMISSIONS");
		boolean allowed = denied == null || !denied.contains("_EXTERNAL_STORAGE");
		assertEquals(allowed, Environment.isExternalStorageManager());
		assertEquals(allowed, Environment.isExternalStorageManager(Environment.getDataDirectory()));
	}

	public void testCanonicalPathsAndUnknownVolumes() throws Exception {
		File sibling = new File(directory.getPath() + "-other");
		assertNull(manager.getStorageVolume(sibling));
		assertNull(manager.getStorageVolume(new File(directory, "../other")));
		File link = new File(directory, "outside");
		Os.symlink(directory.getParent(), link.getPath());
		assertNull(manager.getStorageVolume(link));
		try {
			manager.getUuidForPath(link);
			fail();
		} catch (IOException expected) {}
		assertEquals(Environment.MEDIA_UNKNOWN, Environment.getStorageState(directory));
		try {
			Environment.isExternalStorageEmulated(directory);
			fail();
		} catch (IllegalArgumentException expected) {}
		try {
			manager.getAllocatableBytes(new UUID(1, 2));
			fail();
		} catch (IOException expected) {}
	}

	public void testUnavailableVolumeAndOldSnapshots() throws Exception {
		StorageVolume old = manager.getPrimaryStorageVolume();
		assertTrue(directory.delete());
		StorageVolume absent = manager.getPrimaryStorageVolume();
		assertEquals(Environment.MEDIA_UNMOUNTED, absent.getState());
		assertNull(absent.getDirectory());
		assertEquals(directory, old.getDirectory());
		assertEquals(old, absent);
		assertEquals(old.hashCode(), absent.hashCode());
		try {
			manager.getAllocatableBytes(StorageManager.UUID_DEFAULT);
			fail();
		} catch (IOException expected) {}
		assertTrue(directory.createNewFile());
		assertEquals(Environment.MEDIA_UNMOUNTABLE, manager.getPrimaryStorageVolume().getState());
	}

	public void testReadOnlyVolume() throws Exception {
		String path = System.getProperty("atl.test.readonly");
		if (path == null)
			return;
		StorageManager readOnly = new StorageManager(new File(path));
		StorageVolume volume = readOnly.getPrimaryStorageVolume();
		assertEquals(Environment.MEDIA_MOUNTED_READ_ONLY, volume.getState());
		assertEquals(new File(path), volume.getDirectory());
		assertEquals(0L, readOnly.getAllocatableBytes(volume.getStorageUuid()));
		try {
			readOnly.allocateBytes(volume.getStorageUuid(), 1);
			fail();
		} catch (IOException expected) {}
	}

	public void testAllocationChecksOnlyDedicatedSmallVolume() throws Exception {
		String path = System.getProperty("atl.test.limited");
		if (path == null)
			return;
		File root = new File(path);
		assertEquals(1048576L, root.getTotalSpace());
		StorageManager storage = new StorageManager(root);
		File target = File.createTempFile("atl", ".apk", root);
		try (RandomAccessFile file = new RandomAccessFile(target, "rw")) {
			storage.allocateBytes(file.getFD(), 786432L);
			assertEquals(262144L, storage.getAllocatableBytes(StorageManager.UUID_DEFAULT));
			assertFalse(manager.isAllocationSupported(file.getFD()));
			try {
				storage.allocateBytes(file.getFD(), 1048577L);
				fail();
			} catch (IOException expected) {}
			assertEquals(786432L, file.length());
			storage.allocateBytes(file.getFD(), 0);
			assertEquals(1048576L, storage.getAllocatableBytes(StorageManager.UUID_DEFAULT));
		} finally {
			target.delete();
		}
	}

	private File write(String name, int bytes) throws IOException {
		File target = new File(directory, name);
		target.getParentFile().mkdirs();
		Files.write(target.toPath(), new byte[bytes]);
		return target;
	}

	public void testPackageStatsSeparateCacheBucketsAndIgnoreLinks() throws Exception {
		ApplicationInfo info = new ApplicationInfo();
		info.packageName = "com.example.store";
		info.sourceDir = write("base.apk", 300).getPath();
		info.splitSourceDirs = new String[]{write("split.apk", 100).getPath()};
		info.dataDir = new File(directory, "data").getPath();
		write("data/cache/art/one", 10);
		write("data/code_cache/two", 20);
		write("data/Android/data/com.example.store/cache/three", 30);
		write("data/cache-other/file", 40);
		write("data/files/file", 50);
		Os.symlink(info.sourceDir, new File(info.dataDir, "cache/link").getPath());
		Os.symlink(info.dataDir, new File(info.dataDir, "loop").getPath());
		PackageManager packages = new PackageManager() {
			@Override public ApplicationInfo getApplicationInfo(String name, int flags) {
				assertEquals(info.packageName, name);
				return info;
			}
		};
		StorageStatsManager service = new StorageStatsManager(new ContextWrapper(null) {
			@Override public PackageManager getPackageManager() { return packages; }
			@Override public String getPackageName() { return info.packageName; }
		});
		assertEquals(StorageManager.UUID_DEFAULT, info.storageUuid);
		StorageStats stats = service.queryStatsForUid(info.storageUuid, android.os.Process.myUid());
		assertEquals(400L, stats.getAppBytes());
		assertEquals(150L, stats.getDataBytes());
		assertEquals(60L, stats.getCacheBytes());
		assertEquals(30L, stats.getExternalCacheBytes());
		assertEquals(0L, service.queryStatsForUser(info.storageUuid, new UserHandle(UserHandle.myUserId() + 1)).getDataBytes());
		assertEquals(Environment.getDataDirectory().getTotalSpace(), service.getTotalBytes(info.storageUuid));
		assertTrue(service.getFreeBytes(info.storageUuid) > 0);
		try {
			service.getTotalBytes(new UUID(1, 2));
			fail();
		} catch (IOException expected) {}
	}

	public void testCacheSizeForRunningProfile() throws Exception {
		StorageManager storage = new StorageManager();
		File cache = android.app.ActivityThread.currentApplication().getCacheDir();
		long before = storage.getCacheSizeBytes(StorageManager.UUID_DEFAULT);
		File file = File.createTempFile("atl", ".tmp", cache);
		try {
			Files.write(file.toPath(), new byte[127]);
			assertEquals(before + 127, storage.getCacheSizeBytes(StorageManager.UUID_DEFAULT));
		} finally {
			file.delete();
		}
	}

	public void testVolumeParcelRetainsSnapshotAndOwner() {
		StorageVolume before = manager.getPrimaryStorageVolume();
		Parcel parcel = Parcel.obtain();
		try {
			before.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			StorageVolume copy = StorageVolume.CREATOR.createFromParcel(parcel);
			assertEquals(before, copy);
			assertEquals(before.getOwner(), copy.getOwner());
			assertEquals(before.getStorageUuid(), copy.getStorageUuid());
			assertEquals(before.getState(), copy.getState());
			assertEquals(before.isRemovable(), copy.isRemovable());
		} finally {
			parcel.recycle();
		}
	}

	public void testAllocationReservesBlocksAndPreservesOffset() throws Exception {
		File target = new File(directory, "data");
		try (RandomAccessFile file = new RandomAccessFile(target, "rw")) {
			file.writeInt(0x12345678);
			FileDescriptor fd = file.getFD();
			assertTrue(manager.isAllocationSupported(fd));
			file.setLength(65536);
			manager.allocateBytes(fd, 65536);
			assertTrue(Os.fstat(fd).st_blocks * 512L >= 65536);
			manager.allocateBytes(fd, 131072);
			assertEquals(131072L, file.length());
			assertEquals(4L, file.getFilePointer());
			manager.allocateBytes(fd, 4);
			assertEquals(4L, file.length());
			file.seek(0);
			assertEquals(0x12345678, file.readInt());
			manager.allocateBytes(fd, 0);
			assertEquals(0L, file.length());
			assertEquals(4L, file.getFilePointer());
			file.write(1);
		}
	}

	public void testFailedAllocationsKeepFileAndOwnership() throws Exception {
		File target = new File(directory, "data");
		try (RandomAccessFile file = new RandomAccessFile(target, "rw")) {
			file.write(42);
			try {
				manager.allocateBytes(file.getFD(), Long.MAX_VALUE);
				fail();
			} catch (IOException expected) {}
			assertEquals(1L, file.length());
			file.seek(0);
			assertEquals(42, file.read());
		}
		try (FileInputStream stream = new FileInputStream(target)) {
			assertFalse(manager.isAllocationSupported(stream.getFD()));
			try {
				manager.allocateBytes(stream.getFD(), 0);
				fail();
			} catch (IOException expected) {}
			assertEquals(42, stream.read());
		}
		assertFalse(manager.isAllocationSupported(new FileDescriptor()));
	}

	public void testCallbacksTrackTransitionsAndCancelQueuedDelivery() throws Exception {
		LinkedBlockingQueue<Runnable> queue = new LinkedBlockingQueue<>();
		LinkedBlockingQueue<String> events = new LinkedBlockingQueue<>();
		StorageManager.StorageVolumeCallback callback = new StorageManager.StorageVolumeCallback() {
			@Override public void onStateChanged(StorageVolume volume) {
				events.add(volume.getState());
			}
		};
		manager.registerStorageVolumeCallback(queue::add, callback);
		try {
			assertTrue(directory.delete());
			Runnable change = queue.poll(8, TimeUnit.SECONDS);
			assertNotNull(change);
			assertTrue(events.isEmpty());
			change.run();
			assertEquals(Environment.MEDIA_UNMOUNTED, events.poll());
			assertNull(queue.poll(1300, TimeUnit.MILLISECONDS));
			assertTrue(directory.mkdir());
			Runnable mounted = queue.poll(8, TimeUnit.SECONDS);
			assertNotNull(mounted);
			manager.unregisterStorageVolumeCallback(callback);
			mounted.run();
			assertTrue(events.isEmpty());
			manager.registerStorageVolumeCallback(Runnable::run, callback);
			assertTrue(directory.delete());
			assertEquals(Environment.MEDIA_UNMOUNTED, events.poll(8, TimeUnit.SECONDS));
			assertTrue(directory.mkdir());
			assertEquals(Environment.MEDIA_MOUNTED, events.poll(8, TimeUnit.SECONDS));
		} finally {
			manager.unregisterStorageVolumeCallback(callback);
		}
	}
}
