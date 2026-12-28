// SPDX-License-Identifier: GPL-3.0-only
package android.app.backup;

import java.io.FileDescriptor;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.Objects;

/** Android v1 key/value records, see art_standalone/libandroidfw/BackupData.cpp.
 * The descriptor is borrowed from the caller, just like BackupDataWriter's. */
public class BackupDataOutput {
	static final int DATA = 0x61746144;
	static final int MAX_KEY_BYTES = 64 * 1024;
	private static final byte[] PADDING = {(byte)0xbc, (byte)0xbc, (byte)0xbc};
	private final FileOutputStream out;
	private final long quota;
	private final int flags;
	private int padding;
	private int remaining;
	private String prefix = "";

	public BackupDataOutput(FileDescriptor fd) { this(fd, -1, 0); }

	public BackupDataOutput(FileDescriptor fd, long quota) { this(fd, quota, 0); }

	public BackupDataOutput(FileDescriptor fd, long quota, int transportFlags) {
		out = new FileOutputStream(Objects.requireNonNull(fd));
		this.quota = quota;
		flags = transportFlags;
		padding = initialPadding(fd);
	}

	// FileChannel owns a CloseGuard, while these streams borrow the caller's
	// descriptor for their entire lifetime. Query the shared offset directly.
	static int initialPadding(FileDescriptor fd) {
		try { return -(int)android.system.Os.lseek(fd, 0, android.system.OsConstants.SEEK_CUR) & 3; }
		catch (android.system.ErrnoException pipe) { return 0; }
	}

	public long getQuota() { return quota; }
	public int getTransportFlags() { return flags; }

	/** @hide */
	public void setKeyPrefix(String keyPrefix) { prefix = keyPrefix == null ? "" : keyPrefix; }

	void checkComplete() throws IOException {
		if (remaining != 0) throw new IOException("Incomplete backup entity");
	}

	public int writeEntityHeader(String key, int dataSize) throws IOException {
		checkComplete();
		Objects.requireNonNull(key);
		if (dataSize < -1) throw new IllegalArgumentException("dataSize");
		String name = prefix.isEmpty() ? key : prefix + ":" + key;
		byte[] bytes = name.getBytes(StandardCharsets.UTF_8);
		if (bytes.length == 0 || bytes.length > MAX_KEY_BYTES || name.indexOf(0) != -1 || name.charAt(0) >= 0xff00)
			throw new IllegalArgumentException("Invalid backup key");
		int tail = -(bytes.length + 1) & 3;
		ByteBuffer header = ByteBuffer.allocate(padding + 12 + bytes.length + 1 + tail).order(ByteOrder.LITTLE_ENDIAN);
		header.put(PADDING, 0, padding).putInt(DATA).putInt(bytes.length).putInt(dataSize);
		header.put(bytes).put((byte)0).put(PADDING, 0, tail);
		out.write(header.array());
		remaining = Math.max(dataSize, 0);
		// An entity may arrive in several writes. Only pad when another header follows.
		padding = -remaining & 3;
		return header.capacity();
	}

	public int writeEntityData(byte[] data, int size) throws IOException {
		if (size < 0 || size > data.length) throw new IndexOutOfBoundsException();
		if (size > remaining) throw new IOException("Backup entity exceeds declared size");
		out.write(data, 0, size);
		remaining -= size;
		return size;
	}
}
