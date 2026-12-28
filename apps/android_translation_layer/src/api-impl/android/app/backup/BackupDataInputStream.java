// SPDX-License-Identifier: GPL-3.0-only
package android.app.backup;

import java.io.IOException;
import java.io.InputStream;

public class BackupDataInputStream extends InputStream {
	private final BackupDataInput input;
	private final byte[] one = new byte[1];
	private final String key;
	private final int size;

	BackupDataInputStream(BackupDataInput input, String key) {
		this.input = input;
		this.key = key;
		this.size = input.getDataSize();
	}

	@Override public int read() throws IOException {
		return input.readEntityData(one, 0, 1) == 0 ? -1 : one[0] & 0xff;
	}

	// The bulk method returns zero at the end of this entity, per the SDK.
	@Override public int read(byte[] data, int offset, int size) throws IOException {
		return input.readEntityData(data, offset, size);
	}

	public String getKey() { return key; }
	public int size() { return size; }
}
