// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.app.PendingIntent;
import android.content.Context;
import android.media.session.MediaSessionManager;
import android.media.session.MediaSessionManager.RemoteUserInfo;
import android.os.Bundle;
import android.os.ParcelUuid;
import android.os.Parcelable;
import android.os.Process;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Executor;

/** In-process session transport. A parcelled token identifies only its original session. */
@Deprecated
public class MediaSession2 implements AutoCloseable {
	// Session creation, controller attachment and disconnection share the lock.
	// No app callback runs with it held, including on a direct executor.
	static final Object LOCK = new Object();
	static final LinkedHashMap<Session2Token, MediaSession2> sessions = new LinkedHashMap<>();

	private final String id;
	private final Session2Token token;
	private final PendingIntent activity;
	final Executor executor;
	final SessionCallback callback;
	final List<ControllerInfo> controllers = new ArrayList<>();
	private final List<MediaSession2Service> services = new ArrayList<>();
	boolean closed;
	private boolean active;

	private MediaSession2(Builder builder) {
		id = builder.id;
		activity = builder.activity;
		executor = builder.executor != null ? builder.executor : builder.context.getMainExecutor();
		callback = builder.callback != null ? builder.callback : new SessionCallback() {};
		String pkg = builder.context.getPackageName();
		token = new Session2Token(Process.myUid(), Session2Token.TYPE_SESSION, pkg,
		    new ParcelUuid(UUID.randomUUID()), builder.extras);
		synchronized (LOCK) {
			for (MediaSession2 session : sessions.values()) {
				if (pkg.equals(session.token.getPackageName()) && id.equals(session.id))
					throw new IllegalStateException("Duplicate media session ID " + id);
			}
			sessions.put(token, this);
			new MediaSessionManager().notifySession2Created(token);
		}
	}

	public String getId() {
		return id;
	}

	public Session2Token getToken() {
		return token;
	}

	public boolean isPlaybackActive() {
		synchronized (LOCK) {
			return active;
		}
	}

	public List<ControllerInfo> getConnectedControllers() {
		synchronized (LOCK) {
			return new ArrayList<>(controllers);
		}
	}

	public void setPlaybackActive(boolean playing) {
		List<ControllerInfo> listeners;
		List<MediaSession2Service> owners;
		synchronized (LOCK) {
			if (closed || active == playing)
				return;
			active = playing;
			listeners = new ArrayList<>(controllers);
			owners = new ArrayList<>(services);
		}
		for (ControllerInfo info : listeners)
			info.controller.onPlaybackChanged(this, playing);
		for (MediaSession2Service service : owners)
			service.updatePlayback(this);
	}

	// Called with LOCK held so service and session lists change together.
	void addService(MediaSession2Service service) {
		if (closed)
			throw new IllegalArgumentException("Session is closed");
		services.add(service);
	}

	void removeService(MediaSession2Service service) {
		services.remove(service);
	}

	@Override public void close() {
		List<ControllerInfo> clients;
		List<MediaSession2Service> owners;
		synchronized (LOCK) {
			if (closed)
				return;
			closed = true;
			active = false;
			sessions.remove(token);
			MediaSessionManager.atlSession2Closed(token);
			clients = new ArrayList<>(controllers);
			owners = new ArrayList<>(services);
			services.clear();
		}
		for (MediaSession2Service service : owners)
			service.removeSession(this);
		for (ControllerInfo info : clients)
			info.controller.close();
	}

	public Object sendSessionCommand(ControllerInfo controller, Session2Command command, Bundle args) {
		require(controller);
		require(command);
		return controller.controller.command(this, command, args, false, true);
	}

	public void broadcastSessionCommand(Session2Command command, Bundle args) {
		require(command);
		for (ControllerInfo info : getConnectedControllers())
			info.controller.command(this, command, args, false, false);
	}

	public void cancelSessionCommand(ControllerInfo controller, Object token) {
		require(controller).controller.cancel(this, require(token), false);
	}

	static <T> T require(T value) {
		if (value == null)
			throw new IllegalArgumentException("null argument");
		return value;
	}

	static Bundle copy(Bundle bundle) {
		return bundle == null ? null : bundle.deepCopy();
	}

	// Token extras and connection hints are exchanged before an app's class
	// loader is known. Walk containers as well as direct Parcelable entries.
	static boolean frameworkOnly(Object value) {
		if (value instanceof Bundle) {
			Bundle bundle = (Bundle)value;
			for (String key : bundle.keySet())
				if (!frameworkOnly(bundle.get(key)))
					return false;
		} else if (value instanceof List<?>) {
			for (Object nested : (List<?>)value)
				if (!frameworkOnly(nested))
					return false;
		} else if (value instanceof Object[]) {
			for (Object nested : (Object[])value)
				if (!frameworkOnly(nested))
					return false;
		} else if (value instanceof android.util.SparseArray<?>) {
			android.util.SparseArray<?> entries = (android.util.SparseArray<?>)value;
			for (int i = 0; i < entries.size(); i++)
				if (!frameworkOnly(entries.valueAt(i)))
					return false;
		} else if (value instanceof Parcelable) {
			return value.getClass().getClassLoader() == Bundle.class.getClassLoader();
		}
		return true;
	}

	static Bundle extras(Bundle bundle) {
		require(bundle);
		if (!frameworkOnly(bundle))
			throw new IllegalArgumentException("Custom parcelable in media session extras");
		return bundle.deepCopy();
	}

	@Deprecated
	public static final class Builder {
		private final Context context;
		private String id = "";
		private Bundle extras = Bundle.EMPTY;
		private PendingIntent activity;
		private Executor executor;
		private SessionCallback callback;

		public Builder(Context context) {
			this.context = require(context);
		}

		public Builder setId(String id) {
			this.id = require(id);
			return this;
		}

		public Builder setExtras(Bundle bundle) {
			extras = MediaSession2.extras(java.util.Objects.requireNonNull(bundle));
			return this;
		}

		public Builder setSessionActivity(PendingIntent activity) {
			this.activity = activity;
			return this;
		}

		public Builder setSessionCallback(Executor executor, SessionCallback callback) {
			this.callback = callback;
			this.executor = executor;
			return this;
		}

		public MediaSession2 build() {
			return new MediaSession2(this);
		}
	}

	public static final class ControllerInfo {
		final MediaController2 controller;
		private final RemoteUserInfo remote;
		private final Bundle hints;

		ControllerInfo(MediaController2 controller, Context context, Bundle hints) {
			this.controller = controller;
			this.hints = hints;
			remote = new RemoteUserInfo(context.getPackageName(), Process.myPid(), Process.myUid());
		}

		public Bundle getConnectionHints() {
			return hints.deepCopy();
		}

		public String getPackageName() {
			return remote.getPackageName();
		}

		public RemoteUserInfo getRemoteUserInfo() {
			return remote;
		}

		public int getUid() {
			return remote.getUid();
		}
	}

	public abstract static class SessionCallback {
		public Session2CommandGroup onConnect(MediaSession2 session, ControllerInfo controller) { return null; }
		public void onDisconnected(MediaSession2 session, ControllerInfo controller) {}
		public void onPostConnect(MediaSession2 session, ControllerInfo controller) {}
		public Session2Command.Result onSessionCommand(MediaSession2 session, ControllerInfo controller,
		    Session2Command command, Bundle args) { return null; }
		public void onCommandResult(MediaSession2 session, ControllerInfo controller, Object token,
		    Session2Command command, Session2Command.Result result) {}
	}
}
