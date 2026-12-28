package android.hardware.display;

import android.os.Handler;
import android.os.Looper;
import android.view.Display;

public final class DisplayManager {
	/* AOSP DisplayManager.DisplayListener */
	public interface DisplayListener {
		void onDisplayAdded(int displayId);

		void onDisplayRemoved(int displayId);

		void onDisplayChanged(int displayId);
	}

	public Display getDisplay(int displayId) {
		return displayId == Display.DEFAULT_DISPLAY ? new Display() : null;
	}

	/* AOSP DisplayManagerGlobal.mDisplayListeners: the listeners of all DisplayManagers with the looper or
	 * executor their events go to (DisplayListenerDelegate); ATL has one display that is never added or
	 * removed. Its rotation and refresh rate can change. */
	private static final class Delegate {
		final DisplayListener listener;
		final Handler handler;
		final java.util.concurrent.Executor executor;
		volatile long eventFilter;
		volatile boolean implicit;
		volatile boolean removed;

		Delegate(DisplayListener listener, Handler handler, java.util.concurrent.Executor executor, long eventFilter, boolean implicit) {
			this.listener = listener;
			this.handler = handler;
			this.executor = executor;
			this.eventFilter = eventFilter;
			this.implicit = implicit;
		}

		boolean accepts(long event) {
			return !removed && ((eventFilter & event) != 0 ||
					(event == EVENT_TYPE_DISPLAY_REFRESH_RATE && implicit && sRefreshRateRequested));
		}
	}

	/* AOSP DisplayManager.EVENT_TYPE_* */
	public static final long EVENT_TYPE_DISPLAY_ADDED = 1L << 0;
	public static final long EVENT_TYPE_DISPLAY_REMOVED = 1L << 1;
	public static final long EVENT_TYPE_DISPLAY_CHANGED = 1L << 2;
	public static final long EVENT_TYPE_DISPLAY_REFRESH_RATE = 1L << 3;
	public static final long EVENT_TYPE_DISPLAY_STATE = 1L << 4;
	public static final long EVENT_TYPE_DISPLAY_BRIGHTNESS = 1L << 5;

	private static final java.util.ArrayList<Delegate> sDisplayListeners = new java.util.ArrayList<>();
	private static volatile boolean sRefreshRateRequested;

	/** @hide Legacy listeners follow refresh changes once the app queries the rate. */
	public static void registerForRefreshRateChanges() {
		if (!sRefreshRateRequested)
			sRefreshRateRequested = true;
	}

	private static int findDisplayListenerLocked(DisplayListener listener) {
		for (int i = 0; i < sDisplayListeners.size(); i++) {
			if (sDisplayListeners.get(i).listener == listener)
				return i;
		}
		return -1;
	}

	/* AOSP DisplayManager.registerDisplayListener(DisplayListener, Handler): the events go to the handler's
	 * looper, without one to the looper of the calling thread (DisplayManagerGlobal.getLooperForHandler()) */
	public void registerDisplayListener(DisplayListener listener, Handler handler) {
		register(listener, handler, null, EVENT_TYPE_DISPLAY_ADDED | EVENT_TYPE_DISPLAY_CHANGED | EVENT_TYPE_DISPLAY_REMOVED, true);
	}

	public void registerDisplayListener(DisplayListener listener, Handler handler, long eventFilter) {
		register(listener, handler, null, eventFilter, false);
	}

	private void register(DisplayListener listener, Handler handler, java.util.concurrent.Executor executor, long eventFilter, boolean implicit) {
		if (listener == null) {
			throw new IllegalArgumentException("listener must not be null");
		}
		if (eventFilter == 0)
			throw new IllegalArgumentException("The set of events to listen to must not be empty.");
		synchronized (sDisplayListeners) {
			int index = findDisplayListenerLocked(listener);
			if (index >= 0) {
				Delegate delegate = sDisplayListeners.get(index);
				delegate.eventFilter = eventFilter;
				delegate.implicit = implicit;
				return;
			}
			if (executor == null) {
				Looper looper = handler != null ? handler.getLooper() : Looper.myLooper();
				handler = new Handler(looper != null ? looper : Looper.getMainLooper());
			}
			sDisplayListeners.add(new Delegate(listener, handler, executor, eventFilter, implicit));
		}
	}

	/* AOSP DisplayManagerGlobal.unregisterDisplayListener() */
	public void unregisterDisplayListener(DisplayListener listener) {
		if (listener == null) {
			throw new IllegalArgumentException("listener must not be null");
		}
		synchronized (sDisplayListeners) {
			int index = findDisplayListenerLocked(listener);
			if (index >= 0)
				sDisplayListeners.remove(index).removed = true;
		}
	}

	/* AOSP DisplayManager.registerDisplayListener(Executor, long, DisplayListener): the events of the filter go
	 * to the executor */
	public void registerDisplayListener(java.util.concurrent.Executor executor, long eventFilter, DisplayListener listener) {
		if (listener == null) {
			throw new IllegalArgumentException("listener must not be null");
		}
		if (executor == null) {
			throw new IllegalArgumentException("executor must not be null");
		}
		register(listener, null, executor, eventFilter, false);
	}

