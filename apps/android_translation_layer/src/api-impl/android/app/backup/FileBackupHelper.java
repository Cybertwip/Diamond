// SPDX-License-Identifier: GPL-3.0-only
package android.app.backup;

import android.content.Context;
import android.os.ParcelFileDescriptor;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.EOFException;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.UncheckedIOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.BasicFileAttributes;
import java.util.Arrays;
import java.util.Map;
import java.util.TreeMap;
import java.util.zip.CRC32;

public class FileBackupHelper extends FileBackupHelperBase {
	public FileBackupHelper(Context context, String... files) {
		super(context, files, false);
	}
}

/** The Snap/File snapshot and the 16-byte v1 file entity metadata are defined
 * in art_standalone/libandroidfw/BackupHelpers.cpp and BackupHelpers.h. */
abstract class FileBackupHelperBase implements BackupHelper {
	private static final int SNAP = 0x70616e53, FILE = 0x656c6946;
	final Context context;
	private final TreeMap<String, Path> targets = new TreeMap<>();

	FileBackupHelperBase(Context context, String[] keys, boolean prefs) {
		this.context = context;
		for (String key : keys) {
			if (key.isEmpty() || key.indexOf(0) != -1 || key.getBytes(StandardCharsets.UTF_8).length > BackupDataOutput.MAX_KEY_BYTES
			    || (prefs && key.indexOf('/') >= 0)) throw new IllegalArgumentException("Invalid backup key");
			for (String component : key.split("/", -1))
				if (component.isEmpty() || component.equals("..") || component.equals("."))
					throw new IllegalArgumentException("Invalid path component");
			File file = prefs ? context.getSharedPrefsFile(key) : new File(context.getFilesDir(), key);
			if (targets.put(key, file.toPath().toAbsolutePath()) != null)
				throw new IllegalArgumentException("Duplicate backup key");
		}
	}

	// Only app-specified paths are ever opened. The restore stream supplies a map
	// lookup key, never a destination path. Do not follow links in app storage.
	static void checkPath(Path path) throws IOException {
		for (Path part = path; part != null; part = part.getParent())
			if (Files.isSymbolicLink(part)) throw new IOException("Backup path contains a symbolic link");
	}

	private static TreeMap<String, int[]> readState(ParcelFileDescriptor oldState) {
		TreeMap<String, int[]> files = new TreeMap<>();
		if (oldState == null) return files;
		FileInputStream file = new FileInputStream(oldState.getFileDescriptor());
		DataInputStream in = new DataInputStream(file);
		try {
			if (Integer.reverseBytes(in.readInt()) != SNAP) return files;
			int count = Integer.reverseBytes(in.readInt());
			if (Integer.reverseBytes(in.readInt()) != FILE) return files;
			int remaining = Integer.reverseBytes(in.readInt()) - 16;
			if (count < 0 || count > remaining / 28 || remaining > in.available())
				return files;
			for (int i = 0; i < count; i++) {
				int[] state = new int[5];
				for (int f = 0; f < state.length; f++) state[f] = Integer.reverseBytes(in.readInt());
				int n = Integer.reverseBytes(in.readInt());
				if (n <= 0 || n > BackupDataOutput.MAX_KEY_BYTES || n > remaining - 24) throw new IOException();
				byte[] key = new byte[(n + 3) & ~3];
				in.readFully(key);
				files.put(new String(key, 0, n, StandardCharsets.UTF_8), state);
				remaining -= 24 + key.length;
			}
			if (remaining != 0 || count != files.size()) files.clear();
		} catch (IOException invalidState) {
			// A missing or invalid incremental snapshot requests a fresh backup.
			files.clear();
		}
		return files;
	}

	private static void writeState(ParcelFileDescriptor descriptor, TreeMap<String, int[]> files) throws IOException {
		DataOutputStream out = new DataOutputStream(new FileOutputStream(descriptor.getFileDescriptor()));
		int length = 16;
		for (String key : files.keySet())
			length = Math.addExact(length, 24 + ((key.getBytes(StandardCharsets.UTF_8).length + 3) & ~3));
		out.writeInt(Integer.reverseBytes(SNAP));
		out.writeInt(Integer.reverseBytes(files.size()));
		out.writeInt(Integer.reverseBytes(FILE));
		out.writeInt(Integer.reverseBytes(length));
		for (Map.Entry<String, int[]> entry : files.entrySet()) {
			byte[] key = entry.getKey().getBytes(StandardCharsets.UTF_8);
			for (int value : entry.getValue()) out.writeInt(Integer.reverseBytes(value));
			out.writeInt(Integer.reverseBytes(key.length));
			out.write(key);
			for (int i = 0; i < (-key.length & 3); i++) out.writeByte(0xab);
		}
	}

