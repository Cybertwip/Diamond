// SPDX-License-Identifier: GPL-3.0-only
package android.view;

import android.atl.ATLLoadedApp;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.os.Looper;
import junit.framework.TestCase;

public class SurfaceFramesTest extends TestCase {
	private SurfaceView view;
	private SurfaceHolder holder;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		view = new SurfaceView(ATLLoadedApp.getPrimaryApplication().getApplication());
		view.layout(0, 0, 160, 96);
		holder = view.getHolder();
	}

	public void testFrameObserversAndRemoval() {
		SurfaceControl control = view.getSurfaceControl();
		java.util.ArrayList<SurfaceControl.JankData> frames = new java.util.ArrayList<>();
		SurfaceControl.OnJankDataListenerRegistration registration = control.addOnJankDataListener(frames::addAll);
		holder.unlockCanvasAndPost(holder.lockHardwareCanvas());
		assertEquals(1, frames.size());
		assertTrue(frames.get(0).getFrameIntervalNanos() > 0);
		assertTrue(frames.get(0).getActualAppFrameTimeNanos() >= 0);
		registration.removeAfter(frames.get(0).getVsyncId());
		holder.unlockCanvasAndPost(holder.lockHardwareCanvas());
		assertEquals(1, frames.size());
		registration.release();
	}

	public void testQueuedFrameObserver() {
		RootSurfaceControl root = new RootSurfaceControl();
		assertNull(root.buildReparentTransaction(view.getSurfaceControl()));
		assertEquals(Surface.ROTATION_0, root.getBufferTransformHint());
		java.util.ArrayList<Runnable> queue = new java.util.ArrayList<>();
		java.util.ArrayList<SurfaceControl.JankData> frames = new java.util.ArrayList<>();
		SurfaceControl.OnJankDataListenerRegistration registration = root.registerOnJankDataListener(queue::add, frames::addAll);
		root.frames.finish(root.frames.begin());
		root.frames.finish(root.frames.begin());
		registration.flush();
		assertEquals(1, queue.size());
		queue.remove(0).run();
		assertEquals(2, frames.size());
		root.frames.finish(root.frames.begin());
		registration.release();
		queue.remove(0).run();
		assertEquals(2, frames.size());
	}

	public void testDefaultFrameRegistrationWithoutProducer() {
		AttachedSurfaceControl sink = new AttachedSurfaceControl() {
			public SurfaceControl.Transaction buildReparentTransaction(SurfaceControl child) { return null; }
			public boolean applyTransactionOnDraw(SurfaceControl.Transaction t) { return false; }
		};
		SurfaceControl.OnJankDataListenerRegistration registration =
				sink.registerOnJankDataListener(r -> fail(), frames -> fail());
		assertSame(SurfaceControl.OnJankDataListenerRegistration.NONE, registration);
		registration.flush();
		registration.removeAfter(0);
		registration.release();
	}

	@SuppressWarnings("deprecation")
	public void testSecureSurfaceCannotBeCopied() {
		Surface surface = holder.getSurface();
		holder.setType(SurfaceHolder.SURFACE_TYPE_PUSH_BUFFERS);
		assertSame(surface, holder.getSurface());
		assertEquals(new Rect(0, 0, 160, 96), holder.getSurfaceFrame());
		PixelCopy.Request request = PixelCopy.Request.Builder.ofSurface(view).build();
		int[] status = {-1};
		request.request(Runnable::run, result -> status[0] = result.getStatus());
		assertEquals(PixelCopy.ERROR_SOURCE_NO_DATA, status[0]);
		view.setSecure(true);
		request.request(Runnable::run, result -> status[0] = result.getStatus());
		assertEquals(PixelCopy.ERROR_SOURCE_INVALID, status[0]);
		Canvas frame = holder.lockHardwareCanvas();
		try {
			assertTrue(frame.isHardwareAccelerated());
			int saves = frame.getSaveCount();
			view.onDraw(frame);
			assertEquals(saves, frame.getSaveCount());
		} finally {
			holder.unlockCanvasAndPost(frame);
		}
		view.setSecure(false);
		request.request(Runnable::run, result -> status[0] = result.getStatus());
		assertEquals(PixelCopy.ERROR_SOURCE_NO_DATA, status[0]);
	}

	public void testBufferSizeAndSinglePost() {
		holder.setFixedSize(80, 60);
		assertEquals(new Rect(0, 0, 80, 60), holder.getSurfaceFrame());
		Canvas canvas = holder.lockHardwareCanvas();
		assertNotNull(canvas);
		assertEquals(80, canvas.getWidth());
		assertEquals(60, canvas.getHeight());
		canvas.save();
		canvas.drawColor(Color.RED);
		try {
			holder.lockCanvas();
			fail();
		} catch (IllegalStateException expected) {}
		holder.unlockCanvasAndPost(canvas);
		try {
			holder.unlockCanvasAndPost(canvas);
			fail();
		} catch (IllegalArgumentException expected) {}
		holder.setSizeFromLayout();
		Rect dirty = new Rect(2, 4, 12, 8);
		canvas = holder.lockCanvas(dirty);
		assertEquals(new Rect(0, 0, 160, 96), dirty);
		assertEquals(160, canvas.getWidth());
		assertEquals(96, canvas.getHeight());
		holder.unlockCanvasAndPost(canvas);
	}

	public void testChildBuffersAndMergedTransactions() {
		SurfaceControl base = view.getSurfaceControl();
		SurfaceControl child = new SurfaceControl.Builder().setParent(base).setName("content")
				.setBufferSize(40, 30).setFormat(PixelFormat.RGBA_8888).setOpaque(true).setHidden(true).build();
		Surface target = new Surface(child);
		try (SurfaceControl.Transaction t = new SurfaceControl.Transaction();
				SurfaceControl.Transaction extra = new SurfaceControl.Transaction()) {
			assertTrue(target.isValid());
			assertTrue(target.widget != holder.getSurface().widget);
			assertEquals(PixelFormat.RGBX_8888, target.atl_format);
			Rect crop = new Rect(1, 2, 24, 26);
			t.setBufferSize(child, 80, 64).setCrop(child, crop).setPosition(child, 3, 5).show(child);
			crop.setEmpty();
			extra.setLayer(child, 2).setAlpha(child, 0.4f).setBufferSize(child, 70, 50);
			t.merge(extra);
			extra.apply();
			assertEquals(40, child.getWidth());
			t.apply();
			assertEquals(70, child.getWidth());
			assertEquals(50, child.getHeight());
			assertEquals(new Rect(1, 2, 24, 26), target.atlView.getClipBounds());
			Canvas frame = target.lockHardwareCanvas();
			assertEquals(70, frame.getWidth());
			assertEquals(50, frame.getHeight());
			frame.drawColor(Color.BLUE);
			target.unlockCanvasAndPost(frame);
			assertEquals(160, view.bufferWidth());
			t.setCrop(child, null).reparent(child, null).hide(child).apply();
			assertNull(target.atlView.getClipBounds());
			t.reparent(child, base).show(child).apply();
			t.setBufferSize(child, 12, 12).reparent(child, child);
			try {
				t.apply();
				fail();
			} catch (IllegalArgumentException expected) {}
			assertEquals(70, child.getWidth());
		} finally {
			target.release();
			child.release();
		}
		assertFalse(child.isValid());
		assertTrue(base.isValid());
	}

	public void testFrameRateRequestsAndClosedTransaction() {
		Surface surface = holder.getSurface();
		surface.setFrameRate(30, Surface.FRAME_RATE_COMPATIBILITY_FIXED_SOURCE);
		assertEquals(30f, view.getRequestedFrameRate(), 0f);
		surface.setFrameRate(new Surface.FrameRateParams.Builder().setDesiredRateRange(50, 50).build());
		assertEquals(50f, view.getRequestedFrameRate(), 0f);
		surface.clearFrameRate();
		assertTrue(Float.isNaN(view.getRequestedFrameRate()));
		try {
			surface.setFrameRate(Float.NaN, 1);
			fail();
		} catch (IllegalArgumentException expected) {}
		SurfaceControl.Transaction t = new SurfaceControl.Transaction();
		t.setBufferSize(view.getSurfaceControl(), 50, 20);
		t.close();
		try { t.apply(); fail(); } catch (IllegalStateException expected) {}
		assertEquals(160, view.bufferWidth());
	}

	public void testCallbacksAndVisibility() {
		StringBuilder events = new StringBuilder();
		holder.addCallback(new SurfaceHolder.Callback() {
			public void surfaceCreated(SurfaceHolder h) {
				assertTrue(h.isCreating());
				events.append("created ");
			}
			public void surfaceChanged(SurfaceHolder h, int format, int width, int height) {
				assertFalse(h.isCreating());
				assertEquals(format, h.getSurface().atl_format);
				events.append(width).append('x').append(height).append(' ');
			}
			public void surfaceDestroyed(SurfaceHolder h) { events.append("destroyed"); }
		});
		view.onWindowVisibilityChanged(View.VISIBLE);
		holder.setFixedSize(80, 60);
		holder.setFixedSize(80, 60);
		holder.setFormat(PixelFormat.RGBA_8888);
		holder.setSizeFromLayout();
		view.setSurfaceLifecycle(SurfaceView.SURFACE_LIFECYCLE_FOLLOWS_ATTACHMENT);
		view.onWindowVisibilityChanged(View.INVISIBLE);
		assertEquals("created 160x96 80x60 80x60 160x96 ", events.toString());
		view.setSurfaceLifecycle(SurfaceView.SURFACE_LIFECYCLE_FOLLOWS_VISIBILITY);
		view.onWindowVisibilityChanged(View.INVISIBLE);
		assertEquals("created 160x96 80x60 80x60 160x96 destroyed", events.toString());
	}
}
