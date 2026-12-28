/*
 * Copyright (C) 2024 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.os.flagging;

import android.annotation.NonNull;
import android.annotation.SystemApi;

import java.io.File;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.StandardOpenOption;
import java.util.HashMap;
import java.util.Map;
import java.util.Objects;

/** Reads the package and flag maps and their boot values from Android's aconfig storage. */
public class AconfigPackage {
	private final Map<String, Boolean> flags = new HashMap<>();

	private AconfigPackage() {}

	public static @NonNull AconfigPackage load(@NonNull String packageName) {
		return load(new File("/metadata/aconfig"), packageName);
	}

	// Each map stores a bucket index followed by a contiguous sequence of nodes.
	// Scan the nodes once and keep only the requested package's flags.
	static AconfigPackage load(File root, String packageName) {
		Objects.requireNonNull(packageName);
		File maps = new File(root, "maps");
		File[] files = maps.listFiles((dir, name) -> name.endsWith(".package.map"));
		if (files != null) {
			for (File file : files) {
				try {
					Table packages = new Table(file, 0);
					ByteBuffer b = packages.bytes;
					for (int i = 0; i < packages.count; i++) {
						String name = string(b);
						int id = b.getInt();
						if (packages.version == 2) b.getLong(); // package fingerprint
						int start = b.getInt();
						b.getInt(); // next bucket node
						if (!packageName.equals(name)) continue;
						String container = packages.container;
						Table index = new Table(new File(maps, container + ".flag.map"), 1);
						Table values = new Table(new File(new File(root, "boot"), container + ".val"), 2);
						if (!index.container.equals(container) || !values.container.equals(container))
							throw new IOException("Mismatched aconfig containers");
						return readFlags(index, values, id, start);
					}
				} catch (IOException | IllegalArgumentException | java.nio.BufferUnderflowException invalid) {
					// Android skips corrupt or incomplete containers while indexing packages.
				}
			}
		}
		throw new AconfigStorageReadException(AconfigStorageReadException.ERROR_PACKAGE_NOT_FOUND,
		    "package " + packageName + " cannot be found on the device");
	}

	private static AconfigPackage readFlags(Table index, Table values, int packageId, int start) throws IOException {
		AconfigPackage result = new AconfigPackage();
		ByteBuffer b = index.bytes;
		for (int i = 0; i < index.count; i++) {
			int id = b.getInt();
			String name = string(b);
			int type = Short.toUnsignedInt(b.getShort());
			int offset = Short.toUnsignedInt(b.getShort());
			b.getInt(); // next bucket node
			if (id != packageId) continue;
			if (type > 2 || start < 0 || start >= values.count - offset)
				throw new IOException("Invalid aconfig flag index");
			result.flags.put(name, values.bytes.get(values.bytes.position() + start + offset) == 1);
		}
		return result;
	}

	private static String string(ByteBuffer b) throws IOException {
		int length = b.getInt();
		if (length < 0 || length > b.remaining() || length > 65535)
			throw new IOException("Invalid aconfig string");
		byte[] bytes = new byte[length];
		b.get(bytes);
		return new String(bytes, StandardCharsets.UTF_8);
	}

	private static final class Table {
		final ByteBuffer bytes;
		final String container;
		final int version;
		final int count;

		Table(File file, int type) throws IOException {
			try (FileChannel channel = FileChannel.open(file.toPath(), StandardOpenOption.READ)) {
				bytes = channel.map(FileChannel.MapMode.READ_ONLY, 0, channel.size()).order(ByteOrder.LITTLE_ENDIAN);
			}
			version = bytes.getInt();
			container = string(bytes);
			if ((version != 1 && version != 2) || !container.matches("[A-Za-z0-9._-]+")
			    || bytes.get() != type || bytes.getInt() != bytes.limit())
				throw new IOException("Invalid aconfig header");
			count = bytes.getInt();
			if (type != 2) bytes.getInt(); // bucket table offset
			int offset = bytes.getInt();
			if (count < 0 || offset < bytes.position() || offset > bytes.limit() - count)
				throw new IOException("Invalid aconfig data offset");
			bytes.position(offset);
		}
	}

	public boolean getBooleanFlagValue(@NonNull String flagName, boolean defaultValue) {
		return getBooleanFlagValueInternal(flagName, defaultValue);
	}

	/** @hide */
	@SystemApi
	public boolean getBooleanFlagValueInternal(@NonNull String flagName, boolean defaultValue) {
		return flags.getOrDefault(Objects.requireNonNull(flagName), defaultValue);
	}
}