	private static int copy(Path file, BackupDataOutput data, String key, int[] state, byte[] buffer) throws IOException {
		try (InputStream in = Files.newInputStream(file, LinkOption.NOFOLLOW_LINKS)) {
			if (data != null) {
				data.writeEntityHeader(key, state[3] + 16);
				byte[] metadata = ByteBuffer.allocate(16).order(ByteOrder.LITTLE_ENDIAN).putInt(1).putInt(state[2]).array();
				data.writeEntityData(metadata, metadata.length);
			}
			CRC32 crc = new CRC32();
			for (int remaining = state[3]; remaining > 0;) {
				int n = in.read(buffer, 0, Math.min(remaining, buffer.length));
				if (n < 0) throw new EOFException();
				crc.update(buffer, 0, n);
				if (data != null) data.writeEntityData(buffer, n);
				remaining -= n;
			}
			if (in.read() != -1) throw new IOException("File grew during backup");
			return (int)crc.getValue();
		}
	}

	final void flushPreferences() throws IOException {
		for (Map.Entry<String, Path> target : targets.entrySet()) {
			Path file = target.getValue();
			checkPath(file);
			checkPath(file.resolveSibling(file.getFileName() + ".bak"));
			android.content.SharedPreferences prefs = context.getSharedPreferences(target.getKey(), Context.MODE_PRIVATE);
			// A synchronous edit waits behind any previously queued apply().
			if ((Files.exists(file) || !prefs.getAll().isEmpty()) && !prefs.edit().commit())
				throw new IOException("SharedPreferences commit");
		}
	}

	private void snapshot(ParcelFileDescriptor oldState, BackupDataOutput data, ParcelFileDescriptor newState) throws IOException {
		TreeMap<String, int[]> previous = readState(oldState), current = new TreeMap<>();
		byte[] buffer = new byte[16384];
		for (Map.Entry<String, Path> target : targets.entrySet()) {
			String key = target.getKey();
			Path file = target.getValue();
			checkPath(file);
			BasicFileAttributes attrs;
			try { attrs = Files.readAttributes(file, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS); }
			catch (NoSuchFileException deleted) { continue; }
			if (!attrs.isRegularFile() || attrs.size() > Integer.MAX_VALUE - 16) throw new IOException("Unsupported backup file");
			int mode = (Integer)Files.getAttribute(file, "unix:mode", LinkOption.NOFOLLOW_LINKS);
			int[] old = previous.remove(key);
			int[] state = {(int)(attrs.lastModifiedTime().toMillis() / 1000), 0, mode, (int)attrs.size(), 0};
			// Read new and changed files only once. Equal size and mtime alone
			// cannot tell apart rapid edits within one second.
			if (old != null && state[0] == old[0] && mode == old[2] && state[3] == old[3]) {
				state[4] = copy(file, null, key, state, buffer);
				if (!Arrays.equals(old, state)) state[4] = copy(file, data, key, state, buffer);
			} else {
				state[4] = copy(file, data, key, state, buffer);
			}
			current.put(key, state);
		}
		for (String deleted : previous.keySet()) data.writeEntityHeader(deleted, -1);
		writeState(newState, current);
	}

	@Override public void performBackup(ParcelFileDescriptor oldState, BackupDataOutput data, ParcelFileDescriptor newState) {
		try { snapshot(oldState, data, newState); }
		catch (IOException error) { throw new UncheckedIOException(error); }
	}

	@Override public void writeNewStateDescription(ParcelFileDescriptor newState) {
		try { snapshot(null, null, newState); }
		catch (IOException error) { throw new UncheckedIOException(error); }
	}

	@Override public void restoreEntity(BackupDataInputStream data) {
		Path target = targets.get(data.getKey());
		if (target == null) return;
		try {
			checkPath(target);
			if (data.size() == -1) {
				delete(data.getKey(), target);
				return;
			}
			if (data.size() < 16) throw new EOFException();
			byte[] header = new byte[16];
			for (int n = 0; n < header.length;) {
				int count = data.read(header, n, header.length - n);
				if (count <= 0) throw new EOFException();
				n += count;
			}
			ByteBuffer metadata = ByteBuffer.wrap(header).order(ByteOrder.LITTLE_ENDIAN);
			if (metadata.getInt() != 1) throw new IOException("Unsupported file metadata");
			restore(target, data, metadata.getInt());
		} catch (IOException error) { throw new UncheckedIOException(error); }
	}

	void delete(String key, Path target) throws IOException {
		if (Files.isRegularFile(target, LinkOption.NOFOLLOW_LINKS)) Files.deleteIfExists(target);
	}

	void restore(Path target, BackupDataInputStream data, int mode) throws IOException {
		Path parent = target.getParent();
		Files.createDirectories(parent);
		checkPath(parent);
		Path temp = Files.createTempFile(parent, ".restore-", ".tmp");
		try {
			byte[] buffer = new byte[16384];
			try (OutputStream out = Files.newOutputStream(temp, StandardOpenOption.WRITE, LinkOption.NOFOLLOW_LINKS)) {
				for (int remaining = data.size() - 16; remaining > 0;) {
					int count = data.read(buffer, 0, Math.min(remaining, buffer.length));
					if (count <= 0) throw new EOFException();
					out.write(buffer, 0, count);
					remaining -= count;
				}
			}
			// Restore owner permissions only. A transport cannot grant other users access.
			if ((mode & 0100) != 0 && !temp.toFile().setExecutable(true, true)) throw new IOException("chmod");
			Files.move(temp, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
		} finally {
			Files.deleteIfExists(temp);
		}
	}
}
