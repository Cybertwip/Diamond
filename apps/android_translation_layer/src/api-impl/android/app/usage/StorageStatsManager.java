package android.app.usage;

import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.os.Environment;
import android.os.UserHandle;
import android.os.storage.StorageManager;
import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.nio.file.FileVisitResult;
import java.nio.file.Files;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.SimpleFileVisitor;
import java.nio.file.attribute.BasicFileAttributes;
import java.util.Objects;
import java.util.UUID;

/* AOSP StorageStatsManager.queryStatsForPackage(). AOSP's StorageStatsService asks installd for the sizes;
 * ATL has no installd, so the package's files are measured here as installd's getAppSize() does: code = the
 * APKs, data = the data directory (including the cache), cache = internal, code and external caches */
public class StorageStatsManager {
	private final Context mContext;

	/** {@hide} */
	public StorageStatsManager(Context context) {
		mContext = context;
	}

	public StorageStats queryStatsForPackage(UUID storageUuid, String packageName, UserHandle user)
	    throws PackageManager.NameNotFoundException, IOException {
		dataVolume(storageUuid);
		if (!android.os.Process.myUserHandle().equals(user))
			throw new PackageManager.NameNotFoundException(packageName);
		final ApplicationInfo appInfo = mContext.getPackageManager().getApplicationInfo(packageName, 0);
		final StorageStats stats = new StorageStats();
		stats.codeBytes = sizeOf(appInfo.sourceDir);
		if (appInfo.splitSourceDirs != null) {
			for (String split : appInfo.splitSourceDirs)
				stats.codeBytes += sizeOf(split);
		}
		// A framework context can have a working profile before the package
		// parser has filled in dataDir. Only use it for the caller itself.
		File data = appInfo.dataDir == null ? null : new File(appInfo.dataDir);
		if (data == null && packageName.equals(mContext.getPackageName()))
			data = mContext.getDataDir();
		if (data != null)
			measureData(data.toPath(), packageName, stats, false);
		return stats;
	}

	/** @hide Cache-only requests must not walk the app's databases and downloads. */
	public long getCacheSizeBytes(UUID storageUuid) throws IOException {
		dataVolume(storageUuid);
		StorageStats stats = new StorageStats();
		measureData(mContext.getDataDir().toPath(), mContext.getPackageName(), stats, true);
		return stats.getCacheBytes();
	}

	private static File dataVolume(UUID storageUuid) throws IOException {
		File data = Environment.getDataDirectory();
		if (!StorageManager.UUID_DEFAULT.equals(Objects.requireNonNull(storageUuid)) || !data.isDirectory())
			throw new FileNotFoundException(storageUuid.toString());
		return data;
	}

	/* AOSP StorageStatsService.getTotalBytes()/getFreeBytes() for the internal volume: the size of /data and
	 * what is free there (AOSP also rounds the total up to a storage size and adds the clearable cache to
	 * the free bytes; ATL does neither). */
	public long getTotalBytes(UUID storageUuid) throws IOException {
		return dataVolume(storageUuid).getTotalSpace();
	}

	public long getFreeBytes(UUID storageUuid) throws IOException {
		return new StorageManager().getAllocatableBytes(storageUuid);
	}

	/* AOSP queryStatsForUid(): the sum of the packages of the uid; ATL's only package is the app's own */
	public StorageStats queryStatsForUid(UUID storageUuid, int uid) throws IOException {
		if (uid != android.os.Process.myUid()) {
			dataVolume(storageUuid);
			return new StorageStats();
		}
		try {
			return queryStatsForPackage(storageUuid, mContext.getPackageName(), android.os.Process.myUserHandle());
		} catch (PackageManager.NameNotFoundException e) {
			throw new IOException(e);
		}
	}

	/* AOSP queryStatsForUser(): the sum over the packages of the user; ATL's only package is the app's own */
	public StorageStats queryStatsForUser(UUID storageUuid, UserHandle user) throws IOException {
		if (!android.os.Process.myUserHandle().equals(user)) {
			dataVolume(storageUuid);
			return new StorageStats();
		}
		return queryStatsForUid(storageUuid, android.os.Process.myUid());
	}

	private static long sizeOf(String path) {
		if (path == null)
			return 0;
		File file = new File(path);
		return !Files.isSymbolicLink(file.toPath()) && file.isFile() ? file.length() : 0;
	}

	// One walk. The public media folders can be symlinks to other locations.
	// External cache lives inside the profile, so count its bytes only once.
	private static void measureData(Path root, String packageName, StorageStats stats, boolean cacheOnly) throws IOException {
		Path cache = root.resolve("cache");
		Path codeCache = root.resolve("code_cache");
		Path external = root.resolve("Android/data").resolve(packageName).resolve("cache");
		Files.walkFileTree(root, new SimpleFileVisitor<Path>() {
			@Override public FileVisitResult preVisitDirectory(Path dir, BasicFileAttributes attrs) {
				if (cacheOnly && !dir.startsWith(cache) && !dir.startsWith(codeCache)
				    && !dir.startsWith(external) && !external.startsWith(dir))
					return FileVisitResult.SKIP_SUBTREE;
				return FileVisitResult.CONTINUE;
			}

			@Override public FileVisitResult visitFile(Path file, BasicFileAttributes attrs) {
				if (attrs.isRegularFile()) {
					long bytes = attrs.size();
					stats.dataBytes += bytes;
					if (file.startsWith(external)) {
						stats.externalCacheBytes += bytes;
						stats.cacheBytes += bytes;
					} else if (file.startsWith(cache) || file.startsWith(codeCache)) {
						stats.cacheBytes += bytes;
					}
				}
				return FileVisitResult.CONTINUE;
			}

			@Override public FileVisitResult visitFileFailed(Path file, IOException error) throws IOException {
				// The data directory may not exist yet, and live caches can be evicted mid-walk.
				if (error instanceof NoSuchFileException)
					return FileVisitResult.CONTINUE;
				throw error;
			}
		});
	}
}
