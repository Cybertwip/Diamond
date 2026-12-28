// SPDX-License-Identifier: GPL-3.0-only
package android.app.backup;

import android.content.Context;
import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.os.ParcelFileDescriptor;
import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import junit.framework.TestCase;

public class BackupAgentTest extends TestCase {
	private File root;
	private final ApplicationInfo info = new ApplicationInfo();

	private class Agent extends BackupAgent {
		Agent() {
			attachBaseContext(new ContextWrapper(null) {
				@Override public ApplicationInfo getApplicationInfo() { return info; }
				@Override public String getPackageName() { return "org.example.measure"; }
				@Override public File getDataDir() { return root; }
				@Override public File getExternalFilesDir(String type) { return null; }
				@Override public Context createCredentialProtectedStorageContext() { return this; }
				@Override public Context createDeviceProtectedStorageContext() { return this; }
			});
		}

		@Override public void onBackup(ParcelFileDescriptor old, BackupDataOutput data, ParcelFileDescriptor state) {}
		@Override public void onRestore(BackupDataInput data, int version, ParcelFileDescriptor state) {}
	}

	@Override protected void setUp() throws Exception {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		root = Files.createTempDirectory("backup-agent").toFile().getCanonicalFile();
		info.dataDir = root.getPath();
		info.sourceDir = null;
		info.flags |= ApplicationInfo.FLAG_ALLOW_BACKUP;
	}

	private static void clean(File file) throws IOException {
		if (!Files.isSymbolicLink(file.toPath()) && file.isDirectory())
			for (File child : file.listFiles()) clean(child);
		Files.deleteIfExists(file.toPath());
	}

	@Override protected void tearDown() throws IOException { clean(root); }

	private File write(String name, int length) throws IOException {
		File path = new File(root, name);
		path.getParentFile().mkdirs();
		Files.write(path.toPath(), new byte[length]);
		return path;
	}

	public void testTarMeasurementAndExclusions() throws IOException {
		Agent agent = new Agent();
		File record = write("files/record", 513);
		File skipped = write("no_backup/secret", 4096);
		write("code_cache/compiled", 513);
		write("cache/tmp", 1024);
		write("lib/test.so", 72);
		write("shared_prefs/prefs.xml", 0);
		write("databases/records.db", 512);
		write("files/subdir/é", 3);
		Files.createSymbolicLink(new File(root, "link").toPath(), record.toPath());
		FullBackupDataOutput data = new FullBackupDataOutput(500);
		agent.fullBackupFile(record, data);
		agent.fullBackupFile(skipped, data);
		agent.fullBackupFile(new File(root, "link"), data);
		agent.fullBackupFile(root.getParentFile(), data);
		assertEquals(1536L, data.getSize());
		// record, prefs, db, directory and one non-ASCII filename with a PAX header
		assertEquals(1536L + 512 + 1024 + 512 + 2048, agent.onEstimateFullBackupBytes(500, 0));
		info.flags &= ~ApplicationInfo.FLAG_ALLOW_BACKUP;
		assertEquals(0L, agent.onEstimateFullBackupBytes(500, 0));
	}

	public void testAgentControlsMeasurement() throws IOException {
		final File record = write("record", 5);
		write("other", 1024);
		Agent agent = new Agent() {
			@Override public void onFullBackup(FullBackupDataOutput data) {
				assertEquals(123L, data.getQuota());
				assertEquals(FLAG_DEVICE_TO_DEVICE_TRANSFER, data.getTransportFlags());
				fullBackupFile(record, data);
			}
		};
		assertEquals(1024L, agent.onEstimateFullBackupBytes(123, BackupAgent.FLAG_DEVICE_TO_DEVICE_TRANSFER));
	}

	private long readRules(String xml, int flags) throws Exception {
		BackupAgent.Domains domains = new Agent().new Domains();
		org.kxml2.io.KXmlParser parser = new org.kxml2.io.KXmlParser();
		parser.setInput(new java.io.StringReader(xml));
		FullBackupDataOutput data = new FullBackupDataOutput(10000, flags);
		if (domains.parseRules(parser, flags)) domains.measureTrees(data);
		return data.getSize();
	}

	public void testManifestRulesAndTransportFlags() throws Exception {
		write("shared_prefs/public.xml", 2);
		write("shared_prefs/private.xml", 3);
		write("databases/user.db", 2);
		write("databases/user.db-wal", 2);
		String legacy = "<full-backup-content>"
		    + "<include domain='sharedpref' path='public' requireFlags='clientSideEncryption'/>"
		    + "<include domain='database' path='user.db'/>"
		    + "</full-backup-content>";
		assertEquals(2048L, readRules(legacy, 0));
		assertEquals(3072L, readRules(legacy, BackupAgent.FLAG_CLIENT_SIDE_ENCRYPTION_ENABLED));
		String rules = "<data-extraction-rules><cloud-backup disableIfNoEncryptionCapabilities='true'>"
		    + "<exclude domain='sharedpref' path='private'/></cloud-backup>"
		    + "<device-transfer><include domain='sharedpref' path='public'/></device-transfer>"
		    + "</data-extraction-rules>";
		assertEquals(0L, readRules(rules, 0));
		assertEquals(3072L, readRules(rules, BackupAgent.FLAG_CLIENT_SIDE_ENCRYPTION_ENABLED));
		assertEquals(1024L, readRules(rules, BackupAgent.FLAG_DEVICE_TO_DEVICE_TRANSFER));
	}

	public void testNoBackupTransport() {
		Agent agent = new Agent();
		BackupManager manager = new BackupManager(agent);
		manager.dataChanged();
		BackupManager.dataChanged(agent.getPackageName());
		manager.cancelBackups();
		assertEquals(-1, manager.requestRestore(null));
		assertNull(manager.getUserForAncestralSerialNumber(42));
	}
}
