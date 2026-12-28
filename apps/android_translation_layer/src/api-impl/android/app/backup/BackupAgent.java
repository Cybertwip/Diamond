package android.app.backup;

import android.content.Context;
import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.content.res.XmlResourceParser;
import android.content.res.Resources;
import org.xmlpull.v1.XmlPullParser;
import org.xmlpull.v1.XmlPullParserException;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.attribute.BasicFileAttributes;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.LinkedHashMap;

public abstract class BackupAgent extends ContextWrapper {
	public BackupAgent() {
		super(null);
	}

	/* AOSP BackupAgent (android-16.0.0_r4): lifecycle hooks that do nothing by default. ATL never runs a backup
	 * agent. */
	public void onCreate() {}

	public void onDestroy() {}

	public void onQuotaExceeded(long backupDataBytes, long quotaBytes) {}

	/* AOSP BackupAgent: the key/value backup and restore every agent implements */
	public abstract void onBackup(android.os.ParcelFileDescriptor oldState, BackupDataOutput data, android.os.ParcelFileDescriptor newState) throws java.io.IOException;

	public abstract void onRestore(BackupDataInput data, int appVersionCode, android.os.ParcelFileDescriptor newState) throws java.io.IOException;

	// FullBackupDataOutput's public constructors use Android's measurement mode. A tar
	// entry has a header and whole 512-byte data blocks. Paths outside ustar's limits
	// need the extra PAX header and payload block used by androidfw::write_tarfile.
	private void measure(File file, File root, String domain, BasicFileAttributes stat,
	                     FullBackupDataOutput output) {
		String name = root.toPath().relativize(file.toPath()).toString();
		if (name.isEmpty()) return;
		long size = stat.isDirectory() ? 0 : stat.size();
		String prefix = "apps/" + getPackageName() + "/" + domain;
		boolean extended = prefix.length() >= 155 || name.length() >= 100 || size > 077777777777L
		    || !StandardCharsets.US_ASCII.newEncoder().canEncode(file.getPath());
		output.addSize((extended ? 1536 : 512) + ((size + 511) / 512) * 512);
	}

	// ApplicationInfo in ATL does not retain XML backup resource IDs. Read them
	// from the application's manifest before enumerating its private files.
	private boolean readRules(Domains domains, int flags) throws IOException, XmlPullParserException {
		String source = getApplicationInfo().sourceDir;
		if (source == null) return true;
		final String android = "http://schemas.android.com/apk/res/android";
		try (XmlResourceParser manifest = getAssets().openXmlResourceParser(0, "AndroidManifest.xml")) {
			while (manifest.next() != XmlPullParser.END_DOCUMENT) {
				if (manifest.getEventType() != XmlPullParser.START_TAG || !"application".equals(manifest.getName())) continue;
				if (!manifest.getAttributeBooleanValue(android, "allowBackup", true)) return false;
				int rules = manifest.getAttributeResourceValue(android, "dataExtractionRules", 0);
				if (rules == 0) {
					rules = manifest.getAttributeResourceValue(android, "fullBackupContent", 0);
					if (rules == 0) return manifest.getAttributeBooleanValue(android, "fullBackupContent", true);
				}
				try (XmlResourceParser parser = getResources().getXml(rules)) {
					return domains.parseRules(parser, flags);
				}
			}
		}
		return false;
	}

	final class Domains {
		private final LinkedHashMap<File, String> roots = new LinkedHashMap<>();
		private final ArrayList<File> excluded = new ArrayList<>();

		private final LinkedHashMap<String, File> xmlDomains = new LinkedHashMap<>();
		private final LinkedHashMap<File, File> includes = new LinkedHashMap<>();
		private boolean explicitIncludes;

