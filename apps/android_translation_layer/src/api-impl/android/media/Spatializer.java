package android.media;

import java.util.Collections;
import java.util.List;
import java.util.IdentityHashMap;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.Executor;

/* API 32. There is no spatial audio, so the spatializer is never available nor enabled. */
public class Spatializer {
	public static final int SPATIALIZER_IMMERSIVE_LEVEL_OTHER = -1;
	public static final int SPATIALIZER_IMMERSIVE_LEVEL_NONE = 0;
	public static final int SPATIALIZER_IMMERSIVE_LEVEL_MULTICHANNEL = 1;

	public interface OnSpatializerStateChangedListener {
		void onSpatializerEnabledChanged(Spatializer spat, boolean enabled);
		void onSpatializerAvailableChanged(Spatializer spat, boolean available);
	}

	Spatializer() {}

	public int getImmersiveAudioLevel() {
		return SPATIALIZER_IMMERSIVE_LEVEL_NONE;
	}

	public boolean isAvailable() {
		return false;
	}

	public boolean isEnabled() {
		return false;
	}

	public boolean canBeSpatialized(AudioAttributes attributes, AudioFormat format) {
		Objects.requireNonNull(attributes);
		Objects.requireNonNull(format);
		return isAvailable() && getSpatializedChannelMasks().contains(format.getChannelMask());
	}

	/* AOSP Spatializer.getSpatializedChannelMasks() asks AudioService; without a spatializer effect
	 * nothing is spatialized (AudioService side not in the local sources) */
	public List<Integer> getSpatializedChannelMasks() {
		return Collections.emptyList();
	}

	private final Map<OnSpatializerStateChangedListener, Executor> states = new IdentityHashMap<>();
	private final Map<OnHeadTrackerAvailableListener, Executor> trackers = new IdentityHashMap<>();

	private static <T> void register(Map<T, Executor> listeners, Executor executor, T listener) {
		Objects.requireNonNull(executor);
		Objects.requireNonNull(listener);
		if (listeners.containsKey(listener))
			throw new IllegalArgumentException("Listener already registered");
		listeners.put(listener, executor);
	}

	private static <T> void unregister(Map<T, Executor> listeners, T listener) {
		if (listeners.remove(Objects.requireNonNull(listener)) == null)
			throw new IllegalArgumentException("Listener not registered");
	}

	public synchronized void addOnSpatializerStateChangedListener(Executor executor, OnSpatializerStateChangedListener listener) {
		register(states, executor, listener);
	}

	public synchronized void removeOnSpatializerStateChangedListener(OnSpatializerStateChangedListener listener) {
		unregister(states, listener);
	}

	public synchronized void addOnHeadTrackerAvailableListener(Executor executor, OnHeadTrackerAvailableListener listener) {
		register(trackers, executor, listener);
	}

	public synchronized void removeOnHeadTrackerAvailableListener(OnHeadTrackerAvailableListener listener) {
		unregister(trackers, listener);
	}

	public boolean isHeadTrackerAvailable() { return false; }

	public interface OnHeadTrackerAvailableListener {
		void onHeadTrackerAvailableChanged(Spatializer spatializer, boolean available);
	}
}
