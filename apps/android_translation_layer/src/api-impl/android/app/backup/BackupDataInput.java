// SPDX-License-Identifier: GPL-3.0-only
package android.app.backup;

import java.io.DataInputStream;
import java.io.EOFException;
import java.io.FileDescriptor;
import java.io.FileInputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.Objects;

/** Reader for Android's little-endian key/value stream. A pipe is valid input. */
public class BackupDataInput {
	private final DataInputStream in;
	private int padding, remaining, size;
	private String key;
	private final byte[] header = new byte[12];
	private byte[] discard;

	public BackupDataInput(FileDescriptor fd) {
		FileInputStream file = new FileInputStream(Objects.requireNonNull(fd));
		in = new DataInputStream(file);
		padding = BackupDataOutput.initialPadding(fd);
	}

	public boolean readNextHeader() throws IOException {
		if (remaining > 0) skipEntityData();
		key = null;
		// There may be no trailing padding at EOF.
		int first = in.read();
		if (first < 0) return false;
		if (padding > 0) {
			in.readFully(header, 0, padding - 1);
			padding = 0;
			first = in.read();
			if (first < 0) return false;
		}
		header[0] = (byte)first;
		in.readFully(header, 1, header.length - 1);
		ByteBuffer fields = ByteBuffer.wrap(header).order(ByteOrder.LITTLE_ENDIAN);
		if (fields.getInt() != BackupDataOutput.DATA) throw new IOException("Invalid entity header");
		int length = fields.getInt();
		size = fields.getInt();
		if (length <= 0 || length > BackupDataOutput.MAX_KEY_BYTES || size < -1)
			throw new IOException("Invalid entity length");
		byte[] name = new byte[length];
		in.readFully(name);
		if (in.readUnsignedByte() != 0) throw new IOException("Unterminated entity key");
		in.readFully(header, 0, -(length + 1) & 3);
		String decoded = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(name)).toString();
		if (decoded.indexOf(0) != -1) throw new IOException("Invalid entity key");
		key = decoded;
		remaining = Math.max(size, 0);
		padding = -remaining & 3;
		return true;
	}

	private void checkHeader() {
		if (key == null) throw new IllegalStateException("Entity header not read");
	}

	public String getKey() { checkHeader(); return key; }
	public int getDataSize() { checkHeader(); return size; }

	public int readEntityData(byte[] data, int offset, int size) throws IOException {
		checkHeader();
		if (offset < 0 || size < 0 || offset > data.length - size) throw new IndexOutOfBoundsException();
		if (size == 0 || remaining == 0) return 0;
		int count = in.read(data, offset, Math.min(remaining, size));
		if (count == -1) throw new EOFException();
		remaining -= count;
		return count;
	}

	public void skipEntityData() throws IOException {
		checkHeader();
		if (remaining > 0 && discard == null) discard = new byte[8192];
		while (remaining > 0) readEntityData(discard, 0, discard.length);
	}
}
