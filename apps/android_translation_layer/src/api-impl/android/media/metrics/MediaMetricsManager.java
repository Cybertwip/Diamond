package android.media.metrics;

import android.annotation.NonNull;
import android.os.PersistableBundle;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.WeakHashMap;
import java.util.function.Consumer;

/**
 * Process-local media reports. Players associated with a LogSessionId can include
 * these counters in getMetrics(). Keep only numeric diagnostics, never exception
 * stacks, URLs, application extras or DRM identifiers.
 */
public final class MediaMetricsManager {
	public static final long INVALID_TIMESTAMP = -1;
	private static final String PREFIX = "android.media.metrics.";
	private static final Map<String, PersistableBundle> sessions = new WeakHashMap<>();

	public MediaMetricsManager() {}

	private static String newSession() {
		String id = UUID.randomUUID().toString();
		synchronized (sessions) {
			sessions.put(id, new PersistableBundle());
		}
		return id;
	}

	/** @hide Snapshot for ATL media components sharing a session. */
	public static PersistableBundle atlSnapshot(String id) {
		if (id != null && !id.isEmpty()) {
			synchronized (sessions) {
				PersistableBundle current = sessions.get(id);
				if (current != null)
					return new PersistableBundle(current);
			}
		}
		return new PersistableBundle();
	}

	private static void update(String id, Consumer<PersistableBundle> report) {
		synchronized (sessions) {
			PersistableBundle current = sessions.get(Objects.requireNonNull(id));
			if (current != null)
				report.accept(current);
		}
	}

	private static void increment(PersistableBundle values, String name) {
		String key = PREFIX + name;
		values.putInt(key, values.getInt(key, 0) + 1);
	}

	public void reportPlaybackMetrics(@NonNull String sessionId, PlaybackMetrics metrics) {
		Objects.requireNonNull(metrics);
		update(sessionId, values -> {
			values.putLong(PREFIX + "durationMs", metrics.getMediaDurationMillis());
			values.putInt(PREFIX + "framesPlayed", metrics.getVideoFramesPlayed());
			values.putInt(PREFIX + "framesDropped", metrics.getVideoFramesDropped());
			values.putInt(PREFIX + "audioUnderruns", metrics.getAudioUnderrunCount());
			values.putLong(PREFIX + "networkBytes", metrics.getNetworkBytesRead());
			values.putLong(PREFIX + "localBytes", metrics.getLocalBytesRead());
			values.putLong(PREFIX + "transferMs", metrics.getNetworkTransferDurationMillis());
		});
	}

	public void reportNetworkEvent(@NonNull String sessionId, NetworkEvent event) {
		Objects.requireNonNull(event);
		update(sessionId, values -> {
			increment(values, "networkChanges");
			values.putInt(PREFIX + "networkType", event.getNetworkType());
			values.putLong(PREFIX + "networkTimeMs", event.getTimeSinceCreatedMillis());
		});
	}

	public void reportPlaybackStateEvent(@NonNull String sessionId, PlaybackStateEvent event) {
		Objects.requireNonNull(event);
		update(sessionId, values -> {
			increment(values, "stateChanges");
			values.putInt(PREFIX + "playbackState", event.getState());
			values.putLong(PREFIX + "stateTimeMs", event.getTimeSinceCreatedMillis());
		});
	}

	public void reportTrackChangeEvent(@NonNull String sessionId, TrackChangeEvent event) {
		Objects.requireNonNull(event);
		update(sessionId, values -> {
			increment(values, "trackChanges");
			values.putInt(PREFIX + "trackType", event.getTrackType());
			values.putInt(PREFIX + "trackState", event.getTrackState());
			values.putInt(PREFIX + "trackChangeReason", event.getTrackChangeReason());
			values.putLong(PREFIX + "trackTimeMs", event.getTimeSinceCreatedMillis());
		});
	}

	public void reportPlaybackErrorEvent(@NonNull String sessionId, PlaybackErrorEvent event) {
		Objects.requireNonNull(event);
		update(sessionId, values -> {
			increment(values, "playbackErrors");
			values.putInt(PREFIX + "errorCode", event.getErrorCode());
			values.putInt(PREFIX + "subErrorCode", event.getSubErrorCode());
			values.putLong(PREFIX + "errorTimeMs", event.getTimeSinceCreatedMillis());
		});
	}

	public void reportBundleMetrics(@NonNull String sessionId, PersistableBundle metrics) {
		Objects.requireNonNull(metrics);
		if (!metrics.containsKey(BundleSession.KEY_STATSD_ATOM))
			return;
		int atom = metrics.getInt(BundleSession.KEY_STATSD_ATOM);
		update(sessionId, values -> {
			increment(values, "bundleReports");
			values.putInt(PREFIX + "atom", atom);
		});
	}

	public void releaseSessionId(@NonNull String sessionId) {
		synchronized (sessions) {
			sessions.remove(Objects.requireNonNull(sessionId));
		}
	}

	public void reportEditingEndedEvent(@NonNull String sessionId, EditingEndedEvent event) {
		Objects.requireNonNull(event);
		update(sessionId, values -> {
			values.putInt(PREFIX + "editingState", event.getFinalState());
			values.putDouble(PREFIX + "editingProgress", event.getFinalProgressPercent());
			values.putInt(PREFIX + "editingError", event.getErrorCode());
			values.putLong(PREFIX + "editingOperations", event.getOperationTypes());
			values.putLong(PREFIX + "editingTimeMs", event.getTimeSinceCreatedMillis());
		});
	}

	/** Creates a playback session. */
	@NonNull
	public PlaybackSession createPlaybackSession() {
		return new PlaybackSession(newSession(), this);
	}

	/** Creates an editing session (android-16), with a local id like createPlaybackSession(). */
	@NonNull
	public EditingSession createEditingSession() {
		return new EditingSession(newSession(), this);
	}

	/** Creates a recording session (android-16), with a local id like createPlaybackSession(). */
	@NonNull
	public RecordingSession createRecordingSession() {
		return new RecordingSession(newSession(), this);
	}

	/** Creates a transcoding session (android-16), with a local id like createPlaybackSession(). */
	@NonNull
	public TranscodingSession createTranscodingSession() {
		return new TranscodingSession(newSession(), this);
	}

	/** Creates a bundle session (android-16), with a local id like createPlaybackSession(). */
	@NonNull
	public BundleSession createBundleSession() {
		return new BundleSession(newSession(), this);
	}
}
