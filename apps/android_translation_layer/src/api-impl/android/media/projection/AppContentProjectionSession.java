package android.media.projection;

/** A stop notification for one piece of content offered by an application. */
public class AppContentProjectionSession {
	private Runnable stopped;

	public AppContentProjectionSession() {}

	AppContentProjectionSession(Runnable stopped) {
		this.stopped = stopped;
	}

	public void notifySessionStop() {
		Runnable callback;
		synchronized (this) {
			callback = stopped;
			stopped = null;
		}
		if (callback != null)
			callback.run();
	}
}
