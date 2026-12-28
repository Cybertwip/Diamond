package android.view;

import java.io.Closeable;

import android.graphics.PixelFormat;
import android.graphics.Rect;
import java.util.LinkedHashMap;
import java.util.Map;

/** Local child layers own a separate SurfaceView producer. GTK composites the child
 * wrappers in layer order. Remote buffers continue to use the Surface.Endpoint. */
public final class SurfaceControl implements android.os.Parcelable {
	private final SurfaceView view;
	private final boolean childLayer;
	private volatile int width, height;
	private int z;
	private float x, y, alpha = 1f;
	private boolean visible = true;
	private Rect crop;

	SurfaceView atlView() { return view; }
	public int getWidth() { return width; }
	public int getHeight() { return height; }

	private static void checkDimensions(int width, int height) {
		if (width < 0 || height < 0 || (width == 0) != (height == 0))
			throw new IllegalArgumentException("Invalid buffer dimensions");
	}

	private void checkValid() {
		if (released) throw new IllegalStateException("SurfaceControl was released");
	}

	private SurfaceControl(Builder builder) {
		name = builder.name;
		parent = builder.parent;
		if (parent != null) parent.checkValid();
		visible = !builder.hidden;
		width = builder.width;
		height = builder.height;
		childLayer = true;
		if (parent != null && (parent.atl_remoteEndpoint() != null || parent.endpoint instanceof Surface.Endpoint)) {
			// Parceled controls already have a producer in their owner process.
			view = null;
			return;
		}
		android.content.Context context = parent != null && parent.view != null ? parent.view.getContext()
				: android.atl.ATLLoadedApp.getPrimaryApplication().getApplication();
		view = new SurfaceView(context);
		int format = builder.format;
		if (builder.opaque && format == PixelFormat.RGBA_8888) format = PixelFormat.RGBX_8888;
		view.getHolder().setFormat(format);
		view.gtk(() -> present(true));
	}

	private void present(boolean resize) {
		if (view == null || released) return;
		if (resize) {
			if (width > 0) view.getHolder().setFixedSize(width, height);
			else view.getHolder().setSizeFromLayout();
		}
		view.setClipBounds(crop);
		if (childLayer) {
			long host = parent == null ? 0 : parent.atl_widget();
			SurfaceView.nativeUpdateLayer(view.gtkWidget(), host, x, y, width, height, z, visible ? alpha : 0f);
		} else {
			view.setTranslationX(x);
			view.setTranslationY(y);
			view.setZ(z);
			view.setAlpha(visible ? alpha : 0f);
		}
	}
	private SurfaceControl parent;
	private final String name;
	private volatile boolean released;
	/* of a SurfaceControl read from a parcel: the Surface.Endpoint it was written as, or that of another process */
	private android.os.IBinder endpoint;

	SurfaceControl(SurfaceView view, SurfaceControl parent, String name) {
		this.view = view;
		childLayer = false;
		this.parent = parent;
		this.name = name;
	}

	/* the widget the surface of this layer draws into: that of its SurfaceView */
	long atl_widget() {
		if (view != null)
			return view.gtkWidget();
		if (endpoint instanceof Surface.Endpoint)
			return ((Surface.Endpoint)endpoint).widget;
		return parent != null ? parent.atl_widget() : 0;
	}

	/* the endpoint in another process a SurfaceControl read from a parcel draws into, or null */
	android.os.IBinder atl_remoteEndpoint() {
		if (view != null || endpoint instanceof Surface.Endpoint)
			return null;
		if (endpoint != null)
			return endpoint;
		return parent != null ? parent.atl_remoteEndpoint() : null;
	}

	public static final android.os.Parcelable.Creator<SurfaceControl> CREATOR = new android.os.Parcelable.Creator<SurfaceControl>() {
		@Override
		public SurfaceControl createFromParcel(android.os.Parcel source) {
			SurfaceControl sc = new SurfaceControl(null, null, source.readString());
			sc.endpoint = source.readStrongBinder();
			return sc;
		}

		@Override
		public SurfaceControl[] newArray(int size) {
			return new SurfaceControl[size];
		}
	};

	@Override
	public int describeContents() {
		return 0;
	}

