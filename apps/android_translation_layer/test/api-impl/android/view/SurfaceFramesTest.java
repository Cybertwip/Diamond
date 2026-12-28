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
