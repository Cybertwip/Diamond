// SPDX-License-Identifier: GPL-3.0-only
package android.app.backup;

import android.app.SharedPreferencesImpl;
import android.content.ContextWrapper;
import android.content.SharedPreferences;
import android.os.ParcelFileDescriptor;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.HashSet;
import junit.framework.TestCase;

public class BackupHelpersTest extends TestCase {
	private File root;
	private File data;
	private File state;

	@Override protected void setUp() throws Exception {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		root = Files.createTempDirectory("backup-helper").toFile().getCanonicalFile();
		data = new File(root, "records");
		state = new File(root, "state");
	}

	private static void clean(File file) throws IOException {
		if (!Files.isSymbolicLink(file.toPath()) && file.isDirectory())
			for (File child : file.listFiles()) clean(child);
		Files.deleteIfExists(file.toPath());
	}

	@Override protected void tearDown() throws IOException { clean(root); }

	public void testWireFormatChunkingAndDeletion() throws Exception {
		try (FileOutputStream file = new FileOutputStream(data)) {
			BackupDataOutput out = new BackupDataOutput(file.getFD(), 1234L, 5);
			assertEquals(1234L, out.getQuota());
			assertEquals(5, out.getTransportFlags());
			out.setKeyPrefix("p");
			assertEquals(16, out.writeEntityHeader("x", 3));
			out.writeEntityData(new byte[]{-1, 7}, 2);
			try { out.writeEntityHeader("bad", 1); fail(); } catch (IOException expected) {}
			assertEquals(1, out.writeEntityData(new byte[]{9}, 1));
			out.writeEntityHeader("empty", 0);
			out.writeEntityHeader("é", -1);
			assertTrue(file.getFD().valid());
		}
		byte[] wire = Files.readAllBytes(data.toPath());
		byte[] firstRecord = {'D','a','t','a',3,0,0,0,3,0,0,0,'p',':','x',0,-1,7,9,(byte)0xbc};
		assertTrue(Arrays.equals(firstRecord, Arrays.copyOf(wire, firstRecord.length)));
		try (FileInputStream file = new FileInputStream(data)) {
			BackupDataInput input = new BackupDataInput(file.getFD());
			try { input.getKey(); fail(); } catch (IllegalStateException expected) {}
			assertTrue(input.readNextHeader());
			assertEquals("p:x", input.getKey());
			BackupDataInputStream entity = new BackupDataInputStream(input, "x");
			assertEquals(3, entity.size());
			assertEquals(255, entity.read());
			byte[] buffer = new byte[5];
			assertEquals(2, entity.read(buffer, 1, 4));
			assertEquals(7, buffer[1]);
			assertEquals(9, buffer[2]);
			assertEquals(0, entity.read(buffer));
			assertEquals(-1, entity.read());
			assertTrue(input.readNextHeader());
			assertEquals(0, input.getDataSize());
			assertTrue(input.readNextHeader());
			assertEquals("p:é", input.getKey());
			assertEquals(-1, input.getDataSize());
			assertFalse(input.readNextHeader());
			try { input.getDataSize(); fail(); } catch (IllegalStateException expected) {}
		}
	}

	public void testRejectsInvalidLengthsAndTruncation() throws Exception {
		byte[] bad = ByteBuffer.allocate(12).order(ByteOrder.LITTLE_ENDIAN)
		    .putInt(0x61746144).putInt(Integer.MAX_VALUE).putInt(1).array();
		Files.write(data.toPath(), bad);
		try (FileInputStream file = new FileInputStream(data)) {
			try { new BackupDataInput(file.getFD()).readNextHeader(); fail(); } catch (IOException expected) {}
		}
		try (FileOutputStream file = new FileOutputStream(data)) {
			BackupDataOutput out = new BackupDataOutput(file.getFD());
			out.writeEntityHeader("full", 3);
			out.writeEntityData(new byte[]{3, 4, 5}, 3);
			try { out.writeEntityData(new byte[]{6}, 1); fail(); } catch (IOException expected) {}
			out.writeEntityHeader("short", 7);
			out.writeEntityData(new byte[]{1}, 1);
		}
		try (FileInputStream file = new FileInputStream(data)) {
			BackupDataInput input = new BackupDataInput(file.getFD());
			assertTrue(input.readNextHeader());
			assertTrue(input.readNextHeader());
			assertEquals("short", input.getKey());
			try { input.skipEntityData(); fail(); } catch (IOException expected) {}
		}
	}

	private static final class Storage extends ContextWrapper {
		final File files, prefs;
		final SharedPreferences options;
		Storage(File root) {
			super(null);
			files = new File(root, "files");
			prefs = new File(root, "shared_prefs");
			assertTrue(files.mkdir());
			assertTrue(prefs.mkdir());
			options = new SharedPreferencesImpl(getSharedPrefsFile("options"), 0);
		}
		@Override public File getFilesDir() { return files; }
		@Override public File getSharedPrefsFile(String name) { return new File(prefs, name + ".xml"); }
		@Override public SharedPreferences getSharedPreferences(String name, int mode) {
			assertEquals("options", name);
			return options;
		}
	}