	@Override
	public void writeToParcel(android.os.Parcel dest, int flags) {
		dest.writeString(name);
		android.os.IBinder remote = atl_remoteEndpoint();
		long widget = atl_widget();
		dest.writeStrongBinder(remote != null ? remote : widget != 0 ? new Surface.Endpoint(widget, null) : null);
	}

	public boolean isValid() {
		return !released;
	}

	public void release() {
		if (released) return;
		released = true;
		if (observers != null) observers.clear();
		if (childLayer && view != null)
			view.gtk(() -> SurfaceView.nativeUpdateLayer(view.gtkWidget(), 0, 0, 0, 0, 0, 0, 0));
	}

	@Override
	public String toString() {
		return "SurfaceControl(" + name + ")";
	}

	public static class Builder {
		private SurfaceControl parent;
		private String name;
		private int width, height, format = PixelFormat.RGBA_8888;
		private boolean opaque, hidden = true;

		public Builder() {}

		public Builder setParent(SurfaceControl parent) {
			this.parent = parent;
			return this;
		}

		public Builder setName(String name) {
			this.name = name;
			return this;
		}

		public Builder setBufferSize(int width, int height) {
			checkDimensions(width, height);
			this.width = width;
			this.height = height;
			return this;
		}

		public Builder setFormat(int format) {
			this.format = format;
			return this;
		}

		public Builder setOpaque(boolean opaque) {
			this.opaque = opaque;
			return this;
		}

		public Builder setHidden(boolean hidden) {
			this.hidden = hidden;
			return this;
		}

		public SurfaceControl build() {
			return new SurfaceControl(this);
		}
	}

	/* AOSP SurfaceControl.JankData: SurfaceFlinger's classification of a frame of a surface */
	public static class JankData {
		public static final int JANK_NONE = 0;
		public static final int JANK_COMPOSER = 1 << 0;
		public static final int JANK_APPLICATION = 1 << 1;
		public static final int JANK_OTHER = 1 << 2;

		private final long mFrameVsyncId;
		private final int mJankType;
		private final long mFrameIntervalNs;
		private final long mScheduledAppFrameTimeNs;
		private final long mActualAppFrameTimeNs;

		public JankData(long frameVsyncId, int jankType, long frameIntervalNs, long scheduledAppFrameTimeNs,
				long actualAppFrameTimeNs) {
			mFrameVsyncId = frameVsyncId;
			mJankType = jankType;
			mFrameIntervalNs = frameIntervalNs;
			mScheduledAppFrameTimeNs = scheduledAppFrameTimeNs;
			mActualAppFrameTimeNs = actualAppFrameTimeNs;
		}

		public long getVsyncId() {
			return mFrameVsyncId;
		}

		public int getJankType() {
			return mJankType;
		}

		public long getFrameIntervalNanos() {
			return mFrameIntervalNs;
		}

		public long getScheduledAppFrameTimeNanos() {
			return mScheduledAppFrameTimeNs;
		}

		public long getActualAppFrameTimeNanos() {
			return mActualAppFrameTimeNs;
		}

		@Override
		public String toString() {
			return "JankData{vsync=" + mFrameVsyncId
					+ ", jankType=0x" + Integer.toHexString(mJankType)
					+ ", frameInterval=" + mFrameIntervalNs + "ns"
					+ ", scheduledAppTime=" + mScheduledAppFrameTimeNs + "ns"
					+ ", actualAppTime=" + mActualAppFrameTimeNs + "ns}";
		}
	}

	/* AOSP SurfaceControl.OnJankDataListener: called with the jank classification of a batch of frames */
	public interface OnJankDataListener {
		void onJankDataAvailable(java.util.List<JankData> jankData);
	}

	/* There is no SurfaceFlinger on the host. Measure the local application's
	 * drawing work, using a monotonic frame timestamp as the local timeline id.
	 * We cannot assign compositor or GPU delays to the application. */
	static final class FrameObservers {
		private final java.util.concurrent.CopyOnWriteArrayList<OnJankDataListenerRegistration> registrations =
				new java.util.concurrent.CopyOnWriteArrayList<>();

