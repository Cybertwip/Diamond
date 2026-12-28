// SPDX-License-Identifier: GPL-3.0-only
package android.service.wallpaper;

import android.app.WallpaperManager;
import android.content.Intent;
import android.graphics.Canvas;
import android.graphics.Rect;
import android.os.Binder;
import android.os.Bundle;
import android.view.Surface;
import android.view.SurfaceHolder;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

public class WallpaperEngineTest extends TestCase {
	private static final class Holder implements SurfaceHolder {
		Callback callback;
		public void addCallback(Callback value) { callback = value; }
		public void removeCallback(Callback value) { assertSame(callback, value); callback = null; }
		public boolean isCreating() { return false; }
		public Rect getSurfaceFrame() { return new Rect(0, 0, 120, 100); }
		public Surface getSurface() { return null; }
		public void setType(int type) { fail(); }
		public void setFixedSize(int w, int h) { fail(); }
		public void setSizeFromLayout() { fail(); }
		public void setFormat(int format) { fail(); }
		public void setKeepScreenOn(boolean on) { fail(); }
		public Canvas lockCanvas() { throw new UnsupportedOperationException(); }
		public Canvas lockCanvas(Rect dirty) { throw new UnsupportedOperationException(); }
		public void unlockCanvasAndPost(Canvas canvas) { fail(); }
	}

	public void testOffsetsAndLifecycle() {
		ArrayList<String> events = new ArrayList<>();
		WallpaperService service = new WallpaperService() {
			@Override public Engine onCreateEngine() {
				return new Engine() {
					@Override public void onCreate(SurfaceHolder holder) { assertSame(holder, getSurfaceHolder()); }
					@Override public void onVisibilityChanged(boolean value) { events.add("visible" + value); }
					@Override public void onOffsetsChanged(float x, float y, float dx, float dy, int px, int py) {
						events.add(px + "/" + py + "/" + dx);
					}
					@Override public Bundle onCommand(String action, int x, int y, int z, Bundle args, boolean reply) {
						events.add(action);
						return null;
					}
					@Override public void onDestroy() { events.add("destroy"); }
				};
			}
		};
		WallpaperManager manager = new WallpaperManager();
		WallpaperService.WallpaperBinder host = (WallpaperService.WallpaperBinder) service.onBind(
		    new Intent(WallpaperService.SERVICE_INTERFACE));
		Holder holder = new Holder();
		Binder token = new Binder();
		WallpaperService.Engine engine = host.attach(manager, token, holder, true,
		    WallpaperManager.FLAG_SYSTEM, 220, 200);
		assertTrue(engine.isPreview());
		assertFalse(engine.isVisible());
		assertEquals(1, engine.getWallpaperFlags());
		assertEquals(220, engine.getDesiredMinimumWidth());
		assertEquals(200, engine.getDesiredMinimumHeight());
		host.setVisible(token, true);
		assertTrue(engine.isVisible());
		manager.setWallpaperOffsetSteps(.25f, .5f);
		manager.setWallpaperOffsets(token, .5f, 1);
		manager.setWallpaperOffsets(new Binder(), .25f, .25f);
		engine.setOffsetNotificationsEnabled(false);
		manager.setWallpaperOffsets(token, .25f, .25f);
		engine.setOffsetNotificationsEnabled(true);
		manager.clearWallpaperOffsets(token);
		manager.sendWallpaperCommand(token, "tap", 4, 5, 0, null);
		host.detach(token);
		host.detach(token);
		assertNull(holder.callback);
		assertFalse(engine.isVisible());
		manager.sendWallpaperCommand(token, "late", 0, 0, 0, null);
		assertEquals(Arrays.asList("visibletrue", "-50/-100/0.25", "0/0/-1.0", "tap", "visiblefalse", "destroy"), events);
		try { manager.setDisplayPadding(new Rect(-1, 0, 0, 0)); fail(); } catch (IllegalArgumentException expected) {}
	}
}
