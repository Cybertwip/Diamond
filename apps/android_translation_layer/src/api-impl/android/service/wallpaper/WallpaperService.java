/*
 * Copyright (C) 2019 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.service.wallpaper;

import android.app.Service;
import android.app.WallpaperManager;
import android.graphics.Rect;
import android.os.Binder;
import java.util.IdentityHashMap;
import java.util.Objects;
import android.app.WallpaperColors;
import android.content.Intent;
import android.os.Bundle;
import android.os.IBinder;
import android.content.Context;
import android.view.MotionEvent;
import android.view.SurfaceHolder;
import android.view.WindowInsets;
import java.io.FileDescriptor;
import java.io.PrintWriter;

/**
 * A wallpaper service is responsible for showing a live wallpaper behind applications that would like
 * to sit on top of it.
 * A local host supplies its own SurfaceHolder and window token to the service binder.
 */
public abstract class WallpaperService extends Service {

	public static final String SERVICE_INTERFACE = "android.service.wallpaper.WallpaperService";

	public static final String SERVICE_META_DATA = "android.service.wallpaper";

	public class Engine {

		private boolean mDestroyed;
		private boolean visible;
		private boolean preview;
		private boolean touchEnabled;
		private int flags;
		private int width;
		private int height;
		private SurfaceHolder holder;
		private WallpaperManager manager;
		private IBinder token;
		private final SurfaceHolder.Callback2 surfaceCallback = new SurfaceHolder.Callback2() {
			@Override public void surfaceCreated(SurfaceHolder surface) { onSurfaceCreated(surface); }
			@Override public void surfaceChanged(SurfaceHolder surface, int format, int w, int h) {
				onSurfaceChanged(surface, format, w, h);
			}
			@Override public void surfaceDestroyed(SurfaceHolder surface) { onSurfaceDestroyed(surface); }
			@Override public void surfaceRedrawNeeded(SurfaceHolder surface) { onSurfaceRedrawNeeded(surface); }
		};

		public Engine() {}

		public SurfaceHolder getSurfaceHolder() { return holder; }

		public boolean isVisible() { return visible; }

		public boolean isPreview() { return preview; }

		public void setTouchEventsEnabled(boolean enabled) { touchEnabled = enabled; }

		/** @hide */
		public final void dispatchOffsets(float x, float y, float xStep, float yStep) {
			if (mDestroyed || !mOffsetNotificationsEnabled || holder == null)
				return;
			Rect frame = holder.getSurfaceFrame();
			int dx = Math.max(0, width - frame.width());
			int dy = Math.max(0, height - frame.height());
			onOffsetsChanged(x, y, xStep, yStep, -Math.round(dx * x), -Math.round(dy * y));
		}

		/** @hide */
		public final void resize(int w, int h) {
			if (!mDestroyed && (width != w || height != h)) {
				width = w;
				height = h;
				onDesiredSizeChanged(w, h);
			}
		}

		public void onCreate(SurfaceHolder surfaceHolder) {
		}

		public void onDestroy() {
		}

		public void onVisibilityChanged(boolean visible) {
		}

		public void onOffsetsChanged(float xOffset, float yOffset,
		                             float xOffsetStep, float yOffsetStep,
		                             int xPixelOffset, int yPixelOffset) {
		}

		public Bundle onCommand(String action, int x, int y, int z,
		                        Bundle extras, boolean resultRequested) {
			return null;
		}

		public void onSurfaceChanged(SurfaceHolder holder, int format, int width, int height) {
		}

		public void onSurfaceCreated(SurfaceHolder holder) {
		}

		public void onSurfaceDestroyed(SurfaceHolder holder) {
		}

		public WallpaperColors onComputeColors() {
			return null;
		}

		public void notifyColorsChanged() {
			if (!mDestroyed && manager != null && !preview)
				manager.reportEngineColors(token, onComputeColors());
		}

		private boolean mOffsetNotificationsEnabled = true;

		/* AOSP Engine.setOffsetNotificationsEnabled: sets PRIVATE_FLAG_WANTS_OFFSET_NOTIFICATIONS on the window, which
		 * is applied once the surface exists */
		public void setOffsetNotificationsEnabled(boolean enabled) {
			mOffsetNotificationsEnabled = enabled;
		}