		OnJankDataListenerRegistration register(java.util.concurrent.Executor executor, OnJankDataListener listener) {
			OnJankDataListenerRegistration registration = new OnJankDataListenerRegistration(this,
					java.util.Objects.requireNonNull(executor), java.util.Objects.requireNonNull(listener));
			registrations.add(registration);
			return registration;
		}

		long begin() {
			return registrations.isEmpty() ? 0 : System.nanoTime();
		}

		void finish(long start) {
			if (start == 0 || registrations.isEmpty()) return;
			long duration = System.nanoTime() - start;
			long interval = Display.frameIntervalNanos();
			JankData frame = new JankData(start, duration > interval ? JankData.JANK_APPLICATION : JankData.JANK_NONE,
					interval, interval, duration);
			for (OnJankDataListenerRegistration registration : registrations) registration.offer(frame);
		}

		void clear() {
			for (OnJankDataListenerRegistration registration : registrations) registration.release();
		}
	}

	private volatile FrameObservers observers;

	public synchronized OnJankDataListenerRegistration addOnJankDataListener(OnJankDataListener listener) {
		checkValid();
		if (view == null) return OnJankDataListenerRegistration.NONE;
		if (observers == null) observers = new FrameObservers();
		return observers.register(Runnable::run, listener);
	}

	long beginFrame() {
		FrameObservers current = observers;
		return current == null ? 0 : current.begin();
	}

	void finishFrame(long start) {
		if (start != 0) observers.finish(start);
	}

	public static class OnJankDataListenerRegistration {
		public static final OnJankDataListenerRegistration NONE = new OnJankDataListenerRegistration(null, null, null);

		private final FrameObservers owner;
		private final java.util.concurrent.Executor executor;
		private OnJankDataListener listener;
		private final java.util.ArrayList<JankData> pending = new java.util.ArrayList<>();
		private long stopAfter = Long.MAX_VALUE;
		private long delivered;
		private boolean scheduled;

		private OnJankDataListenerRegistration(FrameObservers owner, java.util.concurrent.Executor executor,
				OnJankDataListener listener) {
			this.owner = owner;
			this.executor = executor;
			this.listener = listener;
		}

		private void offer(JankData frame) {
			synchronized (this) {
				if (listener == null) return;
				// Back pressure from a slow executor must not block the drawing thread.
				if (pending.size() == 120) pending.remove(0);
				pending.add(frame);
			}
			flush();
		}

		public void flush() {
			synchronized (this) {
				if (listener == null || scheduled || pending.isEmpty()) return;
				scheduled = true;
			}
			try {
				executor.execute(this::deliver);
			} catch (java.util.concurrent.RejectedExecutionException e) {
				release();
			}
		}

		private void deliver() {
			OnJankDataListener callback;
			java.util.ArrayList<JankData> batch;
			synchronized (this) {
				if (listener == null || pending.isEmpty()) {
					scheduled = false;
					return;
				}
				callback = listener;
				batch = new java.util.ArrayList<>(pending);
				pending.clear();
				delivered = batch.get(batch.size() - 1).getVsyncId();
				if (delivered >= stopAfter) release();
			}
			try {
				callback.onJankDataAvailable(batch);
			} finally {
				synchronized (this) { scheduled = false; }
				flush();
			}
		}

		public synchronized void removeAfter(long afterVsync) {
			if (listener == null) return;
			if (afterVsync <= 0 || afterVsync <= delivered) release();
			else stopAfter = Math.min(stopAfter, afterVsync);
		}

		public synchronized void release() {
			if (listener == null) return;
			listener = null;
			pending.clear();
			owner.registrations.remove(this);
		}
	}

	public static class Transaction implements Closeable {
		private static final class Changes {
			Boolean visible;
			Integer width, height, z;
			Float x, y, alpha;
			Rect crop;
			SurfaceControl parent;
			boolean reparent, setCrop;

			void merge(Changes src) {
				if (src.visible != null) visible = src.visible;
				if (src.width != null) { width = src.width; height = src.height; }
				if (src.z != null) z = src.z;
				if (src.x != null) { x = src.x; y = src.y; }
				if (src.alpha != null) alpha = src.alpha;
				if (src.setCrop) { crop = src.crop; setCrop = true; }
				if (src.reparent) { parent = src.parent; reparent = true; }
			}

