// SPDX-License-Identifier: GPL-3.0-only
package android.provider;

import android.content.ContentResolver;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.CancellationSignal;
import android.os.OperationCanceledException;
import android.provider.MediaStore.Images;
import android.provider.MediaStore.Video;
import android.util.Size;
import junit.framework.TestCase;

public class MediaThumbnailTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	public void testMiniThumbnailQueryUsesImageIdAndKind() {
		String[] wanted = {"_id"};
		MatrixCursor result = new MatrixCursor(wanted);
		ContentResolver resolver = new ContentResolver(null) {
			@Override public Cursor query(Uri uri, String[] columns, String where, String[] args, String order) {
				assertEquals(Images.Thumbnails.EXTERNAL_CONTENT_URI, uri);
				assertSame(wanted, columns);
				assertEquals("image_id = 4294967300 AND kind = 1", where);
				assertNull(args);
				assertNull(order);
				return result;
			}
		};
		try (Cursor cursor = Images.Thumbnails.queryMiniThumbnail(resolver, 4294967300L,
		        Images.Thumbnails.MINI_KIND, wanted)) {
			assertSame(result, cursor);
		}
	}

	public void testImageCancellationReachesAllPendingSizesOnly() {
		ContentResolver resolver = new ContentResolver(null) {
			CancellationSignal first;
			@Override public Bitmap loadThumbnail(Uri uri, Size size, CancellationSignal signal) {
				assertEquals(Uri.parse("content://media/external/images/media/42"), uri);
				if (first == null) {
					first = signal;
					assertEquals(new Size(512, 384), size);
					Images.Thumbnails.getThumbnail(this, 42, Images.Thumbnails.MICRO_KIND, null);
					signal.throwIfCanceled();
				} else {
					assertNotSame(first, signal);
					assertEquals(new Size(96, 96), size);
					Video.Thumbnails.cancelThumbnailRequest(this, 42);
					Images.Thumbnails.cancelThumbnailRequest(this, 43);
					assertFalse(first.isCanceled());
					assertFalse(signal.isCanceled());
					Images.Thumbnails.cancelThumbnailRequest(this, 42);
					assertTrue(first.isCanceled());
					assertTrue(signal.isCanceled());
				}
				return null;
			}
		};
		try {
			Images.Thumbnails.getThumbnail(resolver, 42, Images.Thumbnails.MINI_KIND, null);
			fail();
		} catch (OperationCanceledException expected) {}
	}

	public void testVideoCancellationAndCompletedRequestCleanup() {
		CancellationSignal[] seen = new CancellationSignal[2];
		ContentResolver resolver = new ContentResolver(null) {
			@Override public Bitmap loadThumbnail(Uri uri, Size size, CancellationSignal signal) {
				assertEquals(Uri.parse("content://media/external/video/media/42"), uri);
				assertFalse(signal.isCanceled());
				if (seen[0] == null) {
					seen[0] = signal;
					Video.Thumbnails.cancelThumbnailRequest(this, 42);
					assertTrue(signal.isCanceled());
				} else {
					seen[1] = signal;
				}
				return null;
			}
		};
		Video.Thumbnails.getThumbnail(resolver, 42, Video.Thumbnails.MINI_KIND, null);
		Video.Thumbnails.getThumbnail(resolver, 42, 7, Video.Thumbnails.MINI_KIND, null);
		Video.Thumbnails.cancelThumbnailRequest(resolver, 42, 7);
		assertFalse(seen[1].isCanceled());
	}
}
