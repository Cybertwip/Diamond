// SPDX-License-Identifier: GPL-3.0-only
package android.graphics;

import junit.framework.TestCase;

public class CanvasBoundsTest extends TestCase {
	private Bitmap target;
	private Canvas canvas;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		target = Bitmap.createBitmap(64, 48, Bitmap.Config.ARGB_8888);
		canvas = new Canvas(target);
	}

	public void testBitmapViewportAndRebinding() {
		assertEquals(new Rect(0, 0, 64, 48), canvas.getClipBounds());
		assertTrue(canvas.quickReject(64, 0, 80, 10, Canvas.EdgeType.BW));
		assertFalse(canvas.quickReject(new RectF(-1, -2, 1, 3)));
		assertTrue(canvas.quickReject(new RectF(2, 48, 9, 50), Canvas.EdgeType.AA));
		canvas.setBitmap(Bitmap.createBitmap(80, 64, Bitmap.Config.ARGB_8888));
		assertFalse(canvas.quickReject(64, 0, 80, 10));
		canvas.setBitmap(null);
		assertFalse(canvas.getClipBounds(null));
	}

	public void testClipFollowsSavesAndTransforms() {
		int count = canvas.save();
		canvas.translate(8, 6);
		assertTrue(canvas.clipRect(0, 0, 24, 20));
		canvas.scale(2, 2);
		assertEquals(new Rect(0, 0, 12, 10), canvas.getClipBounds());
		assertTrue(canvas.quickReject(13, 2, 16, 4));
		assertFalse(canvas.quickReject(11, 9, 13, 12));
		canvas.save();
		assertFalse(canvas.clipRect(-10, -10, -5, -5));
		assertTrue(canvas.quickReject(2, 2, 4, 4));
		assertTrue(canvas.getClipBounds().isEmpty());
		canvas.restore();
		assertFalse(canvas.quickReject(2, 2, 4, 4));
		canvas.restoreToCount(count);
		assertEquals(new Rect(0, 0, 64, 48), canvas.getClipBounds());
	}

	public void testPathAndInverse() {
		Path path = new Path();
		path.addRect(80, 0, 96, 40, Path.Direction.CW);
		assertTrue(canvas.quickReject(path));
		path.toggleInverseFillType();
		assertFalse(canvas.quickReject(path, Canvas.EdgeType.AA));
		assertTrue(canvas.clipPath(path));
		assertFalse(canvas.quickReject(5, 5, 10, 10));
		path.toggleInverseFillType();
		assertFalse(canvas.clipPath(path));
	}

	public void testFractionalEdgesAndRotatedBounds() {
		assertTrue(canvas.clipRect(8.25f, 8, 21.1f, 32));
		assertFalse(canvas.quickReject(21.2f, 9, 21.7f, 11));
		assertTrue(canvas.quickReject(22, 8, 24, 12));
		canvas.translate(20, 8);
		canvas.rotate(90);
		assertFalse(canvas.quickReject(1, 1, 5, 5));
		assertTrue(canvas.quickReject(1, 22, 5, 32));
	}

	public void testPerspectiveDoesNotDiscardPotentiallyVisiblePixels() {
		Matrix matrix = new Matrix();
		matrix.setValues(new float[] {1, 0, 0, 0, 1, 0, -0.01f, 0, 1});
		canvas.save();
		canvas.concat(matrix);
		assertFalse(canvas.quickReject(90, 0, 110, 10));
		canvas.restore();
		assertTrue(canvas.quickReject(90, 0, 110, 10));
	}

	public void testOnlyDrawingChangesBitmapGeneration() {
		int before = target.getGenerationId();
		canvas.save();
		canvas.clipRect(1, 2, 3, 4);
		canvas.translate(1, 1);
		canvas.getClipBounds();
		canvas.getMatrix();
		canvas.quickReject(1, 2, 3, 4);
		canvas.restore();
		assertEquals(before, target.getGenerationId());
		canvas.drawColor(Color.RED);
		assertTrue(before != target.getGenerationId());
		assertEquals(Color.RED, target.getPixel(3, 3));
	}

	public void testPlainAndCompositedRectangles() {
		class CountingPaint extends Paint {
			int styleReads;
			@Override public Style getStyle() {
				styleReads++;
				return super.getStyle();
			}
		}
		CountingPaint paint = new CountingPaint();
		paint.setColor(Color.RED);
		canvas.drawRect(0, 0, 32, 32, paint);
		assertEquals(1, paint.styleReads);

		paint.setBlendMode(BlendMode.CLEAR);
		canvas.drawRect(0, 0, 16, 16, paint);
		paint.setColor(Color.BLUE);
		paint.setBlendMode(BlendMode.DST);
		canvas.drawRect(0, 0, 32, 32, paint);
		paint.setBlendMode(null);
		canvas.drawRect(0, 0, 8, 8, paint);
		assertEquals(Color.BLUE, target.getPixel(4, 4));
		assertEquals(Color.TRANSPARENT, target.getPixel(12, 12));
		assertEquals(Color.RED, target.getPixel(24, 24));
	}
}