			void commit(SurfaceControl sc) {
				if (visible != null) sc.visible = visible;
				if (width != null) { sc.width = width; sc.height = height; }
				if (z != null) sc.z = z;
				if (x != null) { sc.x = x; sc.y = y; }
				if (alpha != null) sc.alpha = alpha;
				if (setCrop) sc.crop = crop;
				if (reparent) sc.parent = parent;
			}
		}

		private final Map<SurfaceControl, Changes> changes = new LinkedHashMap<>();
		private boolean closed;

		private void checkOpen() {
			if (closed) throw new IllegalStateException("Transaction is closed");
		}

		private Changes change(SurfaceControl sc) {
			checkOpen();
			sc.checkValid();
			return changes.computeIfAbsent(sc, key -> new Changes());
		}

		public Transaction show(SurfaceControl sc) { return setVisibility(sc, true); }
		public Transaction hide(SurfaceControl sc) { return setVisibility(sc, false); }

		public Transaction setVisibility(SurfaceControl sc, boolean visible) {
			change(sc).visible = visible;
			return this;
		}

		public Transaction setBufferSize(SurfaceControl sc, int w, int h) {
			checkDimensions(w, h);
			Changes c = change(sc);
			c.width = w;
			c.height = h;
			return this;
		}

		public Transaction setPosition(SurfaceControl sc, float x, float y) {
			if (!Float.isFinite(x) || !Float.isFinite(y)) throw new IllegalArgumentException("position");
			Changes c = change(sc);
			c.x = x;
			c.y = y;
			return this;
		}

		public Transaction setLayer(SurfaceControl sc, int z) {
			change(sc).z = z;
			return this;
		}

		public Transaction setCrop(SurfaceControl sc, Rect crop) {
			if (crop != null && (crop.width() < 0 || crop.height() < 0)) throw new IllegalArgumentException("crop");
			Changes c = change(sc);
			c.setCrop = true;
			c.crop = crop == null ? null : new Rect(crop);
			return this;
		}

		public Transaction setAlpha(SurfaceControl sc, float alpha) {
			if (!Float.isFinite(alpha) || alpha < 0 || alpha > 1) throw new IllegalArgumentException("alpha");
			change(sc).alpha = alpha;
			return this;
		}

		public Transaction reparent(SurfaceControl sc, SurfaceControl newParent) {
			if (newParent != null) newParent.checkValid();
			Changes c = change(sc);
			c.parent = newParent;
			c.reparent = true;
			return this;
		}

		public Transaction merge(Transaction other) {
			checkOpen();
			other.checkOpen();
			if (other == this) return this;
			other.changes.forEach((sc, c) -> change(sc).merge(c));
			other.changes.clear();
			return this;
		}

		public void apply() {
			checkOpen();
			if (changes.isEmpty()) return;
			Map<SurfaceControl, Changes> batch = new LinkedHashMap<>(changes);
			synchronized (SurfaceControl.class) {
				// Check the final tree before changing any layer, including moves between siblings.
				for (SurfaceControl sc : batch.keySet()) {
					sc.checkValid();
					java.util.HashSet<SurfaceControl> seen = new java.util.HashSet<>();
					for (SurfaceControl node = sc; node != null;) {
						if (!seen.add(node)) throw new IllegalArgumentException("Layer cycle");
						Changes c = batch.get(node);
						if (c != null && c.reparent && c.parent != null) c.parent.checkValid();
						node = c != null && c.reparent ? c.parent : node.parent;
					}
				}
				batch.forEach((sc, c) -> c.commit(sc));
				changes.clear();
			}
			for (SurfaceControl first : batch.keySet()) if (first.view != null) {
				first.view.gtk(() -> {
					// Detach moved wrappers first, so swapping ancestors cannot create a GTK cycle.
					batch.forEach((sc, c) -> {
						if (c.reparent && sc.childLayer && sc.view != null && !sc.released)
							SurfaceView.nativeUpdateLayer(sc.view.gtkWidget(), 0, 0, 0, 0, 0, 0, 0);
					});
					batch.forEach((sc, c) -> sc.present(c.width != null));
				});
				break;
			}
		}

		@Override public void close() {
			changes.clear();
			closed = true;
		}
	}
}
