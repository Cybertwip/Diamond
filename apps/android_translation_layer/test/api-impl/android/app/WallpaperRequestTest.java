// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.graphics.Bitmap;
import android.graphics.Rect;
import android.graphics.drawable.BitmapDrawable;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import java.io.ByteArrayInputStream;
import junit.framework.TestCase;

public class WallpaperRequestTest extends TestCase {
	private static final class Portal implements WallpaperManager.Portal {
		byte[] png;
		Runnable accept;
		int flags;
		boolean allowed = true;

		public boolean supported() { return allowed; }
		public boolean offer(byte[] bytes, int which, Runnable approved) {
			png = bytes;
			flags = which;
			accept = approved;
			return true;
		}
	}

	private Portal portal;
	private WallpaperManager manager;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		portal = new Portal();
		manager = new WallpaperManager(null, portal);
	}

	public void testReadbackRequiresAcceptanceAndOwnsPixels() throws Exception {
		Bitmap b = Bitmap.createBitmap(12, 16, Bitmap.Config.ARGB_8888);
		b.eraseColor(0xff1070b0);
		int id = manager.setBitmap(b, new Rect(1, 2, 9, 13), false, WallpaperManager.FLAG_SYSTEM);
		b.recycle();
		assertTrue(id > 0);
		assertEquals(-1, manager.getWallpaperId(WallpaperManager.FLAG_SYSTEM));
		assertNull(manager.peekDrawable());
		portal.accept.run();
		assertEquals(id, manager.getWallpaperId(WallpaperManager.FLAG_SYSTEM));
		assertEquals(-1, manager.getWallpaperId(WallpaperManager.FLAG_LOCK));
		assertEquals(WallpaperManager.FLAG_SYSTEM, portal.flags);
		Bitmap stored = ((BitmapDrawable)manager.peekDrawable()).getBitmap();
		assertEquals(8, stored.getWidth());
		assertEquals(11, stored.getHeight());
		assertEquals(0xff1070b0, stored.getPixel(2, 2));
		manager.forgetLoadedWallpaper();
		try (ParcelFileDescriptor file = manager.getWallpaperFile(WallpaperManager.FLAG_SYSTEM)) {
			assertNotNull(file);
			assertEquals(portal.png.length, file.getStatSize());
		}
		int other = manager.setStream(new ByteArrayInputStream(portal.png), null, false, WallpaperManager.FLAG_LOCK);
		assertTrue(other > id);
		assertEquals(-1, manager.getWallpaperId(WallpaperManager.FLAG_LOCK));
		portal.accept.run();
		assertEquals(other, manager.getWallpaperId(WallpaperManager.FLAG_LOCK));
		assertEquals(id, manager.getWallpaperId(WallpaperManager.FLAG_SYSTEM));
	}

	public void testUnsupportedPortalAndInvalidInputs() throws Exception {
		portal.allowed = false;
		Bitmap b = Bitmap.createBitmap(4, 4, Bitmap.Config.ARGB_8888);
		assertEquals(0, manager.setBitmap(b, null, false));
		assertNull(portal.accept);
		try { manager.setBitmap(b, new Rect(0, 1, 5, 3), false); fail(); }
		catch (IllegalArgumentException expected) {}
		try { manager.getWallpaperColors(3); fail(); }
		catch (IllegalArgumentException expected) {}
		try { manager.getCropAndSetWallpaperIntent(Uri.parse("file:///tmp/image.png")); fail(); }
		catch (IllegalArgumentException expected) {}
		assertEquals(WallpaperManager.ACTION_CROP_AND_SET_WALLPAPER,
		    manager.getCropAndSetWallpaperIntent(Uri.parse("content://wall/image")).getAction());
		b.recycle();
	}
}
