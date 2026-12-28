package android.media.projection;

import android.app.Service;
import android.content.Intent;
import android.os.Binder;
import android.os.IBinder;
import android.util.Size;
import java.util.HashSet;
import java.util.Objects;
import java.util.function.Consumer;

/** Local negotiation of application-provided content. Binding grants no display capture rights. */
public abstract class AppContentProjectionService extends Service {
	public static final String SERVICE_INTERFACE = "android.media.projection.AppContentProjectionService";
	private volatile ContentBinder binding;

	@Override public final IBinder onBind(Intent intent) {
		if (!SERVICE_INTERFACE.equals(intent.getAction()))
			return null;
		if (binding == null)
			binding = new ContentBinder();
		return binding;
	}

	@Override public boolean onUnbind(Intent intent) {
		if (binding != null) {
			ContentBinder previous = binding;
			binding = null;
			previous.cancelRequest();
			previous.stopSession();
		}
		return false;
	}

	/** @hide Only content IDs sent in response to the current request can be selected. */
	public final class ContentBinder extends Binder {
		private final HashSet<Integer> offered = new HashSet<>();
		private AppContentProjectionSession current;
		private Object pending;

		private ContentBinder() {}

		public synchronized void requestContent(Size size, Consumer<MediaProjectionAppContent[]> callback) {
			if (binding != this)
				throw new IllegalStateException();
			Objects.requireNonNull(size);
			Objects.requireNonNull(callback);
			cancelRequest();
			Object request = new Object();
			pending = request;
			onContentRequest(new AppContentRequest(size, items -> {
				synchronized (this) {
					if (binding != this || pending != request)
						return;
					offered.clear();
					for (MediaProjectionAppContent item : items)
						offered.add(item.contentId());
				}
				callback.accept(items);
			}));
		}

		public synchronized void cancelRequest() {
			if (pending != null) {
				pending = null;
				offered.clear();
				onContentRequestCanceled();
			}
		}

		public synchronized boolean startSession(int contentId) {
			if (binding != this || current != null || !offered.contains(contentId))
				return false;
			AppContentProjectionSession session = new AppContentProjectionSession(this::stopSession);
			current = session;
			if (onLoopbackProjectionStarted(session, contentId))
				return current == session;
			current = null;
			session.notifySessionStop();
			return false;
		}

		public synchronized void stopSession() {
			AppContentProjectionSession session = current;
			if (session == null)
				return;
			current = null;
			session.notifySessionStop();
			onSessionStopped(session);
		}
	}

	public abstract void onContentRequest(AppContentRequest request);
	public abstract void onContentRequestCanceled();
	public abstract boolean onLoopbackProjectionStarted(AppContentProjectionSession session, int contentId);
	public abstract void onSessionStopped(AppContentProjectionSession session);
}
