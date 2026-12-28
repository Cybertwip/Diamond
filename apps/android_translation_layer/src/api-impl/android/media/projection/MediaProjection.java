package android.media.projection;

import android.hardware.display.VirtualDisplay;
import android.os.Handler;
import android.view.Surface;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.ConcurrentHashMap;

/* AOSP media/java/android/media/projection/MediaProjection.java. ATL has no media projection service, so
 * MediaProjectionManager.getMediaProjection() never returns an instance; the callbacks are kept as in
 * AOSP and no virtual display can be created. */
public final class MediaProjection {
	private final Map<Callback, Handler> mCallbacks = new ConcurrentHashMap<>();
	private boolean stopped;

	MediaProjection() {
	}

	public synchronized void registerCallback(Callback callback, Handler handler) {
		final Callback c = Objects.requireNonNull(callback);
		if (handler == null)
			handler = new Handler();
		if (!stopped)
			mCallbacks.put(c, handler);
	}

	public void unregisterCallback(Callback callback) {
		final Callback c = Objects.requireNonNull(callback);
		mCallbacks.remove(c);
	}

	/* AOSP: DisplayManager.createVirtualDisplay() returns null when the display cannot be created */
	public VirtualDisplay createVirtualDisplay(String name, int width, int height, int dpi, int flags,
	                                           Surface surface, VirtualDisplay.Callback callback, Handler handler) {
		if (name == null || name.isEmpty() || width <= 0 || height <= 0 || dpi <= 0)
			throw new IllegalArgumentException();
		synchronized (this) {
			if (stopped)
				throw new SecurityException("Projection stopped");
		}
		// The host cannot authorize capture or create a display.
		return null;
	}

	public synchronized void stop() {
		if (stopped)
			return;
		stopped = true;
		for (Map.Entry<Callback, Handler> registration : mCallbacks.entrySet())
			registration.getValue().post(registration.getKey()::onStop);
		mCallbacks.clear();
	}

	/* AOSP MediaProjection.Callback */
	public abstract static class Callback {
		public void onStop() {}

		public void onCapturedContentResize(int width, int height) {}

		public void onCapturedContentVisibilityChanged(boolean isVisible) {}
	}
}
