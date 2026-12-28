// SPDX-License-Identifier: GPL-3.0-only
package com.android.server.am;

import android.content.ContentValues;
import android.content.res.AssetFileDescriptor;
import android.net.Uri;
import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.InputStream;
import junit.framework.TestCase;

public class DumpHeapProviderTest extends TestCase {
	public void testReadOnlyJavaHeap() throws Exception {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		DumpHeapProvider provider = new DumpHeapProvider();
		Uri uri = Uri.parse("content://com.android.server.heapdump/java");
		File file = File.createTempFile("heap", ".bin");
		synchronized (DumpHeapProvider.sLock) {
			File prior = DumpHeapProvider.sHeapDumpJavaFile;
			DumpHeapProvider.sHeapDumpJavaFile = file;
			try {
				try (FileOutputStream output = new FileOutputStream(file)) {
					output.write(42);
				}
				assertEquals("application/octet-stream", provider.getType(uri));
				assertNull(provider.query(uri, null, null, null, null));
				assertNull(provider.insert(uri, new ContentValues()));
				assertEquals(0, provider.update(uri, new ContentValues(), null, null));
				assertEquals(0, provider.delete(uri, null, null));
				try (AssetFileDescriptor descriptor = provider.openAssetFile(uri, "r");
				     InputStream input = descriptor.createInputStream()) {
					assertEquals(0L, descriptor.getStartOffset());
					assertEquals(AssetFileDescriptor.UNKNOWN_LENGTH, descriptor.getDeclaredLength());
					assertEquals(42, input.read());
					assertEquals(-1, input.read());
				}
				try {
					provider.openAssetFile(Uri.withAppendedPath(uri, "child"), "r");
					fail();
				} catch (FileNotFoundException expected) {}
				try {
					provider.openAssetFile(uri, "w");
					fail();
				} catch (FileNotFoundException expected) {}
			} finally {
				DumpHeapProvider.sHeapDumpJavaFile = prior;
				file.delete();
			}
		}
	}
}
