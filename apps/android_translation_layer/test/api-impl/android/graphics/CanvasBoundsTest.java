// SPDX-License-Identifier: GPL-3.0-only
package android.graphics;

import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.VectorDrawable;
import android.graphics.text.MeasuredText;
import android.util.Property;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import junit.framework.TestCase;

public class CanvasBoundsTest extends TestCase {
	public void testWebpIconLayer() {
		Bitmap icon = Bitmap.createBitmap(12, 8, Bitmap.Config.ARGB_8888);
		icon.eraseColor(0xff12ab34);
		java.io.ByteArrayOutputStream output = new java.io.ByteArrayOutputStream();
		assertTrue(icon.compress(Bitmap.CompressFormat.WEBP_LOSSLESS, 100, output));
		byte[] bytes = output.toByteArray();
		BitmapFactory.Options options = new BitmapFactory.Options();
		options.inSampleSize = 3;
		options.inJustDecodeBounds = true;
		assertNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.length, options));
		assertEquals(12, options.outWidth);
		assertEquals(8, options.outHeight);
		options.inJustDecodeBounds = false;
		Bitmap decoded = BitmapFactory.decodeByteArray(bytes, 0, bytes.length, options);
		assertNotNull(decoded);
		assertEquals(6, decoded.getWidth());
		assertEquals(4, decoded.getHeight());
		assertEquals(0xff12ab34, decoded.getPixel(1, 1));
		assertNull(BitmapFactory.decodeByteArray(bytes, 0, 12));
	}

	private Bitmap target;
	private Canvas canvas;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		target = Bitmap.createBitmap(64, 48, Bitmap.Config.ARGB_8888);
		canvas = new Canvas(target);
	}

	public void testRendererCleanupAndHints() {
		HardwareRenderer.setContextPriority(0x3102); // EGL_CONTEXT_PRIORITY_MEDIUM_IMG
		HardwareRenderer renderer = new HardwareRenderer();
		renderer.setName("fixture");
		RenderNode child = new RenderNode("child");
		RenderNode parent = new RenderNode("parent");
		long base = parent.computeApproximateMemoryUsage();
		assertTrue(base > 0);
		child.beginRecording(16, 16).drawColor(Color.RED);
		child.endRecording();
		RecordingCanvas target = parent.beginRecording(16, 16);
		target.drawRenderNode(child);
		target.drawRenderNode(child);
		parent.endRecording();
		renderer.setContentRoot(parent);
		assertTrue(parent.hasDisplayList());
		assertTrue(parent.computeApproximateMemoryUsage() > base);
		assertTrue(parent.computeApproximateMemoryAllocated() >= parent.computeApproximateMemoryUsage());
		int[] commits = {0};
		HardwareRenderer.FrameRenderRequest frame = renderer.createRenderRequest();
		assertSame(frame, frame.setVsyncTime(12345678L));
		frame.setFrameCommitCallback(Runnable::run, () -> commits[0]++);
		renderer.notifyFramePending();
		assertEquals(0, commits[0]);
		assertEquals(HardwareRenderer.SYNC_FRAME_DROPPED | HardwareRenderer.SYNC_LOST_SURFACE_REWARD_IF_FOUND,
				frame.syncAndDraw());
		assertEquals(1, commits[0]);
		assertTrue(renderer.toString().contains("fixture"));
		assertTrue(renderer.toString().contains("12345678"));
		renderer.clearContent();
		assertFalse(parent.hasDisplayList());
		assertFalse(child.hasDisplayList());
		assertEquals(base, parent.computeApproximateMemoryUsage());
		assertTrue(parent.computeApproximateMemoryAllocated() > base);
		child.beginRecording(4, 4);
		child.endRecording();
		renderer.setContentRoot(child);
		renderer.destroy();
		assertFalse(child.hasDisplayList());
	}

	public void testBitmapRecordingAndHints() {
		Path path = new Path();
		path.incReserve(10);
		assertTrue(path.isEmpty());
		path.addRect(2, 2, 10, 10, Path.Direction.CW);
		path.incReserve(20);
		RectF bounds = new RectF();
		path.computeBounds(bounds, true);
		assertEquals(new RectF(2, 2, 10, 10), bounds);
		Picture picture = new Picture();
		Canvas recording = picture.beginRecording(12, 12);
		try { recording.drawPicture(picture); fail(); } catch (RuntimeException expected) {}
		recording.drawColor(Color.GREEN);
		picture.endRecording();
		assertFalse(picture.requiresHardwareAcceleration());
		picture.draw(canvas);
		assertEquals(Color.GREEN, target.getPixel(5, 5));
		picture.close();
		picture.close();
		try { picture.requiresHardwareAcceleration(); fail(); } catch (IllegalStateException expected) {}
		try { picture.beginRecording(10, 10); fail(); } catch (IllegalStateException expected) {}
		Shader shader = new Shader();
		Matrix translate = new Matrix();
		translate.setTranslate(3, 4);
		shader.setLocalMatrix(translate);
		shader.init(0);
		Matrix actual = new Matrix();
		assertTrue(shader.getLocalMatrix(actual));
		assertEquals(translate, actual);
	}

	public void testLineMetricSnapshots() {
		Paint paint = new Paint();
		Paint.FontMetricsInt metrics = new Paint.FontMetricsInt();
		metrics.ascent = -20;
		metrics.descent = 6;
		metrics.leading = 2;
		paint.setFontMetricsInt(metrics);
		metrics.ascent = -100;
		Paint copy = new Paint(paint);
		paint.setFontMetricsInt(null);
		assertEquals(28, copy.getFontMetricsInt(null));
		assertEquals(-20, copy.getFontMetricsInt().ascent);
		copy.getFontMetricsInt(metrics);
		assertEquals(6, metrics.descent);
		MeasuredText text = new MeasuredText.Builder(new char[]{'a', 'b'})
				.appendReplacementRun(copy, 2, 50f).build();
		assertEquals(50f, text.getWidth(0, 2), 0f);
		assertEquals(0, text.getMemoryUsage());
	}

	public void testDrawableState() {
		Drawable base = new Drawable();
		assertSame(Insets.NONE, base.getOpticalInsets());
		assertEquals(255, base.getAlpha());
		base.setAlpha(0);
		assertEquals(PixelFormat.TRANSPARENT, base.getOpacity());
		base.setAlpha(40);
		assertEquals(PixelFormat.TRANSLUCENT, base.getOpacity());
		PorterDuffColorFilter filter = new PorterDuffColorFilter(Color.GREEN, PorterDuff.Mode.SRC_IN);
		base.setColorFilter(filter);
		assertSame(filter, base.getColorFilter());
		base.clearColorFilter();
		assertNull(base.getColorFilter());
		ColorDrawable solid = new ColorDrawable(Color.RED);
		solid.setAlpha(128);
		solid.setChangingConfigurations(32);
		Drawable.ConstantState state = solid.getConstantState();
		solid.setAlpha(0);
		solid.setChangingConfigurations(64);
		Drawable copy = state.newDrawable();
		assertEquals(128, copy.getAlpha());
		assertEquals(32, state.getChangingConfigurations());
		assertEquals(32, copy.getChangingConfigurations());
		copy.setAlpha(255);
		copy.setColorFilter(filter);
		assertSame(filter, copy.getColorFilter());
		assertEquals(PixelFormat.TRANSLUCENT, copy.getOpacity());
		copy.clearColorFilter();
		assertEquals(PixelFormat.OPAQUE, copy.getOpacity());
	}

	@SuppressWarnings("unchecked")
	public void testVectorPathKindsAndRootAlpha() throws Exception {
		VectorDrawable vector = new VectorDrawable();
		Drawable.ConstantState state = vector.getConstantState();
		Method property = state.getClass().getDeclaredMethod("getProperty", String.class);
		property.setAccessible(true);
		assertNull(property.invoke(state, "strokeAlpha"));
		Property<Drawable.ConstantState, Float> alpha = (Property<Drawable.ConstantState, Float>)property.invoke(state, "alpha");
		alpha.set(state, 0.0f);
		assertEquals(PixelFormat.TRANSPARENT, vector.getOpacity());
		alpha.set(state, 1.0f);
		assertEquals(255, vector.getAlpha());
		assertEquals(PixelFormat.TRANSLUCENT, vector.getOpacity());
		Class<?> path = Class.forName("android.graphics.drawable.VectorDrawable$VPath");
		Method isClip = path.getDeclaredMethod("isClipPath");
		Method canTheme = path.getDeclaredMethod("canApplyTheme");
		Method theme = path.getDeclaredMethod("applyTheme", android.content.res.Resources.Theme.class);
		isClip.setAccessible(true);
		canTheme.setAccessible(true);
		theme.setAccessible(true);
		for (String kind : new String[]{"VClipPath", "VFullPath"}) {
			Constructor<?> ctor = Class.forName("android.graphics.drawable.VectorDrawable$" + kind).getDeclaredConstructor();
			ctor.setAccessible(true);
			Object item = ctor.newInstance();
			assertEquals(kind.equals("VClipPath"), isClip.invoke(item));
			assertEquals(Boolean.FALSE, canTheme.invoke(item));
			theme.invoke(item, new Object[]{null});
			assertEquals(Boolean.FALSE, canTheme.invoke(item));
		}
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
