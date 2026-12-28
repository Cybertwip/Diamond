package android.graphics;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Base64;
import junit.framework.TestCase;

/* a GIF of 4x4 pixels, three images: all red (100 ms), a blue 2x2 square at 1,1 (200 ms), all green (300 ms) */
public class MovieTest extends TestCase {
	private static final String GIF = "R0lGODlhBAAEAIEAAP8AAAAA/wD/AAAAACH/C05FVFNDQVBFMi4wAwEAAAAh+QQECgAAACwAAAAABAAEAAAICQABCBxIsCCAgAAh+QQEFAAAACwBAAEAAgACAIH/AAAAAP8A/wAAAAAIBgADCAwQEAAh+QQEHgAAACwAAAAABAAEAIH/AAAAAP8A/wAAAAAICQAFCBxIsKCAgAA7";

	private static Movie movie() {
		byte[] data = Base64.getDecoder().decode(GIF);
		return Movie.decodeByteArray(data, 0, data.length);
	}

	private static int[] pixels(Movie movie) throws Exception {
		Method compose = Movie.class.getDeclaredMethod("compose");
		compose.setAccessible(true);
		compose.invoke(movie);
		Field canvas = Movie.class.getDeclaredField("mCanvas");
		canvas.setAccessible(true);
		return (int[])canvas.get(movie);
	}

	public void testAnimatedPostProcessorRunsOnce() throws Exception {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		int[] calls = {0};
		android.graphics.drawable.Drawable drawable = ImageDecoder.decodeDrawable(
				ImageDecoder.createSource(Base64.getDecoder().decode(GIF)), (decoder, info, source) ->
					decoder.setPostProcessor(canvas -> {
						calls[0]++;
						canvas.drawColor(Color.BLUE);
						return PixelFormat.OPAQUE;
					}));
		drawable.setBounds(0, 0, 4, 4);
		Bitmap buffer = Bitmap.createBitmap(4, 4, Bitmap.Config.ARGB_8888);
		Canvas canvas = new Canvas(buffer);
		drawable.draw(canvas);
		drawable.draw(canvas);
		assertEquals(1, calls[0]);
		assertEquals(Color.BLUE, buffer.getPixel(1, 1));
	}

	public void testAnimatedDrawablePlayback() throws Exception {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		byte[] bytes = Base64.getDecoder().decode(GIF);
		ImageDecoder[] used = new ImageDecoder[1];
		android.graphics.drawable.AnimatedImageDrawable drawable =
				(android.graphics.drawable.AnimatedImageDrawable)ImageDecoder.decodeDrawable(
				ImageDecoder.createSource(bytes), (decoder, info, source) -> {
					assertTrue(info.isAnimated());
					assertEquals("image/gif", info.getMimeType());
					decoder.setTargetSize(8, 8);
					decoder.setCrop(new Rect(2, 2, 6, 6));
					used[0] = decoder;
				});
		assertEquals(4, drawable.getIntrinsicHeight());
		assertEquals(4, drawable.getIntrinsicWidth());
		assertEquals(-1, drawable.getRepeatCount());
		try { used[0].setTargetSize(32, 32); fail(); } catch (IllegalStateException expected) {}
		drawable.setBounds(0, 0, 4, 4);
		final Runnable[] tick = {null};
		android.graphics.drawable.Drawable.Callback clock = new android.graphics.drawable.Drawable.Callback() {
			public void invalidateDrawable(android.graphics.drawable.Drawable d) {}
			public void scheduleDrawable(android.graphics.drawable.Drawable d, Runnable job, long when) { tick[0] = job; }
			public void unscheduleDrawable(android.graphics.drawable.Drawable d, Runnable job) { tick[0] = null; }
		};
		drawable.setCallback(clock);
		drawable.setRepeatCount(0);
		drawable.start();
		Bitmap buffer = Bitmap.createBitmap(4, 4, Bitmap.Config.ARGB_8888);
		Canvas canvas = new Canvas(buffer);
		for (int color : new int[]{Color.RED, Color.BLUE, Color.GREEN}) {
			assertTrue(drawable.isRunning());
			drawable.draw(canvas);
			assertEquals(color, buffer.getPixel(2, 2));
			assertNotNull(tick[0]);
			tick[0].run();
		}
		assertFalse(drawable.isRunning());
		assertNull(tick[0]);
	}

	public void testSizeAndDuration() {
		Movie m = movie();
		assertNotNull(m);
		assertEquals(4, m.width());
		assertEquals(4, m.height());
		assertEquals(600, m.duration());
		assertFalse(m.isOpaque());
	}

	public void testNotAGif() {
		byte[] png = {(byte)0x89, 'P', 'N', 'G', 13, 10, 26, 10, 0, 0, 0, 0};
		assertNull(Movie.decodeByteArray(png, 0, png.length));
	}

	public void testSetTime() {
		Movie m = movie();
		/* the time 0 is the time the movie starts at: no change */
		assertFalse(m.setTime(0));
		assertTrue(m.setTime(150)); /* in the second image */
		assertTrue(m.setTime(1000)); /* after the end: the duration, the last image */
		assertFalse(m.setTime(600));
	}

	public void testFrames() throws Exception {
		Movie m = movie();
		m.setTime(50);
		int red = 0xFFFF0000, blue = 0xFF0000FF, green = 0xFF00FF00;
		int[] p = pixels(m);
		assertEquals(red, p[0]);
		assertEquals(red, p[5]);
		/* the second image is drawn over the first: the square is blue, the rest stays red */
		m.setTime(250);
		p = pixels(m);
		assertEquals(red, p[0]);
		assertEquals(blue, p[1 * 4 + 1]);
		assertEquals(blue, p[2 * 4 + 2]);
		assertEquals(red, p[3 * 4 + 3]);
		m.setTime(500);
		p = pixels(m);
		assertEquals(green, p[0]);
		assertEquals(green, p[1 * 4 + 1]);
		/* the repeat starts at the first image again */
		m.setTime(10);
		p = pixels(m);
		assertEquals(red, p[1 * 4 + 1]);
	}
}
