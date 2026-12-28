// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.content.ContentResolver;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.res.AssetFileDescriptor;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.provider.MediaStore;
import java.io.FileNotFoundException;
import junit.framework.TestCase;

public class RingtoneCatalogTest extends TestCase {
	private static final class Catalog extends ContentResolver {
		int queries;
		boolean deny;
		String cache;

		Catalog() { super(null); }
		@Override public String getType(Uri uri) { return uri.getPath().endsWith("/7") ? "audio/ogg" : "image/png"; }
		@Override public AssetFileDescriptor openAssetFileDescriptor(Uri uri, String mode) throws FileNotFoundException {
			cache = uri.toString();
			throw new FileNotFoundException();
		}
		@Override public Cursor query(Uri uri, String[] columns, String where, String[] args, String order) {
			queries++;
			boolean internal = uri.equals(MediaStore.Audio.Media.INTERNAL_CONTENT_URI);
			if (deny && internal) throw new SecurityException();
			MatrixCursor result = new MatrixCursor(columns);
			if (where == null) {
				if (uri.getLastPathSegment().equals("7")) result.addRow(new Object[]{7L, "Bell"});
			} else if (where.contains("is_ringtone")) {
				long id = internal ? 9 : 7;
				String title = internal ? "Chime" : "Bell";
				if (columns.length == 1) result.addRow(new Object[]{id});
				else result.addRow(new Object[]{id, title, title});
			}
			return result;
		}
	}

	private Catalog catalog;
	private Context context;
	@Override protected void setUp() {
		String lib = System.getProperty("atl.activity.native");
		if (lib != null) System.load(lib);
		catalog = new Catalog();
		context = new ContextWrapper(null) {
			@Override public ContentResolver getContentResolver() { return catalog; }
		};
	}

	public void testMergeFilterAndStableUris() {
		RingtoneManager manager = new RingtoneManager(context);
		Uri bell = MediaStore.Audio.Media.getContentUri("external", 7);
		Uri chime = MediaStore.Audio.Media.getContentUri("internal", 9);
		assertEquals(2, manager.getCursor().getCount());
		assertEquals(0, manager.getRingtonePosition(bell));
		assertEquals(1, manager.getRingtonePosition(chime));
		assertEquals(chime, manager.getRingtoneUri(1));
		assertNull(manager.getRingtoneUri(-1));
		assertNull(manager.getRingtoneUri(2));
		assertEquals(2, catalog.queries);
		assertEquals(chime, RingtoneManager.getValidRingtoneUri(context));
		manager.getCursor().close();
		catalog.deny = true;
		try (Cursor available = manager.getCursor()) {
			assertEquals(1, available.getCount());
		}
		assertEquals(bell, RingtoneManager.getValidRingtoneUri(context));
		RingtoneManager notifications = new RingtoneManager(context);
		notifications.setType(RingtoneManager.TYPE_NOTIFICATION);
		try (Cursor available = notifications.getCursor()) {
			assertEquals(0, available.getCount());
			assertFalse(notifications.hasHapticChannels(0));
		}
	}

	public void testMediaTitleAndPathFallback() {
		Ringtone ring = new Ringtone(context, false);
		ring.setUri(MediaStore.Audio.Media.getContentUri("external", 7));
		assertEquals("Bell", ring.getTitle(context));
		ring.setUri(Uri.parse("content://local/Custom%20Alert.ogg"));
		assertEquals("Custom Alert.ogg", ring.getTitle(context));
		assertEquals(1, catalog.queries);
	}

	public void testMissingCacheAndWritePermission() throws Exception {
		Uri uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
		assertNull(RingtoneManager.openDefaultRingtoneUri(context, uri));
		assertEquals("content://settings/system/notification_sound_cache", catalog.cache);
		RingtoneManager.setActualDefaultRingtoneUri(context, 1, MediaStore.Audio.Media.getContentUri("external", 8));
		try {
			RingtoneManager.setActualDefaultRingtoneUri(context, 1, MediaStore.Audio.Media.getContentUri("external", 7));
			fail();
		} catch (SecurityException expected) {}
		try { RingtoneManager.setActualDefaultRingtoneUri(context, 1, null); fail(); }
		catch (SecurityException expected) {}
	}
}