		boolean parseRules(XmlPullParser parser, int flags) throws IOException, XmlPullParserException {
			parser.nextTag();
			boolean legacy = "full-backup-content".equals(parser.getName());
			if (!legacy && !"data-extraction-rules".equals(parser.getName())) return false;
			String section = (flags & FLAG_DEVICE_TO_DEVICE_TRANSFER) != 0 ? "device-transfer" : "cloud-backup";
			boolean active = legacy;
			while (parser.next() != XmlPullParser.END_DOCUMENT) {
				if (parser.getEventType() == XmlPullParser.END_TAG && section.equals(parser.getName())) active = false;
				if (parser.getEventType() != XmlPullParser.START_TAG) continue;
				String tag = parser.getName();
				if (!legacy && section.equals(tag)) {
					active = true;
					if ("cloud-backup".equals(tag)
					        && "true".equals(parser.getAttributeValue(null, "disableIfNoEncryptionCapabilities"))
					        && (flags & FLAG_CLIENT_SIDE_ENCRYPTION_ENABLED) == 0) return false;
					continue;
				}
				if (!active) continue;
				boolean include = "include".equals(tag);
				if (!include && !"exclude".equals(tag)) return false;
				String domain = parser.getAttributeValue(null, "domain");
				File root = xmlDomains.get(domain);
				if (root == null) continue;
				String name = parser.getAttributeValue(null, "path");
				if (name == null) name = "";
				if (name.contains("..") || name.contains("//") || name.startsWith("/")) continue;
				File file = new File(root, name).getCanonicalFile();
				if (!file.toPath().startsWith(root.toPath())) continue;
				if (include) {
					explicitIncludes = true;
					String required = parser.getAttributeValue(null, "requireFlags");
					if (legacy && required != null) {
						if (required.contains("clientSideEncryption") && (flags & FLAG_CLIENT_SIDE_ENCRYPTION_ENABLED) == 0) continue;
						if (required.contains("deviceToDeviceTransfer") && (flags & FLAG_DEVICE_TO_DEVICE_TRANSFER) == 0) continue;
					}
				}
				addRule(root, file, include);
				if (!file.isDirectory()) {
					if ("database".equals(domain)) {
						addRule(root, new File(file + "-journal"), include);
						addRule(root, new File(file + "-wal"), include);
					} else if ("sharedpref".equals(domain) && !name.endsWith(".xml")) {
						addRule(root, new File(file + ".xml"), include);
					}
				}
			}
			return true;
		}

		private void addRule(File root, File file, boolean include) {
			if (include) includes.put(file, root);
			else excluded.add(file);
		}

		Domains() throws IOException {
			addStorage(createCredentialProtectedStorageContext(), "");
			addStorage(createDeviceProtectedStorageContext(), "d_");
			String lib = getApplicationInfo().nativeLibraryDir;
			if (lib != null) excluded.add(new File(lib).getCanonicalFile());
			if (android.os.Process.myUid() != android.os.Process.SYSTEM_UID) {
				File external = getExternalFilesDir(null);
				if (external != null) {
					roots.put(external.getCanonicalFile(), "ef");
					xmlDomains.put("external", external.getCanonicalFile());
				}
			}
		}

		private void addStorage(Context context, String prefix) throws IOException {
			File root = context.getDataDir().getCanonicalFile();
			// ATL may share a data directory between both protected storage contexts.
			String type = prefix.isEmpty() ? "" : "device_";
			xmlDomains.put(type + "root", root);
			xmlDomains.put(type + "file", new File(root, "files"));
			xmlDomains.put(type + "sharedpref", new File(root, "shared_prefs"));
			xmlDomains.put(type + "database", new File(root, "databases"));
			if (roots.containsKey(root) || root.getParentFile() == null) return;
			roots.put(root, prefix + "r");
			roots.put(new File(root, "files"), prefix + "f");
			roots.put(new File(root, "databases"), prefix + "db");
			roots.put(new File(root, "shared_prefs"), prefix + "sp");
			for (String name : new String[]{"cache", "code_cache", "no_backup", "lib", "Android"})
				excluded.add(new File(root, name));
		}

		private File domain(File file) {
			File match = null;
			for (File root : roots.keySet()) {
				if (file.toPath().startsWith(root.toPath())
				        && (match == null || root.getPath().length() > match.getPath().length())) match = root;
			}
			if (match != null) {
				for (File skip : excluded) {
					if ("ef".equals(roots.get(match)) && match.toPath().startsWith(skip.toPath()) && !skip.equals(match)) continue;
					if (file.toPath().startsWith(skip.toPath())) return null;
				}
			}
			return match;
		}

		void measureTrees(FullBackupDataOutput data) {
			if (explicitIncludes) {
				for (File file : includes.keySet()) visit(file, includes.get(file), data, true);
			} else {
				for (File root : roots.keySet()) visit(root, root, data, true);
			}
		}

		void visit(File file, File root, FullBackupDataOutput output, boolean recursive) {
			ArrayDeque<File> queue = new ArrayDeque<>();
			queue.add(file);
			while (!queue.isEmpty()) {
				File entry = queue.removeLast();
				if (!root.equals(domain(entry))) continue;
				try {
					BasicFileAttributes stat = Files.readAttributes(entry.toPath(), BasicFileAttributes.class,
					    LinkOption.NOFOLLOW_LINKS);
					if (!stat.isRegularFile() && !stat.isDirectory()) continue;
					if (!entry.equals(entry.getCanonicalFile())) continue;
					measure(entry, root, roots.get(root), stat, output);
					if (recursive && stat.isDirectory()) {
						File[] children = entry.listFiles();
						if (children != null) for (File child : children) queue.add(child);
					}
				} catch (IOException ignored) {
					// A file may disappear between directory enumeration and lstat.
				}
			}
		}
	}