		/* AOSP Engine.getWallpaperFlags: mIWallpaperEngine.mWhich, set when attached; unattached 0 */
		public int getWallpaperFlags() {
			return flags;
		}

		/* AOSP Engine.getDesiredMinimumWidth/Height: mIWallpaperEngine.mReqWidth/mReqHeight, the size the wallpaper host
		 * asked for; unattached 0 */
		public int getDesiredMinimumWidth() {
			return width;
		}

		public int getDesiredMinimumHeight() {
			return height;
		}

		/* AOSP Engine.getDisplayContext: the context of the display the engine is on; the service's, on the one display */
		public Context getDisplayContext() {
			return WallpaperService.this;
		}

		public void onTouchEvent(MotionEvent event) {}

		public void onWallpaperFlagsChanged(int flags) {}

		public void onDesiredSizeChanged(int desiredWidth, int desiredHeight) {}

		public void onZoomChanged(float zoom) {}

		public void onSurfaceRedrawNeeded(SurfaceHolder holder) {}

		public void onApplyWindowInsets(WindowInsets insets) {}

		/* AOSP Engine.dump(): the state fields of an engine; those of a window do not exist here */
		protected void dump(String prefix, FileDescriptor fd, PrintWriter out, String[] args) {
			out.print(prefix); out.print("mDestroyed="); out.println(mDestroyed);
			out.print(prefix); out.print("mOffsetNotificationsEnabled="); out.println(mOffsetNotificationsEnabled);
		}
	}

	public abstract Engine onCreateEngine();

	/* AOSP onCreateEngine(WallpaperDescription): by default the description is ignored */
	public Engine onCreateEngine(android.app.wallpaper.WallpaperDescription description) {
		return onCreateEngine();
	}

	private final WallpaperBinder binder = new WallpaperBinder();

	/** @hide In-process wallpaper host. Only a host-provided SurfaceHolder can receive drawing calls. */
	public final class WallpaperBinder extends Binder {
		private final IdentityHashMap<IBinder, Engine> engines = new IdentityHashMap<>();

		private WallpaperBinder() {}

		public Engine attach(WallpaperManager manager, IBinder token, SurfaceHolder holder,
		                     boolean preview, int flags, int width, int height) {
			Objects.requireNonNull(manager);
			Objects.requireNonNull(token);
			Objects.requireNonNull(holder);
			if (flags < 1 || flags > 3 || width <= 0 || height <= 0 || engines.containsKey(token))
				throw new IllegalArgumentException();
			Engine engine = Objects.requireNonNull(onCreateEngine());
			engine.manager = manager;
			engine.token = token;
			engine.holder = holder;
			engine.preview = preview;
			engine.flags = flags;
			engine.width = width;
			engine.height = height;
			engines.put(token, engine);
			holder.addCallback(engine.surfaceCallback);
			try {
				engine.onCreate(holder);
				manager.attachEngine(token, engine);
				if (holder.getSurface() != null && holder.getSurface().isValid())
					engine.onSurfaceCreated(holder);
				return engine;
			} catch (RuntimeException failure) {
				detach(token);
				throw failure;
			}
		}

		public void setVisible(IBinder token, boolean visible) {
			Engine engine = engines.get(token);
			if (engine != null && engine.visible != visible) {
				engine.visible = visible;
				engine.onVisibilityChanged(visible);
			}
		}

		public void dispatchTouch(IBinder token, MotionEvent event) {
			Engine engine = engines.get(token);
			if (engine != null && engine.touchEnabled && engine.visible)
				engine.onTouchEvent(event);
		}

		public void detach(IBinder token) {
			Engine engine = engines.remove(token);
			if (engine == null)
				return;
			engine.mDestroyed = true;
			engine.manager.detachEngine(token, engine);
			engine.holder.removeCallback(engine.surfaceCallback);
			if (engine.visible) {
				engine.visible = false;
				engine.onVisibilityChanged(false);
			}
			if (engine.holder.getSurface() != null && engine.holder.getSurface().isValid())
				engine.onSurfaceDestroyed(engine.holder);
			engine.onDestroy();
			engine.manager = null;
			engine.holder = null;
			engine.token = null;
		}
	}

	@Override public final IBinder onBind(Intent intent) { return binder; }

	@Override public void onDestroy() {
		for (IBinder token : binder.engines.keySet().toArray(new IBinder[0]))
			binder.detach(token);
		super.onDestroy();
	}
}
