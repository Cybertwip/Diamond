// SPDX-License-Identifier: GPL-3.0-only
package com.android.internal.content.storage;

import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.Looper;
import android.provider.DocumentsContract;
import android.provider.DocumentsContract.Document;
import android.provider.DocumentsProvider;
import java.io.File;
import java.io.FileNotFoundException;
import java.nio.file.FileVisitResult;
import java.nio.file.Files;
import junit.framework.TestCase;

public class FileSystemProviderTest extends TestCase {
	private static final String[] COLUMNS = { Document.COLUMN_DOCUMENT_ID, Document.COLUMN_FLAGS };
	private FileSystemProvider provider;
	private File root, subdir, first, second;

	private static class LocalFiles extends FileSystemProvider {
		@Override protected File getFileForDocId(String id, boolean visible) { return new File(id); }
		@Override protected String getDocIdForFile(File file) { return file.getAbsolutePath(); }
		@Override protected Uri buildNotificationUri(String id) { return Uri.fromFile(new File(id)); }
		@Override public Cursor queryRoots(String[] projection) { return new MatrixCursor(projection); }
	}

	@Override protected void setUp() throws Exception {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		provider = new LocalFiles();
		root = Files.createTempDirectory("documents").toFile();
		subdir = new File(root, "child");
		assertTrue(subdir.mkdir());
		first = new File(root, "one");
		second = new File(subdir, "two");
		Files.write(first.toPath(), new byte[]{1, 2});
		Files.write(second.toPath(), new byte[]{3});
	}

	@Override protected void tearDown() {
		second.delete();
		first.delete();
		subdir.delete();
		root.delete();
	}

	public void testProjectionAndDocumentCallbacks() throws Exception {
		try {
			provider.onCreate();
			fail();
		} catch (UnsupportedOperationException expected) {}
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		else if (Looper.myLooper() == null) Looper.prepare();
		provider.onCreate(COLUMNS);
		String id = first.getAbsolutePath();
		provider.onDocIdChanged(id);
		provider.onDocIdDeleted(id, false);
		provider.onDocIdDeleted(id, true);
		try (Cursor document = provider.queryDocument(id, null)) {
			assertTrue(document.moveToFirst());
			assertEquals(id, document.getString(0));
			assertEquals(0, document.getInt(1) & Document.FLAG_SUPPORTS_METADATA);
		}
		assertEquals(2, first.length());
	}

	public void testDirectoryVisibilityAndMetadata() throws Exception {
		String id = root.getAbsolutePath();
		assertFalse(provider.shouldHideDocument(id));
		assertFalse(provider.shouldHideDocument(first));
		assertFalse(provider.shouldBlockDirectoryFromTree(id));
		assertTrue(provider.typeSupportsMetadata(Document.MIME_TYPE_DIR));
		assertFalse(provider.typeSupportsMetadata("image/jpeg"));
		try (Cursor document = provider.queryDocument(id, COLUMNS)) {
			assertTrue(document.moveToFirst());
			int flags = document.getInt(1);
			assertEquals(0, flags & Document.FLAG_DIR_BLOCKS_OPEN_DOCUMENT_TREE);
			assertTrue((flags & Document.FLAG_SUPPORTS_METADATA) != 0);
		}
		Bundle metadata = provider.getDocumentMetadata(id);
		assertEquals(2L, metadata.getLong(DocumentsContract.METADATA_TREE_COUNT));
		assertEquals(3L, metadata.getLong(DocumentsContract.METADATA_TREE_SIZE));
		assertNull(provider.getDocumentMetadata(first.getAbsolutePath()));
		try {
			provider.getDocumentMetadata(new File(root, "missing").getAbsolutePath());
			fail();
		} catch (FileNotFoundException expected) {}
	}

	public void testDirectoryMetadataSkipsInaccessibleEntries() throws Exception {
		FileSystemProvider.TreeMetadata visitor = new FileSystemProvider.TreeMetadata();
		assertEquals(FileVisitResult.CONTINUE,
		        visitor.visitFileFailed(first.toPath(), new FileNotFoundException(first.getPath())));
		Files.walkFileTree(subdir.toPath(), visitor);
		assertEquals(1L, visitor.count);
		assertEquals(1L, visitor.size);
	}

	public void testProviderWithoutTrashLeavesFileAlone() throws Exception {
		DocumentsProvider documents = provider;
		String id = first.getAbsolutePath();
		try (Cursor document = documents.queryDocument(id, COLUMNS)) {
			assertTrue(document.moveToFirst());
			assertEquals(0, document.getInt(1) & Document.FLAG_SUPPORTS_TRASH);
		}
		try {
			documents.trashDocument(id);
			fail();
		} catch (UnsupportedOperationException expected) {}
		try {
			documents.queryTrashDocuments(COLUMNS);
			fail();
		} catch (UnsupportedOperationException expected) {}
		try {
			documents.restoreDocumentFromTrash(id, root.getAbsolutePath());
			fail();
		} catch (UnsupportedOperationException expected) {}
		assertEquals(2L, first.length());
	}
}