	public final void fullBackupFile(File file, FullBackupDataOutput output) {
		try {
			Domains domains = new Domains();
			File path = file.getAbsoluteFile().toPath().normalize().toFile();
			File root = domains.domain(path);
			if (root != null) domains.visit(path, root, output, false);
		} catch (IOException e) {
			android.util.Log.w("BackupAgent", "Unable to obtain canonical paths", e);
		}
	}

	public static final int RESULT_SUCCESS = 0;
	public static final int RESULT_ERROR = -1;
	public static final int TYPE_EOF = 0;
	public static final int TYPE_FILE = 1;
	public static final int TYPE_DIRECTORY = 2;
	public static final int TYPE_SYMLINK = 3;
	public static final int FLAG_CLIENT_SIDE_ENCRYPTION_ENABLED = 1;
	public static final int FLAG_DEVICE_TO_DEVICE_TRANSFER = 2;
	public static final int FLAG_SKIP_RESTORE_FOR_LAUNCHED_APPS = 1 << 2;
	public static final int FLAG_CROSS_PLATFORM_DATA_TRANSFER_IOS = 1 << 3;
	public static final int FLAG_FAKE_CLIENT_SIDE_ENCRYPTION_ENABLED = 1 << 31;

	/* AOSP BackupAgent.onRestore(BackupDataInput, long, ParcelFileDescriptor): the int variant with the version
	 * code cut to int */
	public void onRestore(BackupDataInput data, long appVersionCode, android.os.ParcelFileDescriptor newState) throws java.io.IOException {
		onRestore(data, (int) appVersionCode, newState);
	}

	// Measure the eligible application trees. Each domain is visited once, even
	// when external files live inside ATL's private data directory.
	public void onFullBackup(FullBackupDataOutput data) throws IOException {
		ApplicationInfo info = getApplicationInfo();
		if ((info.flags & ApplicationInfo.FLAG_ALLOW_BACKUP) == 0 || info.dataDir == null) return;
		Domains domains = new Domains();
		try {
			if (!readRules(domains, data.getTransportFlags())) return;
		} catch (XmlPullParserException | IOException | Resources.NotFoundException error) {
			android.util.Log.w("BackupAgent", "Unable to read backup rules", error);
			return;
		}
		domains.measureTrees(data);
	}

	public long onEstimateFullBackupBytes(long quotaBytes, int transportFlags) throws IOException {
		FullBackupDataOutput measure = new FullBackupDataOutput(quotaBytes, transportFlags);
		onFullBackup(measure);
		return measure.getSize();
	}

	/* AOSP BackupAgent.onRestoreFile(FullRestoreDataInput): the six-argument variant with the values of the input */
	public void onRestoreFile(FullRestoreDataInput data) throws java.io.IOException {
		onRestoreFile(data.getData(), data.getSize(), data.getDestination(), data.getType(), data.getMode(),
		              data.getModificationTimeSeconds());
	}

	/* AOSP BackupAgent.onRestoreFile(): FullBackup.restoreFile() (native): copies size bytes from the pipe to the
	 * destination (a file, or a directory for TYPE_DIRECTORY), then sets the mode when it is not negative and the
	 * modification time; the bytes are read and dropped when the destination is null. (AOSP first asks the
	 * app's backup rules whether the file may be restored, ATL has no backup scheme.) */
	public void onRestoreFile(android.os.ParcelFileDescriptor data, long size, java.io.File destination, int type, long mode, long mtime) throws java.io.IOException {
		java.io.InputStream in = new java.io.FileInputStream(data.getFileDescriptor());
		if (type == TYPE_DIRECTORY) {
			if (destination != null) {
				destination.mkdirs();
				applyModeAndTime(destination, mode, mtime);
			}
			return;
		}
		java.io.OutputStream out = null;
		if (destination != null) {
			java.io.File parent = destination.getParentFile();
			if (parent != null)
				parent.mkdirs();
			out = new java.io.FileOutputStream(destination);
		}
		try {
			byte[] buffer = new byte[32 * 1024];
			long remaining = size;
			while (remaining > 0) {
				int n = in.read(buffer, 0, (int) Math.min(buffer.length, remaining));
				if (n < 0)
					break;
				if (out != null)
					out.write(buffer, 0, n);
				remaining -= n;
			}
		} finally {
			if (out != null)
				out.close();
		}
		if (destination != null)
			applyModeAndTime(destination, mode, mtime);
	}

	private static void applyModeAndTime(java.io.File f, long mode, long mtime) {
		if (mode >= 0) {
			f.setReadable((mode & 0444) != 0, (mode & 0004) == 0);
			f.setWritable((mode & 0222) != 0, (mode & 0002) == 0);
			f.setExecutable((mode & 0111) != 0, (mode & 0001) == 0);
		}
		if (mtime > 0)
			f.setLastModified(mtime * 1000);
	}

	/* AOSP BackupAgent.onRestoreFinished(): empty */
	public void onRestoreFinished() {}
}
