// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.Bundle;
import android.os.IBinder;
import java.util.concurrent.Executor;
import static android.media.MediaSession2.LOCK;
import static android.media.MediaSession2.require;

@Deprecated
public class MediaController2 implements AutoCloseable {
	private final Context context;
	private final Executor executor;
	private final ControllerCallback callback;
	private final MediaSession2.ControllerInfo info;
	private MediaSession2 session;
	private Session2CommandGroup allowed;
	private ServiceConnection binding;
	private boolean closed;

	private MediaController2(Builder builder) {
		context = builder.context;
		executor = builder.executor != null ? builder.executor : context.getMainExecutor();
		callback = builder.callback != null ? builder.callback : new ControllerCallback() {};
		info = new MediaSession2.ControllerInfo(this, context, builder.hints);
		Session2Token token = builder.token;
		if (token.getType() == Session2Token.TYPE_SESSION_SERVICE) {
			bind(token);
		} else {
			MediaSession2 candidate;
			synchronized (LOCK) {
				candidate = MediaSession2.sessions.get(token);
			}
			connect(candidate);
		}
	}

	private void bind(Session2Token token) {
		ComponentName component = new ComponentName(token.getPackageName(), token.getServiceName());
		ServiceConnection connection = new ServiceConnection() {
			@Override public void onServiceConnected(ComponentName name, IBinder binder) {
				synchronized (LOCK) {
					if (closed || session != null)
						return;
				}
				if (!component.equals(name) || !(binder instanceof MediaSession2Service.SessionBinder)) {
					close();
					return;
				}
				MediaSession2Service owner = ((MediaSession2Service.SessionBinder)binder).service;
				MediaSession2 candidate = owner.onGetSession(info);
				if (candidate != null)
					owner.addSession(candidate);
				connect(candidate);
			}
			@Override public void onNullBinding(ComponentName name) { close(); }
			@Override public void onBindingDied(ComponentName name) { close(); }
			@Override public void onServiceDisconnected(ComponentName name) { close(); }
		};
		Intent intent = new Intent(MediaSession2Service.SERVICE_INTERFACE).setComponent(component);
		if (!context.bindService(intent, connection, Context.BIND_AUTO_CREATE)) {
			close();
			return;
		}
		synchronized (LOCK) {
			if (!closed) {
				binding = connection;
				return;
			}
		}
		// A local bind can invoke onServiceConnected synchronously.
		context.unbindService(connection);
	}

	private void connect(MediaSession2 candidate) {
		if (candidate == null) {
			close();
			return;
		}
		candidate.executor.execute(() -> {
			if (!canConnect(candidate)) {
				close();
				return;
			}
			Session2CommandGroup commands = candidate.callback.onConnect(candidate, info);
			if (commands == null) {
				close();
				return;
			}
			synchronized (LOCK) {
				if (closed || session != null)
					return;
				if (!candidate.closed) {
					session = candidate;
					allowed = commands;
					session.controllers.add(info);
				}
			}
			if (!connected(candidate)) {
				close();
				return;
			}
			executor.execute(() -> {
				if (connected(candidate))
					callback.onConnected(this, commands);
			});
			if (connected(candidate))
				candidate.callback.onPostConnect(candidate, info);
		});
	}

	private boolean canConnect(MediaSession2 candidate) {
		synchronized (LOCK) {
			return !closed && !candidate.closed && session == null;
		}
	}

	private boolean connected(MediaSession2 target) {
		synchronized (LOCK) {
			return target != null && session == target && !closed && !target.closed;
		}
	}

	@Override public void close() {
		MediaSession2 previous;
		ServiceConnection connection;
		synchronized (LOCK) {
			if (closed)
				return;
			closed = true;
			previous = session;
			if (previous != null)
				previous.controllers.remove(info);
			session = null;
			allowed = null;
			connection = binding;
			binding = null;
		}
		if (connection != null)
			context.unbindService(connection);
		if (previous != null)
			previous.executor.execute(() -> previous.callback.onDisconnected(previous, info));
		executor.execute(() -> callback.onDisconnected(this));
	}

