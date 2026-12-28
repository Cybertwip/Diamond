// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.os.Binder;
import android.os.IBinder;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import static android.media.MediaSession2.LOCK;

@Deprecated
public abstract class MediaSession2Service extends Service {
	public static final String SERVICE_INTERFACE = "android.media.MediaSession2Service";
	private final LinkedHashMap<MediaSession2, MediaNotification> sessions = new LinkedHashMap<>();

	public final void addSession(MediaSession2 session) {
		MediaSession2.require(session);
		synchronized (LOCK) {
			if (sessions.containsKey(session))
				return;
			session.addService(this);
			sessions.put(session, null);
		}
		if (session.isPlaybackActive())
			updatePlayback(session);
	}

	public final List<MediaSession2> getSessions() {
		synchronized (LOCK) {
			return new ArrayList<>(sessions.keySet());
		}
	}

	public final void removeSession(MediaSession2 session) {
		MediaSession2.require(session);
		MediaNotification notification;
		synchronized (LOCK) {
			if (!sessions.containsKey(session))
				return;
			session.removeService(this);
			notification = sessions.remove(session);
		}
		if (notification != null) {
			new NotificationManager().cancel(notification.id);
			if (!playing())
				stopForeground(STOP_FOREGROUND_DETACH);
		}
	}

	private boolean playing() {
		synchronized (LOCK) {
			for (MediaSession2 session : sessions.keySet())
				if (session.isPlaybackActive())
					return true;
			return false;
		}
	}

	void updatePlayback(MediaSession2 session) {
		MediaNotification next = onUpdateNotification(session);
		if (next == null)
			return;
		MediaNotification previous;
		synchronized (LOCK) {
			if (!sessions.containsKey(session))
				return;
			previous = sessions.put(session, next);
		}
		if (previous != null && previous.id != next.id)
			new NotificationManager().cancel(previous.id);
		if (session.isPlaybackActive()) {
			startForeground(next.id, next.notification);
		} else {
			if (!playing())
				stopForeground(STOP_FOREGROUND_DETACH);
			new NotificationManager().notify(next.id, next.notification);
		}
	}

	@Override public void onDestroy() {
		for (MediaSession2 session : getSessions())
			removeSession(session);
		super.onDestroy();
	}

	static final class SessionBinder extends Binder {
		final MediaSession2Service service;

		SessionBinder(MediaSession2Service service) {
			this.service = service;
		}
	}

	@Override public IBinder onBind(Intent intent) {
		return intent != null && SERVICE_INTERFACE.equals(intent.getAction()) ? new SessionBinder(this) : null;
	}

	public abstract MediaSession2 onGetSession(MediaSession2.ControllerInfo controller);
	public abstract MediaNotification onUpdateNotification(MediaSession2 session);

	public static class MediaNotification {
		private final int id;
		private final Notification notification;

		public MediaNotification(int notificationId, Notification notification) {
			id = notificationId;
			this.notification = MediaSession2.require(notification);
		}

		public Notification getNotification() {
			return notification;
		}

		public int getNotificationId() {
			return id;
		}
	}
}