	/** @hide DisplayManagerGlobal.handleDisplayEvent(displayId, EVENT_DISPLAY_CHANGED) */
	public static void notifyDisplayChanged(final int displayId) {
		dispatch(displayId, EVENT_TYPE_DISPLAY_CHANGED);
	}

	/** @hide GDK refresh rate change without a rotation or layout change. */
	public static void notifyRefreshRateChanged(int displayId) {
		dispatch(displayId, EVENT_TYPE_DISPLAY_REFRESH_RATE);
	}

	private static void dispatch(int displayId, long event) {
		Delegate[] delegates;
		synchronized (sDisplayListeners) {
			delegates = sDisplayListeners.toArray(new Delegate[0]);
		}
		for (final Delegate d : delegates) {
			if (!d.accepts(event))
				continue;
			Runnable r = () -> {
				if (d.accepts(event))
					d.listener.onDisplayChanged(displayId);
			};
			if (d.executor != null)
				d.executor.execute(r);
			else
				d.handler.post(r);
		}
	}

	/* AOSP DisplayManager.getDisplays(String): the categories select from the displays; ATL's only display is
	 * the default one and has no presentation or rear role */
	public Display[] getDisplays(String category) {
		if (category == null || "android.hardware.display.category.ALL_INCLUDING_DISABLED".equals(category)
				|| "android.hardware.display.category.BUILT_IN_DISPLAYS".equals(category)) {
			return getDisplays();
		}
		return new Display[0];
	}

	/* AOSP DisplayManager.getDisplays(): all logical displays; ATL has the default display only */
	public Display[] getDisplays() {
		return new Display[] {getDisplay(Display.DEFAULT_DISPLAY)};
	}

	/* AOSP DisplayManager.createVirtualDisplay(): VirtualDisplayConfig.Builder checks the arguments, then
	 * DisplayManagerGlobal.createVirtualDisplayWrapper() returns null when the display service gives no display
	 * id ("Could not create virtual display"); ATL has no display service that creates virtual displays (as
	 * MediaProjection.createVirtualDisplay()) */
	public VirtualDisplay createVirtualDisplay(String name, int width, int height, int densityDpi,
	                                           android.view.Surface surface, int flags) {
		return createVirtualDisplay(name, width, height, densityDpi, surface, flags, null, null);
	}

	public VirtualDisplay createVirtualDisplay(String name, int width, int height, int densityDpi,
	                                           android.view.Surface surface, int flags,
	                                           VirtualDisplay.Callback callback, android.os.Handler handler) {
		if (name == null) {
			throw new IllegalArgumentException("Virtual display name is required");
		}
		if (width <= 0) {
			throw new IllegalArgumentException("Virtual display width must be positive");
		}
		if (height <= 0) {
			throw new IllegalArgumentException("Virtual display height must be positive");
		}
		if (densityDpi <= 0) {
			throw new IllegalArgumentException("Virtual display density must be positive");
		}
		android.util.Log.e("DisplayManager", "Could not create virtual display: " + name);
		return null;
	}

	/* AOSP DisplayManager.createVirtualDisplay(VirtualDisplayConfig, Handler, Callback): same outcome as the
	 * argument variant (the config was already checked by its Builder), no display service -> null */
	public VirtualDisplay createVirtualDisplay(VirtualDisplayConfig config) {
		return createVirtualDisplay(config, null, null);
	}

	public VirtualDisplay createVirtualDisplay(VirtualDisplayConfig config, Handler handler, VirtualDisplay.Callback callback) {
		if (config == null) {
			throw new IllegalArgumentException("config must not be null");
		}
		android.util.Log.e("DisplayManager", "Could not create virtual display: " + config.getName());
		return null;
	}

	/* AOSP DisplayManager.MATCH_CONTENT_FRAMERATE_* */
	public static final int MATCH_CONTENT_FRAMERATE_UNKNOWN = -1;
	public static final int MATCH_CONTENT_FRAMERATE_NEVER = 0;
	public static final int MATCH_CONTENT_FRAMERATE_SEAMLESSS_ONLY = 1;
	public static final int MATCH_CONTENT_FRAMERATE_ALWAYS = 2;

	// Settings.Secure.MATCH_CONTENT_FRAME_RATE. ATL passes read-only user
	// preferences through the launcher's atl.settings.secure properties.
	public int getMatchContentFrameRateUserPreference() {
		String value = System.getProperty("atl.settings.secure.match_content_frame_rate");
		if (value == null)
			return MATCH_CONTENT_FRAMERATE_SEAMLESSS_ONLY;
		try {
			switch (Integer.parseInt(value)) {
				case 0: return MATCH_CONTENT_FRAMERATE_NEVER;
				case 1:
				case 3: return MATCH_CONTENT_FRAMERATE_SEAMLESSS_ONLY;
				case 2: return MATCH_CONTENT_FRAMERATE_ALWAYS;
				default: return MATCH_CONTENT_FRAMERATE_UNKNOWN;
			}
		} catch (NumberFormatException ignored) {
			return MATCH_CONTENT_FRAMERATE_SEAMLESSS_ONLY;
		}
	}
}