	private static ParcelFileDescriptor output(File file) throws IOException {
		return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_CREATE
		    | ParcelFileDescriptor.MODE_TRUNCATE | ParcelFileDescriptor.MODE_READ_WRITE);
	}

	private void backup(BackupAgentHelper agent, File old, File next) throws IOException {
		try (FileOutputStream out = new FileOutputStream(data);
		     ParcelFileDescriptor previous = old == null ? null : ParcelFileDescriptor.open(old, ParcelFileDescriptor.MODE_READ_ONLY);
		     ParcelFileDescriptor result = output(next)) {
			agent.onBackup(previous, new BackupDataOutput(out.getFD()), result);
			assertTrue(result.getFileDescriptor().valid());
		}
	}

	private void restore(BackupAgentHelper agent) throws IOException {
		try (FileInputStream in = new FileInputStream(data); ParcelFileDescriptor result = output(state)) {
			agent.onRestore(new BackupDataInput(in.getFD()), 1, result);
		}
	}

	public void testFilesPreferencesAndIncrementalState() throws Exception {
		Storage store = new Storage(root);
		BackupAgentHelper agent = new BackupAgentHelper();
		agent.addHelper("settings", new SharedPreferencesBackupHelper(store, "options"));
		agent.addHelper("docs", new FileBackupHelper(store, "save:1"));
		File save = new File(store.files, "save:1");
		byte[] bytes = new byte[32773];
		bytes[32001] = -33;
		Files.write(save.toPath(), bytes);
		HashSet<String> tags = new HashSet<>(Arrays.asList("local", "favorite"));
		store.options.edit().putString("name", "初").putStringSet("tags", tags).putInt("count", 13).apply();
		backup(agent, null, state);
		ByteBuffer raw = ByteBuffer.wrap(Files.readAllBytes(state.toPath())).order(ByteOrder.LITTLE_ENDIAN);
		assertEquals(0x01706c48, raw.getInt(4));
		assertEquals(0x70616e53, raw.getInt(raw.getInt(0)));
		Files.delete(save.toPath());
		assertTrue(store.options.edit().clear().putBoolean("changed", true).commit());
		restore(agent);
		assertTrue(Arrays.equals(bytes, Files.readAllBytes(save.toPath())));
		assertFalse(store.options.contains("changed"));
		assertEquals(13, store.options.getInt("count", -1));
		assertEquals("初", store.options.getString("name", null));
		assertEquals(tags, store.options.getStringSet("tags", null));
		File next = new File(root, "next");
		backup(agent, state, next);
		assertEquals(0L, data.length());
		long mtime = save.lastModified();
		bytes[32001]++;
		Files.write(save.toPath(), bytes);
		assertTrue(save.setLastModified(mtime));
		backup(agent, next, state);
		try (FileInputStream in = new FileInputStream(data)) {
			BackupDataInput stream = new BackupDataInput(in.getFD());
			assertTrue(stream.readNextHeader());
			assertEquals("docs:save:1", stream.getKey());
			assertEquals(16 + bytes.length, stream.getDataSize());
			assertFalse(stream.readNextHeader());
		}
		Files.delete(save.toPath());
		backup(agent, state, next);
		try (FileInputStream in = new FileInputStream(data)) {
			BackupDataInput stream = new BackupDataInput(in.getFD());
			assertTrue(stream.readNextHeader());
			assertEquals("docs:save:1", stream.getKey());
			assertEquals(-1, stream.getDataSize());
			assertFalse(stream.readNextHeader());
		}
	}

	public void testNoEscapesOrPartialOverwrite() throws Exception {
		Storage store = new Storage(root);
		BackupAgentHelper agent = new BackupAgentHelper();
		agent.addHelper("files", new FileBackupHelper(store, "save"));
		for (String name : new String[]{"../escape", "a/../escape", "/escape"}) {
			try { new FileBackupHelper(store, name); fail(); } catch (IllegalArgumentException expected) {}
		}
		File save = new File(store.files, "save");
		Files.write(save.toPath(), new byte[]{7});
		try (FileOutputStream out = new FileOutputStream(data)) {
			BackupDataOutput stream = new BackupDataOutput(out.getFD());
			for (String key : new String[]{"unknown:save", "files:../escape", "files:save"}) {
				stream.writeEntityHeader(key, 17);
				stream.writeEntityData(new byte[]{1,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0}, 16);
				if (!key.equals("files:save")) stream.writeEntityData(new byte[]{2}, 1);
			}
		}
		try { restore(agent); fail(); } catch (IOException expected) {}
		assertFalse(new File(root, "escape").exists());
		assertEquals(7, Files.readAllBytes(save.toPath())[0]);
		File outside = new File(root, "outside");
		Files.write(outside.toPath(), "outside".getBytes(StandardCharsets.UTF_8));
		Files.delete(save.toPath());
		Files.createSymbolicLink(save.toPath(), outside.toPath());
		try { backup(agent, null, state); fail(); } catch (IOException expected) {}
		assertEquals("outside", new String(Files.readAllBytes(outside.toPath()), StandardCharsets.UTF_8));
	}
}
