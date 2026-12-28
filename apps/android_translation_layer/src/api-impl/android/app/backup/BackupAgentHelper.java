// SPDX-License-Identifier: GPL-3.0-only
package android.app.backup;

import android.os.ParcelFileDescriptor;
import java.io.EOFException;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.Objects;
import java.util.TreeMap;

/** Dispatch only the helpers registered by this app. Android stores a seekable
 * Hlp1 state chunk per helper alongside a separate key/value data stream.
 * See frameworks/base/core/jni/android_backup_BackupHelperDispatcher.cpp. */
public class BackupAgentHelper extends BackupAgent {
	private static final int VERSION = 0x01706c48;
	private final TreeMap<String, BackupHelper> helpers = new TreeMap<>();

	public void addHelper(String prefix, BackupHelper helper) {
		if (prefix.isEmpty() || prefix.indexOf(':') >= 0 || prefix.indexOf(0) >= 0 ||
		    prefix.getBytes(StandardCharsets.UTF_8).length > BackupDataOutput.MAX_KEY_BYTES)
			throw new IllegalArgumentException("Invalid helper prefix");
		helpers.put(prefix, Objects.requireNonNull(helper));
	}

	private static void readFully(FileChannel channel, ByteBuffer bytes) throws IOException {
		while (bytes.hasRemaining()) if (channel.read(bytes) < 0) throw new EOFException();
		bytes.flip();
	}

	@Override public void onBackup(ParcelFileDescriptor oldState, BackupDataOutput data,
	                               ParcelFileDescriptor newState) throws IOException {
		TreeMap<String, BackupHelper> pending = new TreeMap<>(helpers);
		if (oldState != null) {
			try (FileChannel in = new FileInputStream(oldState.getFileDescriptor()).getChannel()) {
				ByteBuffer header = ByteBuffer.allocate(16).order(ByteOrder.LITTLE_ENDIAN);
				while (!pending.isEmpty() && in.size() - in.position() >= 16) {
					long start = in.position();
					header.clear();
					readFully(in, header);
					int length = header.getInt(), version = header.getInt();
					int size = header.getInt(), nameLength = header.getInt();
					// On stale or corrupt state, take a full snapshot of the remaining helpers.
					if (length < 16 || size < 0 || (long)length + size > in.size() - start) break;
					if (version == VERSION && nameLength > 0 && nameLength <= BackupDataOutput.MAX_KEY_BYTES
					    && nameLength <= length - 16) {
						ByteBuffer name = ByteBuffer.allocate(nameLength);
						readFully(in, name);
						String prefix = StandardCharsets.UTF_8.decode(name).toString();
						BackupHelper helper = pending.remove(prefix);
						if (helper != null) {
							in.position(start + length);
							dispatch(prefix, helper, size == 0 ? null : oldState, data, newState);
						}
					}
					// A helper may consume only part of its old state.
					in.position(start + length + size);
				}
			}
		}
		for (Map.Entry<String, BackupHelper> entry : pending.entrySet())
			dispatch(entry.getKey(), entry.getValue(), null, data, newState);
	}

	private static void dispatch(String prefix, BackupHelper helper, ParcelFileDescriptor previous,
	                             BackupDataOutput data, ParcelFileDescriptor state) throws IOException {
		try (FileChannel out = new FileOutputStream(state.getFileDescriptor()).getChannel()) {
			byte[] name = prefix.getBytes(StandardCharsets.UTF_8);
			int length = 16 + ((name.length + 3) & ~3);
			long start = out.position();
			out.position(start + length);
			try {
				if (data != null) {
					data.setKeyPrefix(prefix);
					helper.performBackup(previous, data, state);
					data.checkComplete();
				} else {
					helper.writeNewStateDescription(state);
				}
			} catch (UncheckedIOException e) {
				throw e.getCause();
			} finally {
				if (data != null) data.setKeyPrefix(null);
			}
			long end = out.position();
			long size = end - start - length;
			if (size < 0 || size > Integer.MAX_VALUE) throw new IOException("Invalid helper state size");
			ByteBuffer header = ByteBuffer.allocate(length).order(ByteOrder.LITTLE_ENDIAN);
			header.putInt(length).putInt(VERSION).putInt((int)size).putInt(name.length).put(name);
			header.rewind();
			out.position(start);
			while (header.hasRemaining()) out.write(header);
			out.position(end);
		}
	}

	@Override public void onRestore(BackupDataInput data, int appVersionCode,
	                                ParcelFileDescriptor newState) throws IOException {
		while (data.readNextHeader()) {
			String fullKey = data.getKey();
			int colon = fullKey.indexOf(':');
			BackupHelper helper = colon > 0 ? helpers.get(fullKey.substring(0, colon)) : null;
			if (helper != null) {
				try {
					helper.restoreEntity(new BackupDataInputStream(data, fullKey.substring(colon + 1)));
				} catch (UncheckedIOException e) {
					throw e.getCause();
				}
			}
			data.skipEntityData();
		}
		for (Map.Entry<String, BackupHelper> entry : helpers.entrySet())
			dispatch(entry.getKey(), entry.getValue(), null, null, newState);
	}
}
