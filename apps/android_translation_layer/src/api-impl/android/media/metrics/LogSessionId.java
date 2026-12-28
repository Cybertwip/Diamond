package android.media.metrics;

/* API 31. An empty id means the player is not associated with a session. */
public final class LogSessionId {
	public static final LogSessionId LOG_SESSION_ID_NONE = new LogSessionId("");

	private final String id;

	public LogSessionId(String id) {
		this.id = java.util.Objects.requireNonNull(id);
	}

	public String getStringId() {
		return id;
	}

	@Override
	public boolean equals(Object o) {
		return o instanceof LogSessionId && id.equals(((LogSessionId)o).id);
	}

	@Override
	public int hashCode() {
		return id.hashCode();
	}

	@Override
	public String toString() {
		return id;
	}
}
