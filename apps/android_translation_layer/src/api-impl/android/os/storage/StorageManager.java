package android.os.storage;

import android.os.Environment;
import android.os.UserHandle;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;
import android.system.StructStatVfs;
import java.io.File;
import java.io.FileDescriptor;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public class StorageManager {
	private final File root;

	public StorageManager() {
		this(Environment.getExternalStorageDirectory());
	}

	StorageManager(File root) {
		this.root = root;
	}

	/* AOSP checks the encryption state before consulting the encryption type. */
	public static boolean isFileEncrypted() {
		return "encrypted".equals(android.os.SystemProperties.get("ro.crypto.state"))
		    && "file".equals(android.os.SystemProperties.get("ro.crypto.type"));
	}


	/* AOSP StorageManager.openProxyFileDescriptor(int, ProxyFileDescriptorCallback, Handler): checkNotNull(handler)
	 * and the callback, then the AppFuse bridge of the StorageManagerService (mountProxyFileDescriptorBridge()).
	 * ATL has no such service, so the bridge cannot be mounted: IOException("Failed to mount proxy bridge"). */
	public android.os.ParcelFileDescriptor openProxyFileDescriptor(int mode, android.os.ProxyFileDescriptorCallback callback, android.os.Handler handler) throws IOException {
		java.util.Objects.requireNonNull(handler);
		java.util.Objects.requireNonNull(callback);
		throw new IOException("Failed to mount proxy bridge");
	}

	// AOSP: uuid -v5 ad99aa3d-308e-4191-a200-ebcab371c0ad default
	public static final UUID UUID_DEFAULT = UUID.fromString("41217664-9172-527a-b3d5-edabb50a7d69");
	public static final String UUID_PRIVATE_INTERNAL = null;
	public static final String UUID_PRIMARY_PHYSICAL = "primary_physical";
	public static final String UUID_SYSTEM = "system";
	private static final String FAT_UUID_PREFIX = "fafafafa-fafa-5afa-8afa-fafa";
	public static final UUID UUID_PRIMARY_PHYSICAL_ = UUID.fromString("0f95a519-dae7-5abf-9519-fbd6209e05fd");
	public static final UUID UUID_SYSTEM_ = UUID.fromString("5d258386-e60d-59e3-826d-0089cdd42cc0");
	public static final int FLAG_FOR_WRITE = 1 << 8;
	public static final int FLAG_REAL_STATE = 1 << 9;
	public static final int FLAG_INCLUDE_INVISIBLE = 1 << 10;

	/* AOSP StorageManager.convert(String): the UUID for a volume's fsUuid; FAT identifiers XXXX-YYYY become
	 * fafafafa-fafa-5afa-8afa-fafaXXXXYYYY */
	public static UUID convert(String uuid) {
		if (java.util.Objects.equals(uuid, UUID_PRIVATE_INTERNAL)) {
			return UUID_DEFAULT;
		} else if (java.util.Objects.equals(uuid, UUID_PRIMARY_PHYSICAL)) {
			return UUID_PRIMARY_PHYSICAL_;
		} else if (java.util.Objects.equals(uuid, UUID_SYSTEM)) {
			return UUID_SYSTEM_;
		} else if (uuid.length() == 9 && uuid.charAt(4) == '-') {
			return UUID.fromString(FAT_UUID_PREFIX + uuid.replace("-", ""));
		} else {
			return UUID.fromString(uuid);
		}
	}

	/* AOSP StorageManager.convert(UUID) */
	public static String convert(UUID storageUuid) {
		if (UUID_DEFAULT.equals(storageUuid)) {
			return UUID_PRIVATE_INTERNAL;
		} else if (UUID_PRIMARY_PHYSICAL_.equals(storageUuid)) {
			return UUID_PRIMARY_PHYSICAL;
		} else if (UUID_SYSTEM_.equals(storageUuid)) {
			return UUID_SYSTEM;
		}
		String uuidString = storageUuid.toString();
		if (uuidString.startsWith(FAT_UUID_PREFIX)) {
			String fatStr = uuidString.substring(FAT_UUID_PREFIX.length()).toUpperCase(java.util.Locale.US);
			return fatStr.substring(0, 4) + "-" + fatStr.substring(4);
		}
		return uuidString;
	}

	public StorageVolume getPrimaryStorageVolume() {
		return StorageVolume.primary(root);
	}

	/* AOSP static getVolumeList(int, int): the volumes StorageManagerService reports to the app; ATL has one */
	public static StorageVolume[] getVolumeList(int userId, int flags) {
		return new StorageVolume[] {StorageVolume.primary(Environment.getExternalStorageDirectory())};
	}

	/* AOSP isObbMounted(): ATL never mounts an OBB image, so none is mounted */
	public boolean isObbMounted(String rawPath) {
		if (rawPath == null)
			throw new NullPointerException("rawPath cannot be null");
		return false;
	}

	public StorageVolume[] getVolumeList() {
		return new StorageVolume[] {getPrimaryStorageVolume()};
	}

	/** @hide */
	public static StorageVolume getStorageVolume(File path, int userId) {
		if (userId != UserHandle.myUserId())
			return null;
		return getStorageVolume(getVolumeList(userId, 0), path);
	}

	/* AOSP StorageManager.getStorageVolume(File) -> getStorageVolume(StorageVolume[], File): the volume whose
	 * directory holds the file (canonical paths); the deprecated /data path branch is left out */
	public StorageVolume getStorageVolume(File file) {
		return getStorageVolume(getVolumeList(), file);
	}

	private static StorageVolume getStorageVolume(StorageVolume[] volumes, File file) {
		if (file == null) {
			return null;
		}
		try {
			file = file.getCanonicalFile();
		} catch (IOException ignored) {
			return null;
		}
		for (StorageVolume volume : volumes) {
			File volumeFile = volume.getPathFile();
			try {
				volumeFile = volumeFile.getCanonicalFile();
			} catch (IOException ignored) {
				continue;
			}
			if (android.os.FileUtils.contains(volumeFile, file)) {
				return volume;
			}
		}
		return null;
	}

	/* AOSP getStorageVolume(Uri): the volume of a MediaStore item; ATL has one volume, MediaStore's external_primary
	 * (a synthetic "external" name resolves to it), any other name finds no volume as in AOSP's loop */
	public StorageVolume getStorageVolume(android.net.Uri uri) {
		String volumeName = android.provider.MediaStore.getVolumeName(uri);
		if (android.provider.MediaStore.VOLUME_EXTERNAL.equals(volumeName)) {
			volumeName = android.provider.MediaStore.VOLUME_EXTERNAL_PRIMARY;
		}
		if (android.provider.MediaStore.VOLUME_EXTERNAL_PRIMARY.equals(volumeName)) {
			return getPrimaryStorageVolume();
		}
		for (StorageVolume vol : getStorageVolumes()) {
			if (java.util.Objects.equals(vol.getMediaStoreVolumeName(), volumeName)) {
				return vol;
			}
		}
		throw new IllegalStateException("Unknown volume for " + uri);
	}

	/* AOSP StorageManager.getStorageVolumes() */
	public List<StorageVolume> getStorageVolumes() {
		final ArrayList<StorageVolume> res = new ArrayList<>();
		Collections.addAll(res, getVolumeList());
		return res;
	}

	// ATL has one profile and keeps the primary volume in the list even while unmounted.
	public List<StorageVolume> getRecentStorageVolumes() {
		return getStorageVolumes();
	}

	public List<StorageVolume> getStorageVolumesIncludingSharedProfiles() {
		return getStorageVolumes();
	}

	public UUID getUuidForPath(File path) throws IOException {
		Objects.requireNonNull(path);
		StorageVolume volume = getStorageVolume("/data".equals(path.getPath()) ? root : path);
		if (volume == null || volume.getDirectory() == null)
			throw new FileNotFoundException(path.toString());
		return volume.getStorageUuid();
	}

	private static long available(StructStatVfs fs) {
		if ((fs.f_flag & OsConstants.ST_RDONLY) != 0)
			return 0;
		return fs.f_bavail * fs.f_frsize;
	}

	// ATL does not evict another app's cache. Only count blocks available to this UID.
	public long getCacheQuotaBytes(UUID storageUuid) throws IOException {
		return getAllocatableBytes(storageUuid);
	}

	public long getCacheSizeBytes(UUID storageUuid) throws IOException {
		android.app.usage.StorageStatsManager stats =
		    new android.app.usage.StorageStatsManager(android.app.ActivityThread.currentApplication());
		return stats.getCacheSizeBytes(storageUuid);
	}

	public long getAllocatableBytes(UUID storageUuid) throws IOException {
		if (!UUID_DEFAULT.equals(Objects.requireNonNull(storageUuid)) || !root.isDirectory())
			throw new FileNotFoundException(storageUuid.toString());
		try {
			return available(Os.statvfs(root.getPath()));
		} catch (ErrnoException e) {
			throw e.rethrowAsIOException();
		}
	}

	private StructStat allocationTarget(FileDescriptor fd) throws ErrnoException {
		StructStat file = Os.fstat(Objects.requireNonNull(fd));
		if (!OsConstants.S_ISREG(file.st_mode) || file.st_dev != Os.stat(root.getPath()).st_dev
		    || (Os.fcntlInt(fd, OsConstants.F_GETFL, 0) & OsConstants.O_ACCMODE) == OsConstants.O_RDONLY)
			throw new ErrnoException("posix_fallocate", OsConstants.EBADF);
		return file;
	}

	public boolean isAllocationSupported(FileDescriptor fd) {
		try {
			allocationTarget(fd);
			return (Os.fstatvfs(fd).f_flag & OsConstants.ST_RDONLY) == 0;
		} catch (ErrnoException e) {
			return false;
		}
	}

	// The requested size is absolute. Reserve holes as well as any extension.
	// Both syscalls leave ownership and the caller's file offset unchanged.
	public void allocateBytes(FileDescriptor fd, long bytes) throws IOException {
		if (bytes < 0)
			throw new IllegalArgumentException(Long.toString(bytes));
		try {
			StructStat file = allocationTarget(fd);
			if (bytes > 0) {
				if (bytes - file.st_blocks * 512L > available(Os.fstatvfs(fd)))
					throw new ErrnoException("posix_fallocate", OsConstants.ENOSPC);
				Os.posix_fallocate(fd, 0, bytes);
			}
			if (bytes < file.st_size)
				Os.ftruncate(fd, bytes);
		} catch (ErrnoException e) {
			throw e.rethrowAsIOException();
		}
	}

	/* AOSP StorageManager.allocateBytes(UUID, long): makes room by clearing caches, or throws IOException */
	public void allocateBytes(UUID storageUuid, long bytes) throws IOException {
		if (bytes < 0)
			throw new IllegalArgumentException(Long.toString(bytes));
		long allocatable = getAllocatableBytes(storageUuid);
		if (bytes > allocatable)
			throw new IOException("Failed to allocate " + bytes + " because only " + allocatable + " allocatable");
	}

	/* AOSP StorageManager.StorageVolumeCallback */
	public static class StorageVolumeCallback {
		public void onStateChanged(StorageVolume volume) {}
	}

	private static final class Listener {
		final Executor executor;
		final StorageVolumeCallback callback;
		volatile boolean active = true;

		Listener(Executor executor, StorageVolumeCallback callback) {
			this.executor = Objects.requireNonNull(executor);
			this.callback = Objects.requireNonNull(callback);
		}
	}

	private final ArrayList<Listener> listeners = new ArrayList<>();
	private ScheduledExecutorService monitor;
	private String lastState;

	// The profile is mounted in a private namespace. Sample it once for all
	// listeners and only while subscribed. No callbacks run under the lock.
	public synchronized void registerStorageVolumeCallback(Executor executor, StorageVolumeCallback callback) {
		Listener listener = new Listener(executor, callback);
		if (monitor == null) {
			lastState = getPrimaryStorageVolume().getState();
			ScheduledExecutorService worker = Executors.newSingleThreadScheduledExecutor(task -> {
				Thread thread = new Thread(task, "StorageVolume");
				thread.setDaemon(true);
				return thread;
			});
			monitor = worker;
			worker.scheduleWithFixedDelay(() -> pollVolume(worker), 1, 1, TimeUnit.SECONDS);
		}
		listeners.add(listener);
	}

	private void pollVolume(ScheduledExecutorService worker) {
		StorageVolume volume = getPrimaryStorageVolume();
		ArrayList<Listener> changed;
		synchronized (this) {
			if (monitor != worker || lastState.equals(volume.getState()))
				return;
			lastState = volume.getState();
			changed = new ArrayList<>(listeners);
		}
		for (Listener listener : changed) {
			try {
				listener.executor.execute(() -> {
					if (listener.active)
						listener.callback.onStateChanged(volume);
				});
			} catch (RuntimeException e) {
				// A rejected task or a failing inline callback must not stop the monitor.
				android.util.Log.w("StorageManager", e);
			}
		}
	}

	public synchronized void unregisterStorageVolumeCallback(StorageVolumeCallback callback) {
		Objects.requireNonNull(callback);
		for (int i = listeners.size() - 1; i >= 0; --i) {
			if (listeners.get(i).callback == callback)
				listeners.remove(i).active = false;
		}
		if (listeners.isEmpty() && monitor != null) {
			monitor.shutdown();
			monitor = null;
		}
	}
}