	public Session2Token getConnectedToken() {
		synchronized (LOCK) {
			return connected(session) ? session.getToken() : null;
		}
	}

	public boolean isPlaybackActive() {
		synchronized (LOCK) {
			return connected(session) && session.isPlaybackActive();
		}
	}

	void onPlaybackChanged(MediaSession2 target, boolean active) {
		executor.execute(() -> {
			if (connected(target))
				callback.onPlaybackActiveChanged(this, active);
		});
	}

	// The token belongs to exactly one direction of one connection. The
	// receiving executor consumes it once, or skips a command canceled in flight.
	private static final class Request {
		final MediaSession2 session;
		final MediaController2 controller;
		final boolean toSession;
		boolean canceled;

		Request(MediaSession2 session, MediaController2 controller, boolean toSession) {
			this.session = session;
			this.controller = controller;
			this.toSession = toSession;
		}
	}

	public Object sendSessionCommand(Session2Command command, Bundle args) {
		MediaSession2 target;
		synchronized (LOCK) {
			target = session;
		}
		return command(target, require(command), args, true, true);
	}

	public void cancelSessionCommand(Object token) {
		synchronized (LOCK) {
			cancel(session, require(token), true);
		}
	}

	void cancel(MediaSession2 target, Object token, boolean toSession) {
		if (!(token instanceof Request))
			return;
		Request request = (Request)token;
		synchronized (LOCK) {
			if (request.session == target && request.controller == this && request.toSession == toSession)
				request.canceled = true;
		}
	}

	Object command(MediaSession2 target, Session2Command command, Bundle args, boolean toSession, boolean reply) {
		Request request = new Request(target, this, toSession);
		if (!connected(target))
			return request;
		Bundle data = MediaSession2.copy(args);
		Executor receiver = toSession ? target.executor : executor;
		Executor sender = toSession ? executor : target.executor;
		receiver.execute(() -> {
			boolean skip;
			synchronized (LOCK) {
				if (!connected(target))
					return;
				skip = request.canceled || (toSession && !allowed.hasCommand(command));
			}
			Session2Command.Result result = null;
			if (!skip)
				result = toSession ? target.callback.onSessionCommand(target, info, command, data)
				    : callback.onSessionCommand(this, command, data);
			if (!reply)
				return;
			Session2Command.Result response = result == null
			    ? new Session2Command.Result(Session2Command.Result.RESULT_INFO_SKIPPED, null)
			    : new Session2Command.Result(result.getResultCode(), MediaSession2.copy(result.getResultData()));
			sender.execute(() -> {
				if (!connected(target))
					return;
				if (toSession)
					callback.onCommandResult(this, request, command, response);
				else
					target.callback.onCommandResult(target, info, request, command, response);
			});
		});
		return request;
	}

	public static final class Builder {
		private final Context context;
		private final Session2Token token;
		private Bundle hints = Bundle.EMPTY;
		private Executor executor;
		private ControllerCallback callback;

		public Builder(Context context, Session2Token token) {
			this.context = require(context);
			this.token = require(token);
		}

		public Builder setConnectionHints(Bundle hints) {
			this.hints = MediaSession2.extras(hints);
			return this;
		}

		public Builder setControllerCallback(Executor executor, ControllerCallback callback) {
			require(executor);
			this.callback = require(callback);
			this.executor = executor;
			return this;
		}

		public MediaController2 build() {
			return new MediaController2(this);
		}
	}

	public abstract static class ControllerCallback {
		public void onConnected(MediaController2 controller, Session2CommandGroup commands) {}
		public void onDisconnected(MediaController2 controller) {}
		public void onPlaybackActiveChanged(MediaController2 controller, boolean active) {}
		public Session2Command.Result onSessionCommand(MediaController2 controller, Session2Command command,
		    Bundle args) { return null; }
		public void onCommandResult(MediaController2 controller, Object token, Session2Command command,
		    Session2Command.Result result) {}
	}
}
