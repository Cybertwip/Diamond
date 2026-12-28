package android.media;

import android.os.Handler;
import android.os.Looper;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.WeakHashMap;
import java.util.concurrent.atomic.AtomicInteger;

public class AudioManager {
	public static final String ACTION_AUDIO_BECOMING_NOISY = "android.media.AUDIO_BECOMING_NOISY";
	public static final String RINGER_MODE_CHANGED_ACTION = "android.media.RINGER_MODE_CHANGED";
	public static final String EXTRA_RINGER_MODE = "android.media.EXTRA_RINGER_MODE";
	public static final String VIBRATE_SETTING_CHANGED_ACTION = "android.media.VIBRATE_SETTING_CHANGED";
	public static final String EXTRA_VIBRATE_SETTING = "android.media.EXTRA_VIBRATE_SETTING";
	public static final String EXTRA_VIBRATE_TYPE = "android.media.EXTRA_VIBRATE_TYPE";
	public static final String ACTION_HEADSET_PLUG = "android.intent.action.HEADSET_PLUG";
	public static final String EXTRA_MAX_CHANNEL_COUNT = "android.media.extra.MAX_CHANNEL_COUNT";
	public static final String EXTRA_ENCODINGS = "android.media.extra.ENCODINGS";
	public static final int STREAM_VOICE_CALL = 0;
	public static final int STREAM_SYSTEM = 1;
	public static final int STREAM_RING = 2;
	public static final int STREAM_ALARM = 4;
	public static final int STREAM_NOTIFICATION = 5;
	public static final int STREAM_DTMF = 8;
	public static final int STREAM_ACCESSIBILITY = 10;
	public static final int NUM_STREAMS = 5;
	public static final int FLAG_SHOW_UI = 1 << 0;
	public static final int FLAG_ALLOW_RINGER_MODES = 1 << 1;
	public static final int FLAG_PLAY_SOUND = 1 << 2;
	public static final int FLAG_REMOVE_SOUND_AND_VIBRATE = 1 << 3;
	public static final int FLAG_VIBRATE = 1 << 4;
	public static final int ENCODED_SURROUND_OUTPUT_UNKNOWN = -1;
	public static final int ENCODED_SURROUND_OUTPUT_AUTO = 0;
	public static final int ENCODED_SURROUND_OUTPUT_NEVER = 1;
	public static final int ENCODED_SURROUND_OUTPUT_ALWAYS = 2;
	public static final int ENCODED_SURROUND_OUTPUT_MANUAL = 3;
	public static final int VIBRATE_TYPE_RINGER = 0;
	public static final int VIBRATE_TYPE_NOTIFICATION = 1;
	public static final int VIBRATE_SETTING_OFF = 0;
	public static final int VIBRATE_SETTING_ON = 1;
	public static final int VIBRATE_SETTING_ONLY_SILENT = 2;
	public static final int USE_DEFAULT_STREAM_TYPE = Integer.MIN_VALUE;
	public static final int DIRECT_PLAYBACK_OFFLOAD_SUPPORTED = 1;
	public static final int DIRECT_PLAYBACK_OFFLOAD_GAPLESS_SUPPORTED = 3;
	public static final int DIRECT_PLAYBACK_BITSTREAM_SUPPORTED = 4;
	public static final int PLAYBACK_OFFLOAD_SUPPORTED = 1;
	public static final int PLAYBACK_OFFLOAD_GAPLESS_SUPPORTED = 2;
	public static final String ACTION_SCO_AUDIO_STATE_CHANGED = "android.media.SCO_AUDIO_STATE_CHANGED";
	public static final String ACTION_SCO_AUDIO_STATE_UPDATED = "android.media.ACTION_SCO_AUDIO_STATE_UPDATED";
	public static final String EXTRA_SCO_AUDIO_STATE = "android.media.extra.SCO_AUDIO_STATE";
	public static final String EXTRA_SCO_AUDIO_PREVIOUS_STATE = "android.media.extra.SCO_AUDIO_PREVIOUS_STATE";
	public static final int SCO_AUDIO_STATE_DISCONNECTED = 0;
	public static final int SCO_AUDIO_STATE_CONNECTED = 1;
	public static final int SCO_AUDIO_STATE_CONNECTING = 2;
	public static final int SCO_AUDIO_STATE_ERROR = -1;
	public static final String ACTION_MICROPHONE_MUTE_CHANGED = "android.media.action.MICROPHONE_MUTE_CHANGED";
	public static final String ACTION_SPEAKERPHONE_STATE_CHANGED = "android.media.action.SPEAKERPHONE_STATE_CHANGED";
	public static final int MODE_INVALID = (-2);
	public static final int MODE_CURRENT = (-1);
	public static final int MODE_NORMAL = 0;
	public static final int MODE_RINGTONE = 1;
	public static final int MODE_IN_CALL = 2;
	public static final int MODE_IN_COMMUNICATION = 3;
	public static final int MODE_CALL_SCREENING = 4;
	public static final int MODE_CALL_REDIRECT = 5;
	public static final int MODE_COMMUNICATION_REDIRECT = 6;
	public static final int MODE_ASSISTANT_CONVERSATION = 7;
	public static final int ROUTE_EARPIECE = 1;
	public static final int ROUTE_SPEAKER = 2;
	public static final int ROUTE_BLUETOOTH = 4;
	public static final int ROUTE_BLUETOOTH_SCO = 4;
	public static final int ROUTE_HEADSET = 8;
	public static final int ROUTE_BLUETOOTH_A2DP = 16;
	public static final int ROUTE_ALL = 0xFFFFFFFF;
	public static final int AUDIO_SESSION_ID_GENERATE = 0;
	public static final int FX_FOCUS_NAVIGATION_UP = 1;
	public static final int FX_FOCUS_NAVIGATION_DOWN = 2;
	public static final int FX_FOCUS_NAVIGATION_LEFT = 3;
	public static final int FX_FOCUS_NAVIGATION_RIGHT = 4;
	public static final int FX_KEYPRESS_STANDARD = 5;
	public static final int FX_KEYPRESS_SPACEBAR = 6;
	public static final int FX_KEYPRESS_DELETE = 7;
	public static final int FX_KEYPRESS_RETURN = 8;
	public static final int FX_KEYPRESS_INVALID = 9;
	public static final int FX_BACK = 10;
	public static final String PROPERTY_SUPPORT_MIC_NEAR_ULTRASOUND = "android.media.property.SUPPORT_MIC_NEAR_ULTRASOUND";
	public static final String PROPERTY_SUPPORT_SPEAKER_NEAR_ULTRASOUND = "android.media.property.SUPPORT_SPEAKER_NEAR_ULTRASOUND";
	public static final String PROPERTY_SUPPORT_AUDIO_SOURCE_UNPROCESSED = "android.media.property.SUPPORT_AUDIO_SOURCE_UNPROCESSED";
	public static final int ERROR = (-1);
	public static final int ERROR_DEAD_OBJECT = (-6);

	public static final String PROPERTY_OUTPUT_FRAMES_PER_BUFFER = "android.media.property.OUTPUT_FRAMES_PER_BUFFER";
	public static final String PROPERTY_OUTPUT_SAMPLE_RATE = "android.media.property.OUTPUT_SAMPLE_RATE";
	/* the rate of ATL's output (FIXME arbitrary: PulseAudio resamples any rate); AudioTrack.getNativeOutputSampleRate() too */
	static final String OUTPUT_SAMPLE_RATE = "44100";
	/* the frames per buffer and the latency of ATL's output (FIXME arbitrary as well); AudioTrack.getMinBufferSize() too */
	static final String OUTPUT_FRAMES_PER_BUFFER = "256";
	static final int OUTPUT_LATENCY_MS = 20;

	public static final int STREAM_MUSIC = 0x3;

	public static final String ACTION_HDMI_AUDIO_PLUG = "android.media.action.HDMI_AUDIO_PLUG";
	public static final String EXTRA_AUDIO_PLUG_STATE = "android.media.extra.AUDIO_PLUG_STATE";

	/* AOSP AudioService sends ACTION_HDMI_AUDIO_PLUG as a sticky broadcast at boot; ATL has no HDMI audio
	 * output, so a receiver that registers for it gets the sticky reporting it unplugged (state 0), as on a
	 * device without HDMI. */
	public static android.content.Intent hdmiAudioPlugStickyIntent() {
		android.content.Intent intent = new android.content.Intent(ACTION_HDMI_AUDIO_PLUG);
		intent.putExtra(EXTRA_AUDIO_PLUG_STATE, 0);
		return intent;
	}

	private native void nativeSetStreamVolume(int volume);
	private native int nativeGetStreamVolume();
	private native boolean nativeIsStreamMute();
	private static native boolean nativeWiredHeadset();

	public AudioManager() {
	}

	/* AOSP: AudioSystem.getDeviceConnectionState(DEVICE_OUT_BLUETOOTH_A2DP) is AVAILABLE, i.e. an A2DP sink is
	 * connected; ATL asks BlueZ (BluetoothRoutes) */
	public boolean isBluetoothA2dpOn() {
		return !BluetoothRoutes.a2dpSinks().isEmpty();
	}

	public String getProperty(String name) {
		switch (name) {
			case PROPERTY_OUTPUT_FRAMES_PER_BUFFER:
				return OUTPUT_FRAMES_PER_BUFFER;
			case PROPERTY_OUTPUT_SAMPLE_RATE:
				return OUTPUT_SAMPLE_RATE;
			default:
				System.out.println("AudioManager.getProperty: >" + name + "< not handled");
				return "";
		}
	}

	/* Estimate output latency from the actual ALSA buffer negotiated for the
	 * stream. Keep the nominal value before a track opens and for non-PCM players. */
	public int getOutputLatency(int streamType) {
		int latency = 0;
		synchronized (playbackOutputs) {
			for (PlaybackOutput output : playbackOutputs.keySet()) {
				if (output.stream == streamType) latency = Math.max(latency, output.latencyMs);
			}
		}
		return latency == 0 ? OUTPUT_LATENCY_MS : latency;
	}

	/* AOSP AudioManager.OnAudioFocusChangeListener */
	public interface OnAudioFocusChangeListener {
		public void onAudioFocusChange(int focusChange);
	}

	public static final int AUDIOFOCUS_NONE = 0;
	public static final int AUDIOFOCUS_GAIN = 1;
	public static final int AUDIOFOCUS_GAIN_TRANSIENT = 2;
	public static final int AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK = 3;
	public static final int AUDIOFOCUS_GAIN_TRANSIENT_EXCLUSIVE = 4;

	public static final int AUDIOFOCUS_LOSS = -1 * AUDIOFOCUS_GAIN;
	public static final int AUDIOFOCUS_LOSS_TRANSIENT = -1 * AUDIOFOCUS_GAIN_TRANSIENT;
	public static final int AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK = -1 * AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK;

	public static final int AUDIOFOCUS_FLAG_DELAY_OK = 1 << 0;
	public static final int AUDIOFOCUS_FLAG_PAUSES_ON_DUCKABLE_LOSS = 1 << 1;
	public static final int AUDIOFOCUS_FLAG_LOCK = 1 << 2;

	public static final int AUDIOFOCUS_REQUEST_FAILED = 0;
	public static final int AUDIOFOCUS_REQUEST_GRANTED = 1;
	public static final int AUDIOFOCUS_REQUEST_DELAYED = 2;

	public static final int ADJUST_LOWER = -1;
	public static final int ADJUST_SAME = 0;
	public static final int ADJUST_RAISE = 1;
	public static final int ADJUST_MUTE = -100;
	public static final int ADJUST_UNMUTE = 100;
	public static final int ADJUST_TOGGLE_MUTE = 101;

	public static final int GET_DEVICES_INPUTS = 0x0001;
	public static final int GET_DEVICES_OUTPUTS = 0x0002;
	public static final int GET_DEVICES_ALL = GET_DEVICES_OUTPUTS | GET_DEVICES_INPUTS;

	// ATL's single app process shares the ringer setting across contexts.
	public int getRingerMode() {
		return currentRingerMode;
	}

	/* AOSP AudioManager.getStreamVolume(): the volume index of the stream. ATL has the one volume of the
	 * ALSA «Master» control (0 to getStreamMaxVolume() = 100) for every stream; without that control it is the
	 * last value setStreamVolume() was given, 0 before */
	public int getStreamVolume(int streamType) {
		int volume = nativeGetStreamVolume();
		return volume >= 0 ? volume : mLastStreamVolume;
	}

	public int getStreamMaxVolume(int streamType) {
		// The internal stream table includes SCO, enforced, TTS and assistant.
		if (streamType < 0 || streamType > 11) throw new IllegalArgumentException("Invalid stream type " + streamType);
		return 100;
	}

	/* who holds audio focus (MediaFocusControl's stack, for AudioDeviceInventory's hasAudioFocusUsers()); ATL grants
	 * every request and never takes focus away */
	static final java.util.Set<Object> sFocusHolders = java.util.Collections.synchronizedSet(new java.util.HashSet<Object>());

	public int requestAudioFocus(OnAudioFocusChangeListener listener, int streamType, int durationHint) {
		BluetoothRoutes.start();
		sFocusHolders.add(listener != null ? listener : this);
		return /*AUDIOFOCUS_REQUEST_GRANTED*/ 1;
	}

	public int abandonAudioFocus(OnAudioFocusChangeListener listener) {
		sFocusHolders.remove(listener != null ? listener : this);
		return /*AUDIOFOCUS_REQUEST_GRANTED*/ 1;
	}

	public int requestAudioFocus(AudioFocusRequest focusRequest) {
		if (focusRequest == null) {
			throw new NullPointerException("Illegal null AudioFocusRequest");
		}
		BluetoothRoutes.start();
		sFocusHolders.add(focusRequest);
		return AUDIOFOCUS_REQUEST_GRANTED;
	}

	public int abandonAudioFocusRequest(AudioFocusRequest focusRequest) {
		if (focusRequest == null) {
			throw new IllegalArgumentException("Illegal null AudioFocusRequest");
		}
		sFocusHolders.remove(focusRequest);
		return AUDIOFOCUS_REQUEST_GRANTED;
	}

	/**
	 * Sets a variable number of parameter values to audio hardware.
	 *
	 * @param keyValuePairs list of parameters key value pairs in the form:
	 *    key1=value1;key2=value2;...
	 *
	 * AOSP hands them to the audio HAL (AudioSystem.setParameters()); PulseAudio has none of them
	 */
	public void setParameters(String keyValuePairs) {}

	// Reading sysfs on every device query can stall the playback thread.
	private static long jackChecked;
	private static boolean jackPresent;
	private static synchronized boolean wiredJack() {
		long now = android.os.SystemClock.elapsedRealtime();
		if (jackChecked == 0 || now - jackChecked >= 250) {
			jackPresent = nativeWiredHeadset();
			jackChecked = now;
		}
		return jackPresent;
	}

	public boolean isWiredHeadsetOn() { return wiredJack(); }

	private static volatile int mLastStreamVolume;

	public void setStreamVolume(int streamType, int index, int flags) {
		int level = Math.max(0, Math.min(index, getStreamMaxVolume(streamType)));
		mLastStreamVolume = level;
		nativeSetStreamVolume(level);
	}

	private static boolean configuration(int id, boolean fallback) {
		try {
			return android.content.res.Resources.getSystem().getBoolean(id);
		} catch (android.content.res.Resources.NotFoundException absent) {
			return fallback;
		}
	}

	public boolean isVolumeFixed() {
		return configuration(com.android.internal.R.bool.config_useFixedVolume, false);
	}

	/* AOSP AudioManager.isStreamMute(): whether the stream is muted. ATL has the mute switch of the ALSA
	 * «Master» control for every stream; false without it */
	public boolean isStreamMute(int streamType) {
		return mStreamMuted || ((streamType == STREAM_RING || streamType == STREAM_NOTIFICATION)
		    && currentRingerMode != RINGER_MODE_NORMAL) || nativeIsStreamMute();
	}

	private volatile boolean mStreamMuted;

	/* AOSP AudioManager.adjustStreamVolume(): moves the volume index of the stream by one step in the given
	 * direction, or mutes/unmutes it. ATL has one volume for every stream, so this goes through
	 * setStreamVolume() and the mute is only remembered (isStreamMute()); no hardware mute is switched */
	public void adjustStreamVolume(int streamType, int direction, int flags) {
		switch (direction) {
		case ADJUST_RAISE:
			setStreamVolume(streamType, getStreamVolume(streamType) + 1, flags);
			break;
		case ADJUST_LOWER:
			setStreamVolume(streamType, getStreamVolume(streamType) - 1, flags);
			break;
		case ADJUST_MUTE:
			mStreamMuted = true;
			break;
		case ADJUST_UNMUTE:
			mStreamMuted = false;
			break;
		case ADJUST_TOGGLE_MUTE:
			mStreamMuted = !mStreamMuted;
			break;
		default:
			break;
		}
	}

	/* AOSP AudioManager.setStreamMute() (deprecated): remembered only, see adjustStreamVolume() */
	public void setStreamMute(int streamType, boolean state) {
		mStreamMuted = state;
	}

	/* ALSA has no Android stream types. Keep one weak key per player, with a
	 * stable id across pause/resume and immutable snapshots for listeners. */
	private static final Map<PlaybackOutput, AudioPlaybackConfiguration> playbackOutputs = new WeakHashMap<>();
	private static final List<PlaybackRegistration> playbackCallbacks = new ArrayList<>();

	static final class PlaybackOutput {
		private static final AtomicInteger nextId = new AtomicInteger(1);
		private final int id = nextId.getAndIncrement();
		private int stream, latencyMs;

		void configure(int streamType, int frames, int sampleRate) {
			stream = streamType;
			latencyMs = frames > 0 && sampleRate > 0
			    ? (int)Math.min(Integer.MAX_VALUE, (1000L * frames + sampleRate - 1) / sampleRate) : 0;
		}

		void update(AudioAttributes attributes, boolean active) {
			synchronized (playbackOutputs) {
				if (active) {
					AudioPlaybackConfiguration old = playbackOutputs.get(this);
					if (old != null && old.getAudioAttributes().equals(attributes))
						return;
					playbackOutputs.put(this, new AudioPlaybackConfiguration(id, attributes));
				} else if (playbackOutputs.remove(this) == null) {
					return;
				}
				// Queue changes in order even when two players run on different threads.
				for (PlaybackRegistration registration : playbackCallbacks) {
					List<AudioPlaybackConfiguration> snapshot = new ArrayList<>(playbackOutputs.values());
					registration.handler.post(() -> registration.callback.onPlaybackConfigChanged(snapshot));
				}
			}
		}
	}

	public List<AudioPlaybackConfiguration> getActivePlaybackConfigurations() {
		synchronized (playbackOutputs) {
			return new ArrayList<>(playbackOutputs.values());
		}
	}

	public boolean isMusicActive() {
		synchronized (playbackOutputs) {
			for (AudioPlaybackConfiguration config : playbackOutputs.values()) {
				if (AudioAttributes.toLegacyStreamType(config.getAudioAttributes()) == STREAM_MUSIC)
					return true;
			}
			return false;
		}
	}

	/* AOSP AudioService.setSpeakerphoneOn() -> AudioDeviceBroker.setSpeakerphoneOn(): the speaker is requested as
	 * the communication device (on) or the request is withdrawn (off); isSpeakerphoneOn(): the requested
	 * communication device is the speaker (AudioDeviceBroker.isDeviceOnForCommunication()) */
	public void setSpeakerphoneOn(boolean on) {
		if (on) {
			for (AudioDeviceInfo device : getAvailableCommunicationDevices()) {
				if (device.getType() == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER) {
					setCommunicationDevice(device);
					return;
				}
			}
		} else if (isSpeakerphoneOn()) {
			clearCommunicationDevice();
		}
	}

	public synchronized boolean isSpeakerphoneOn() {
		return mCommunicationDevice != null && mCommunicationDevice.getType() == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER;
	}

	public void setBluetoothScoOn(boolean on) {
		if (on) {
			for (AudioDeviceInfo device : getAvailableCommunicationDevices()) {
				if (device.getType() == AudioDeviceInfo.TYPE_BLUETOOTH_SCO) {
					setCommunicationDevice(device);
					return;
				}
			}
		} else if (isBluetoothScoOn()) {
			clearCommunicationDevice();
		}
	}

	public synchronized boolean isBluetoothScoOn() {
		return mCommunicationDevice != null && mCommunicationDevice.getType() == AudioDeviceInfo.TYPE_BLUETOOTH_SCO;
	}

	// SCO is usable only for headsets already connected through BlueZ.
	public void startBluetoothSco() {
		setBluetoothScoOn(true);
	}

	public void stopBluetoothSco() {
		setBluetoothScoOn(false);
	}

	/* AOSP AudioManager.isBluetoothScoAvailableOffCall(): the resource config_bluetooth_sco_off_call, true in AOSP's
	 * core/res/res/values/config.xml */
	public boolean isBluetoothScoAvailableOffCall() {
		return configuration(com.android.internal.R.bool.config_bluetooth_sco_off_call, true);
	}

	/* AOSP AudioManager.dispatchMediaKeyEvent() -> MediaSessionLegacyHelper.sendMediaButtonEvent(keyEvent, false)
	 * -> MediaSessionManager.dispatchMediaKeyEvent(keyEvent, false): to the media button session */
	public void dispatchMediaKeyEvent(android.view.KeyEvent keyEvent) {
		if (keyEvent == null) {
			android.util.Log.w("MediaSessionHelper", "Tried to send a null key event. Ignoring.");
			return;
		}
		new android.media.session.MediaSessionManager().dispatchMediaKeyEvent(keyEvent, false);
	}

	private static final int NUM_MODES = 8; // AOSP AudioSystem.NUM_MODES

	/* AOSP AudioService.setMode()/getMode(): the audio mode of the app (its SetModeDeathHandler), MODE_NORMAL
	 * without one. Invalid modes are ignored, MODE_CURRENT keeps the mode; MODE_IN_CALL, MODE_CALL_REDIRECT and
	 * MODE_COMMUNICATION_REDIRECT need MODIFY_PHONE_STATE (system apps only), MODE_CALL_SCREENING a policy
	 * that supports it (isCallScreeningModeSupported() is false): both are ignored. A change is dispatched to
	 * the OnModeChangedListeners (AudioService.dispatchMode()). Not done: AudioService's check after 6 s that
	 * an app in MODE_IN_COMMUNICATION plays or records (MSG_CHECK_MODE_FOR_UID) */
	private static int sMode = MODE_NORMAL;

	public void setMode(int mode) {
		if (mode < MODE_CURRENT || mode >= NUM_MODES) {
			android.util.Log.w("AudioService", "setMode() invalid mode: " + mode);
			return;
		}
		if (mode == MODE_CURRENT || mode == MODE_CALL_SCREENING || mode == MODE_IN_CALL
		    || mode == MODE_CALL_REDIRECT || mode == MODE_COMMUNICATION_REDIRECT) {
			return;
		}
		java.util.Map<OnModeChangedListener, java.util.concurrent.Executor> listeners;
		synchronized (AudioManager.class) {
			if (sMode == mode)
				return;
			sMode = mode;
		}
		synchronized (mModeChangedListeners) {
			listeners = new java.util.LinkedHashMap<>(mModeChangedListeners);
		}
		final int newMode = mode;
		for (final java.util.Map.Entry<OnModeChangedListener, java.util.concurrent.Executor> e : listeners.entrySet()) {
			e.getValue().execute(() -> e.getKey().onModeChanged(newMode));
		}
	}

	public int getMode() {
		synchronized (AudioManager.class) {
			return sMode;
		}
	}

	/* AOSP AudioService.setMicrophoneMute()/isMicrophoneMuted(): the system-wide microphone mute the app set
	 * (mMicMuteFromApi). ATL's recordings are not silenced by it */
	private static boolean sMicrophoneMute;

	public boolean isMicrophoneMute() {
		synchronized (AudioManager.class) {
			return sMicrophoneMute;
		}
	}

	public void setMicrophoneMute(boolean on) {
		synchronized (AudioManager.class) {
			sMicrophoneMute = on;
		}
	}

	/* AOSP AudioManager.generateAudioSessionId(): a new session id, > 0 (AudioSystem.newAudioSessionId()) */
	private static final java.util.concurrent.atomic.AtomicInteger sNextAudioSessionId = new java.util.concurrent.atomic.AtomicInteger(1);

	public int generateAudioSessionId() {
		return newAudioSessionId();
	}

	/* AudioSystem.newAudioSessionId(), also for AudioTrack's AUDIO_SESSION_ALLOCATE */
	static int newAudioSessionId() {
		return sNextAudioSessionId.getAndIncrement();
	}

	/* AOSP AudioManager.getDevices(): the audio devices of the requested direction. ATL has no audio policy, the
	 * devices are the default output (speaker) and input (microphone) the app plays on and records from, and the
	 * connected Bluetooth audio devices (AudioDeviceInventory): an A2DP output per A2DP sink, SCO output and input
	 * per connected headset */
	public AudioDeviceInfo[] getDevices(int flags) {
		java.util.ArrayList<AudioDeviceInfo> devices = new java.util.ArrayList<>();
		if ((flags & GET_DEVICES_OUTPUTS) != 0) {
			devices.add(new AudioDeviceInfo(1, AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, "default", true));
			if (isWiredHeadsetOn())
				devices.add(new AudioDeviceInfo(3, AudioDeviceInfo.TYPE_WIRED_HEADPHONES, "default", true));
			for (String[] d : BluetoothRoutes.a2dpSinks())
				devices.add(new AudioDeviceInfo(BluetoothRoutes.id(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, d[0]), AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, d[1], true, d[0]));
			for (String[] d : BluetoothRoutes.headsets())
				devices.add(new AudioDeviceInfo(BluetoothRoutes.id(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, d[0]), AudioDeviceInfo.TYPE_BLUETOOTH_SCO, d[1], true, d[0]));
		}
		if ((flags & GET_DEVICES_INPUTS) != 0) {
			devices.add(new AudioDeviceInfo(2, AudioDeviceInfo.TYPE_BUILTIN_MIC, "default", false));
			for (String[] d : BluetoothRoutes.headsets())
				devices.add(new AudioDeviceInfo(BluetoothRoutes.id(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, d[0]) + 1, AudioDeviceInfo.TYPE_BLUETOOTH_SCO, d[1], false, d[0]));
		}
		return devices.toArray(new AudioDeviceInfo[0]);
	}

	/* AOSP AudioManager.getParameters(): the audio HAL's values of the keys ("key=value;..."). ATL has no HAL,
	 * which answers as one that knows none of the keys: an empty string */
	public String getParameters(String keys) {
		return "";
	}

	/* AOSP AudioManager.getAudioDevicesForAttributes() (API 33): the output devices the audio policy routes the
	 * attributes to; ATL plays everything on the one default output */
	public java.util.List<AudioDeviceInfo> getAudioDevicesForAttributes(AudioAttributes attributes) {
		java.util.Objects.requireNonNull(attributes);
		return new java.util.ArrayList<>(java.util.Arrays.asList(getDevices(GET_DEVICES_OUTPUTS)));
	}

	/* AOSP AudioManager.registerAudioDeviceCallback(): a new callback hears of the devices that are there
	 * (onAudioDevicesAdded() on the handler's thread, else the main thread), then of Bluetooth audio devices that
	 * come and go (BluetoothRoutes); the speaker and microphone never change */
	private final java.util.HashSet<AudioDeviceCallback> mDeviceCallbacks = new java.util.HashSet<>();

	public void registerAudioDeviceCallback(final AudioDeviceCallback callback, Handler handler) {
		synchronized (mDeviceCallbacks) {
			if (callback == null || !mDeviceCallbacks.add(callback))
				return;
		}
		final AudioDeviceInfo[] devices = getDevices(GET_DEVICES_ALL);
		final Handler h = handler != null ? handler : new Handler(android.os.Looper.getMainLooper());
		BluetoothRoutes.addCallback(callback, h);
		h.post(new Runnable() {
			@Override
			public void run() {
				callback.onAudioDevicesAdded(devices);
			}
		});
	}

	/* AOSP AudioManager.unregisterAudioDeviceCallback(): the callback hears of no further device changes */
	public void unregisterAudioDeviceCallback(AudioDeviceCallback callback) {
		synchronized (mDeviceCallbacks) {
			mDeviceCallbacks.remove(callback);
		}
		BluetoothRoutes.removeCallback(callback);
	}

	/* AOSP AudioManager.AudioRecordingCallback */
	public static abstract class AudioRecordingCallback {
		public void onRecordingConfigChanged(java.util.List<AudioRecordingConfiguration> configs) {}
	}

	// A recording appears in the manager's process-wide list and in the
	// individual stream's callback. Never call app executors under the lock.
	private static final Map<RecordingMonitor, AudioRecordingConfiguration> recordings = new WeakHashMap<>();
	private static final List<AudioManager> recordingObservers = new ArrayList<>();
	private final Map<AudioRecordingCallback, Handler> recordingCallbacks = new java.util.IdentityHashMap<>();

	static final class RecordingMonitor {
		private final Map<AudioRecordingCallback, java.util.concurrent.Executor> clients = new java.util.IdentityHashMap<>();

		void register(java.util.concurrent.Executor executor, AudioRecordingCallback listener) {
			if (executor == null || listener == null)
				throw new IllegalArgumentException("Missing recording callback or executor");
			synchronized (recordings) {
				if (clients.containsKey(listener))
					throw new IllegalArgumentException("Recording callback already registered");
				clients.put(listener, executor);
			}
		}

		void unregister(AudioRecordingCallback listener) {
			synchronized (recordings) {
				if (clients.remove(listener) == null)
					throw new IllegalArgumentException("Recording callback not registered");
			}
		}

		AudioRecordingConfiguration current() {
			synchronized (recordings) {
				return recordings.get(this);
			}
		}

		void started(int session, int source, AudioFormat format) {
			AudioRecordingConfiguration config = new AudioRecordingConfiguration(-1, session, source,
			    format, format, 0, "", 0, false, source, new android.media.audiofx.AudioEffect.Descriptor[0],
			    new android.media.audiofx.AudioEffect.Descriptor[0]);
			Map<AudioRecordingCallback, java.util.concurrent.Executor> callbacks;
			synchronized (recordings) {
				if (recordings.containsKey(this))
					return;
				recordings.put(this, config);
				notifyRecordingObservers();
				if (clients.isEmpty())
					return;
				callbacks = new java.util.IdentityHashMap<>(clients);
			}
			for (Map.Entry<AudioRecordingCallback, java.util.concurrent.Executor> entry : callbacks.entrySet()) {
				entry.getValue().execute(() -> {
					synchronized (recordings) {
						if (clients.get(entry.getKey()) != entry.getValue() || recordings.get(this) != config)
							return;
					}
					entry.getKey().onRecordingConfigChanged(java.util.Collections.singletonList(config));
				});
			}
		}

		void stopped() {
			synchronized (recordings) {
				if (recordings.remove(this) != null)
					notifyRecordingObservers();
			}
		}

		void release() {
			synchronized (recordings) {
				clients.clear();
				stopped();
			}
		}
	}

	private static void notifyRecordingObservers() {
		for (AudioManager manager : recordingObservers) {
			for (Map.Entry<AudioRecordingCallback, Handler> entry : manager.recordingCallbacks.entrySet()) {
				AudioRecordingCallback observer = entry.getKey();
				List<AudioRecordingConfiguration> snapshot = new ArrayList<>(recordings.values());
				entry.getValue().post(() -> observer.onRecordingConfigChanged(snapshot));
			}
		}
	}

	public List<AudioRecordingConfiguration> getActiveRecordingConfigurations() {
		synchronized (recordings) {
			return new ArrayList<>(recordings.values());
		}
	}

	public void registerAudioRecordingCallback(AudioRecordingCallback cb, Handler handler) {
		if (cb == null)
			throw new IllegalArgumentException("Illegal null AudioRecordingCallback argument");
		synchronized (recordings) {
			if (recordingCallbacks.containsKey(cb))
				return;
			Looper looper = handler != null ? handler.getLooper() : Looper.myLooper();
			Handler delivery = new Handler(looper != null ? looper : Looper.getMainLooper());
			if (recordingCallbacks.isEmpty())
				recordingObservers.add(this);
			recordingCallbacks.put(cb, delivery);
		}
	}

	public void unregisterAudioRecordingCallback(AudioRecordingCallback cb) {
		if (cb == null)
			throw new IllegalArgumentException("Illegal null AudioRecordingCallback argument");
		synchronized (recordings) {
			Handler handler = recordingCallbacks.remove(cb);
			if (handler != null)
				handler.removeCallbacksAndMessages(null);
			if (recordingCallbacks.isEmpty())
				recordingObservers.remove(this);
		}
	}

	// A routing change is delivered only while the registration is live.
	static final class Routes {
		private Map<AudioRouting.OnRoutingChangedListener, Handler> listeners;

		synchronized void add(AudioRouting.OnRoutingChangedListener listener, Handler handler) {
			if (listener == null)
				return;
			if (listeners == null)
				listeners = new java.util.IdentityHashMap<>();
			if (!listeners.containsKey(listener)) {
				Looper looper = handler != null ? handler.getLooper() : Looper.myLooper();
				listeners.put(listener, new Handler(looper != null ? looper : Looper.getMainLooper()));
			}
		}

		synchronized void remove(AudioRouting.OnRoutingChangedListener listener) {
			if (listeners == null)
				return;
			Handler handler = listeners.remove(listener);
			if (handler != null)
				handler.removeCallbacksAndMessages(null);
		}

		synchronized void changed(AudioRouting route) {
			if (listeners != null)
				for (AudioRouting.OnRoutingChangedListener listener : listeners.keySet())
					listeners.get(listener).post(() -> listener.onRoutingChanged(route));
		}

		synchronized void release() {
			if (listeners != null) {
				for (Handler handler : listeners.values())
					handler.removeCallbacksAndMessages(null);
				listeners = null;
			}
		}
	}

	/* AOSP AudioManager.getAvailableCommunicationDevices()/getCommunicationDevice()/setCommunicationDevice():
	 * the devices usable for calls among the audio service's outputs (ATL: the speaker), the one in use (the
	 * speaker until another is chosen) and its change. The OnCommunicationDeviceChangedListeners are told of a
	 * change on their executor. */
	public interface OnCommunicationDeviceChangedListener {
		void onCommunicationDeviceChanged(AudioDeviceInfo device);
	}

	private AudioDeviceInfo mCommunicationDevice;
	private final java.util.Map<OnCommunicationDeviceChangedListener, java.util.concurrent.Executor> mCommunicationListeners = new java.util.LinkedHashMap<>();

	public java.util.List<AudioDeviceInfo> getAvailableCommunicationDevices() {
		return new java.util.ArrayList<>(java.util.Arrays.asList(getDevices(GET_DEVICES_OUTPUTS)));
	}

	public synchronized AudioDeviceInfo getCommunicationDevice() {
		return mCommunicationDevice != null ? mCommunicationDevice : getAvailableCommunicationDevices().get(0);
	}

	public boolean setCommunicationDevice(AudioDeviceInfo device) {
		java.util.Objects.requireNonNull(device);
		if (device.getId() == 0) {
			return false;
		}
		boolean available = false;
		for (AudioDeviceInfo d : getAvailableCommunicationDevices()) {
			available |= d.getId() == device.getId();
		}
		if (!available) {
			return false;
		}
		final AudioDeviceInfo chosen = device;
		java.util.Map<OnCommunicationDeviceChangedListener, java.util.concurrent.Executor> listeners;
		synchronized (this) {
			if (getCommunicationDevice().getId() == chosen.getId()) {
				mCommunicationDevice = chosen;
				return true;
			}
			mCommunicationDevice = chosen;
			listeners = new java.util.LinkedHashMap<>(mCommunicationListeners);
		}
		for (final java.util.Map.Entry<OnCommunicationDeviceChangedListener, java.util.concurrent.Executor> e : listeners.entrySet()) {
			e.getValue().execute(() -> e.getKey().onCommunicationDeviceChanged(chosen));
		}
		return true;
	}

	public void clearCommunicationDevice() {
		AudioDeviceInfo previous;
		java.util.Map<OnCommunicationDeviceChangedListener, java.util.concurrent.Executor> listeners;
		synchronized (this) {
			previous = mCommunicationDevice;
			if (previous == null)
				return;
			mCommunicationDevice = null;
			listeners = new java.util.LinkedHashMap<>(mCommunicationListeners);
		}
		if (!listeners.isEmpty()) {
			AudioDeviceInfo current = getCommunicationDevice();
			if (current.getId() != previous.getId())
				for (Map.Entry<OnCommunicationDeviceChangedListener, java.util.concurrent.Executor> entry : listeners.entrySet())
					entry.getValue().execute(() -> entry.getKey().onCommunicationDeviceChanged(current));
		}
	}

	public synchronized void addOnCommunicationDeviceChangedListener(java.util.concurrent.Executor executor, OnCommunicationDeviceChangedListener listener) {
		java.util.Objects.requireNonNull(executor);
		java.util.Objects.requireNonNull(listener);
		if (mCommunicationListeners.containsKey(listener)) {
			throw new IllegalArgumentException("attempt to call addOnCommunicationDeviceChangedListener() on a previously registered listener");
		}
		mCommunicationListeners.put(listener, executor);
	}

	public synchronized void removeOnCommunicationDeviceChangedListener(OnCommunicationDeviceChangedListener listener) {
		java.util.Objects.requireNonNull(listener);
		mCommunicationListeners.remove(listener);
	}

	public static abstract class AudioPlaybackCallback {
		public void onPlaybackConfigChanged(List<AudioPlaybackConfiguration> configs) {}
	}

	private static final class PlaybackRegistration {
		final AudioManager owner;
		final AudioPlaybackCallback callback;
		final Handler handler;

		PlaybackRegistration(AudioManager owner, AudioPlaybackCallback callback, Handler handler) {
			this.owner = owner;
			this.callback = callback;
			// A private handler lets unregister cancel only this registration's queued events.
			Looper looper = handler != null ? handler.getLooper() : Looper.myLooper();
			this.handler = new Handler(looper != null ? looper : Looper.getMainLooper());
		}
	}

	public void registerAudioPlaybackCallback(AudioPlaybackCallback cb, Handler handler) {
		if (cb == null) {
			throw new IllegalArgumentException("Illegal null AudioPlaybackCallback argument");
		}
		synchronized (playbackOutputs) {
			for (PlaybackRegistration registration : playbackCallbacks) {
				if (registration.owner == this && registration.callback == cb)
					return;
			}
			playbackCallbacks.add(new PlaybackRegistration(this, cb, handler));
		}
	}

	public void unregisterAudioPlaybackCallback(AudioPlaybackCallback cb) {
		if (cb == null) {
			throw new IllegalArgumentException("Illegal null AudioPlaybackCallback argument");
		}
		synchronized (playbackOutputs) {
			for (int i = 0; i < playbackCallbacks.size(); i++) {
				PlaybackRegistration registration = playbackCallbacks.get(i);
				if (registration.owner == this && registration.callback == cb) {
					playbackCallbacks.remove(i);
					registration.handler.removeCallbacksAndMessages(null);
					return;
				}
			}
		}
	}

	/* AOSP AudioManager.FX_KEY_CLICK: the standard key click sound */
	public static final int FX_KEY_CLICK = 0;

	private static final int NUM_SOUND_EFFECTS = 16;
	private static final int EFFECT_RATE = 16000;
	private static final int EFFECT_FRAMES = EFFECT_RATE / 32;

	// This runtime has no /system/media/audio/ui pack. Generate short, damped
	// button impulses locally, with a different timbre for the special keys.
	static short[] soundSample(int effect) {
		int[] resonance = {1100, 1350, 880, 950, 1250, 1400, 800, 650, 1050, 320, 740, 1160,
				1210, 1260, 1310, 1360};
		short[] samples = new short[EFFECT_FRAMES];
		double frequency = resonance[effect] * 2 * Math.PI / EFFECT_RATE;
		for (int i = 0; i < samples.length; i++) {
			double env = Math.exp(-7.0 * i / samples.length);
			samples[i] = (short)(env * (8500 * Math.sin(frequency * i) + 4000 * Math.sin(2.65 * frequency * i)));
		}
		return samples;
	}

	private static final class SoundEffects implements Runnable {
		private final short[][] samples = new short[NUM_SOUND_EFFECTS][];
		private Thread worker;
		private int pending = -1;
		private float volume;

		private short[] sample(int index) {
			if (samples[index] == null)
				samples[index] = soundSample(index);
			return samples[index];
		}

		synchronized void load() {
			for (int i = 0; i < samples.length; i++)
				sample(i);
		}

		synchronized void unload() {
			java.util.Arrays.fill(samples, null);
			pending = -1;
			worker = null;
			notifyAll();
		}

		// Keep PCM setup and writes off the UI thread. Coalesce repeat events if
		// the output is busy instead of playing a queue of stale clicks.
		synchronized void play(int effect, float gain) {
			pending = effect;
			volume = gain;
			if (worker == null) {
				worker = new Thread(this, "AudioManager-effects");
				worker.setDaemon(true);
				worker.start();
			} else {
				notifyAll();
			}
		}

		@Override public void run() {
			AudioTrack track = null;
			try {
				while (true) {
					short[] pcm;
					float gain;
					synchronized (this) {
						if (worker == Thread.currentThread() && pending == -1)
							wait(500);
						if (worker != Thread.currentThread())
							return;
						if (pending == -1) {
							worker = null;
							return;
						}
						pcm = sample(pending);
						gain = volume;
						pending = -1;
					}
					if (track == null) {
						track = new AudioTrack(STREAM_SYSTEM, EFFECT_RATE, AudioFormat.CHANNEL_OUT_MONO,
								AudioFormat.ENCODING_PCM_16BIT, EFFECT_FRAMES * 2, AudioTrack.MODE_STATIC);
						if (track.getState() == AudioTrack.STATE_UNINITIALIZED)
							return;
					} else {
						track.stop();
					}
					track.setVolume(gain);
					if (track.write(pcm, 0, pcm.length) == pcm.length)
						track.play();
				}
			} catch (InterruptedException e) {
				Thread.currentThread().interrupt();
			} finally {
				synchronized (this) {
					if (worker == Thread.currentThread()) worker = null;
				}
				if (track != null) track.release();
			}
		}
	}

	private static final SoundEffects effects = new SoundEffects();

	public void loadSoundEffects() {
		effects.load();
	}

	public void unloadSoundEffects() {
		effects.unload();
	}

	public void playSoundEffect(int effectType) {
		if (effectType < 0 || effectType >= NUM_SOUND_EFFECTS)
			return;
		android.content.Context app = android.app.ActivityThread.currentApplication();
		if (app != null && "1".equals(android.provider.Settings.System.getString(
				app.getContentResolver(), "sound_effects_enabled")))
			playSoundEffect(effectType, -1f);
	}

	public void playSoundEffect(int effectType, float volume) {
		if (effectType < 0 || effectType >= NUM_SOUND_EFFECTS || !(volume > 0 || volume == -1f)
				|| mStreamMuted || currentRingerMode != RINGER_MODE_NORMAL)
			return;
		// The shared output already applies the system volume. -1 selects -3 dB.
		effects.play(effectType, volume == -1f ? 0.707946f : Math.min(volume, 1f));
	}

	/* API 32 */
	private Spatializer spatializer;
	public synchronized Spatializer getSpatializer() {
		if (spatializer == null)
			spatializer = new Spatializer();
		return spatializer;
	}

	/* API 29/31: no compressed offload, all playback is decoded */
	public static boolean isOffloadedPlaybackSupported(AudioFormat format, AudioAttributes attributes) {
		return getPlaybackOffloadSupport(format, attributes) != PLAYBACK_OFFLOAD_NOT_SUPPORTED;
	}

	public static final int PLAYBACK_OFFLOAD_NOT_SUPPORTED = 0;

	public static int getPlaybackOffloadSupport(AudioFormat format, AudioAttributes attributes) {
		java.util.Objects.requireNonNull(format);
		java.util.Objects.requireNonNull(attributes);
		return PLAYBACK_OFFLOAD_NOT_SUPPORTED;
	}

	/* API 33: no output plays the format directly (no compressed passthrough or offload), as in
	 * isOffloadedPlaybackSupported() */
	public static final int DIRECT_PLAYBACK_NOT_SUPPORTED = 0;

	public static int getDirectPlaybackSupport(AudioFormat format, AudioAttributes attributes) {
		java.util.Objects.requireNonNull(format);
		java.util.Objects.requireNonNull(attributes);
		return DIRECT_PLAYBACK_NOT_SUPPORTED;
	}

	/* AOSP AudioManager.getDirectProfilesForAttributes() (API 33): AudioSystem lists the direct output profiles of the
	 * audio policy; ATL's PulseAudio output has none (see getDirectPlaybackSupport()), so the list is empty */
	public @android.annotation.NonNull java.util.List<AudioProfile> getDirectProfilesForAttributes(@android.annotation.NonNull AudioAttributes attributes) {
		java.util.Objects.requireNonNull(attributes);
		return new java.util.ArrayList<>();
	}

	/* API 28 */
	public int getStreamMinVolume(int streamType) {
		if (!publicStream(streamType)) throw new IllegalArgumentException("Invalid stream type " + streamType);
		return 0;
	}

	public static final int RINGER_MODE_SILENT = 0;
	public static final int RINGER_MODE_VIBRATE = 1;
	public static final int RINGER_MODE_NORMAL = 2;
	private static final int RINGER_MODE_MAX = RINGER_MODE_NORMAL;

	public void setRingerMode(int mode) {
		if (mode < 0 || mode > RINGER_MODE_MAX || mode == currentRingerMode)
			return;
		currentRingerMode = mode;
		broadcast(new android.content.Intent(RINGER_MODE_CHANGED_ACTION).putExtra(EXTRA_RINGER_MODE, mode));
	}

	/* AOSP AudioManager.adjustVolume()/adjustSuggestedStreamVolume(): MediaSessionLegacyHelper.sendAdjustVolumeBy()
	 * adjusts the stream the media session service picks. ATL has one volume for every stream
	 * (adjustStreamVolume()), so the stream choice makes no difference */
	public void adjustVolume(int direction, int flags) {
		adjustStreamVolume(STREAM_MUSIC, direction, flags);
	}

	public void adjustSuggestedStreamVolume(int direction, int suggestedStreamType, int flags) {
		adjustStreamVolume(suggestedStreamType == USE_DEFAULT_STREAM_TYPE ? STREAM_MUSIC : suggestedStreamType, direction, flags);
	}

	/* AOSP AudioManager.setWiredHeadsetOn(): deprecated, empty body */
	@Deprecated
	public void setWiredHeadsetOn(boolean on) {}

	/* AOSP AudioManager.isHapticPlaybackSupported() -> AudioSystem: whether the audio HAL has an output with
	 * haptic channels. A desktop has none */
	public static boolean isHapticPlaybackSupported() {
		return false;
	}

	/* AOSP AudioManager.setAllowedCapturePolicy()/getAllowedCapturePolicy(): AudioService keeps the policy of the
	 * app's uid, ALLOW_CAPTURE_BY_ALL until it is set */
	private int mAllowedCapturePolicy = AudioAttributes.ALLOW_CAPTURE_BY_ALL;

	public void setAllowedCapturePolicy(int capturePolicy) {
		mAllowedCapturePolicy = capturePolicy;
	}

	public int getAllowedCapturePolicy() {
		return mAllowedCapturePolicy;
	}

	/* AOSP AudioManager.OnModeChangedListener, add/removeOnModeChangedListener() (CallbackUtil.addListener()/
	 * removeListener()); setMode() tells them of a change on their executor */
	public interface OnModeChangedListener {
		void onModeChanged(int mode);
	}

	private final java.util.LinkedHashMap<OnModeChangedListener, java.util.concurrent.Executor> mModeChangedListeners = new java.util.LinkedHashMap<>();

	public void addOnModeChangedListener(java.util.concurrent.Executor executor, OnModeChangedListener listener) {
		java.util.Objects.requireNonNull(executor);
		java.util.Objects.requireNonNull(listener);
		synchronized (mModeChangedListeners) {
			if (mModeChangedListeners.containsKey(listener)) {
				throw new IllegalArgumentException("attempt to call addOnModeChangedListener"
				                                   + "on a previously registered listener");
			}
			mModeChangedListeners.put(listener, executor);
		}
	}

	public void removeOnModeChangedListener(OnModeChangedListener listener) {
		java.util.Objects.requireNonNull(listener);
		synchronized (mModeChangedListeners) {
			if (mModeChangedListeners.remove(listener) == null) {
				throw new IllegalArgumentException("attempt to call removeOnModeChangedListener"
				                                   + " on an unregistered listener");
			}
		}
	}

	/* AOSP AudioManager.getMicrophones(): AudioSystem.getMicrophones() asks the audio HAL for microphone
	 * characteristics. ATL has no HAL, which takes AOSP's fallback (addMicrophonesFromAudioDeviceInfo() with
	 * microphoneInfoFromAudioDeviceInfo()): one MicrophoneInfo with unknown characteristics per input device of
	 * getDevices() except TYPE_TELEPHONY. The port name is the device's product name; the port type is the
	 * internal device of TYPE_BUILTIN_MIC (AUDIO_DEVICE_IN_BUILTIN_MIC), ATL's only input */
	public java.util.List<MicrophoneInfo> getMicrophones() throws java.io.IOException {
		java.util.ArrayList<MicrophoneInfo> microphones = new java.util.ArrayList<MicrophoneInfo>();
		for (AudioDeviceInfo deviceInfo : getDevices(GET_DEVICES_INPUTS)) {
			int deviceType = deviceInfo.getType();
			if (deviceType == AudioDeviceInfo.TYPE_TELEPHONY) {
				continue;
			}
			int micLocation = (deviceType == AudioDeviceInfo.TYPE_BUILTIN_MIC) ? MicrophoneInfo.LOCATION_MAINBODY
			                  : deviceType == AudioDeviceInfo.TYPE_UNKNOWN ? MicrophoneInfo.LOCATION_UNKNOWN
			                  : MicrophoneInfo.LOCATION_PERIPHERAL;
			MicrophoneInfo microphone = new MicrophoneInfo(
			    deviceInfo.getProductName().toString() + deviceInfo.getId(),
			    0x80000004 /* AUDIO_DEVICE_IN_BUILTIN_MIC */, deviceInfo.getAddress(), micLocation,
			    MicrophoneInfo.GROUP_UNKNOWN, MicrophoneInfo.INDEX_IN_THE_GROUP_UNKNOWN,
			    MicrophoneInfo.POSITION_UNKNOWN, MicrophoneInfo.ORIENTATION_UNKNOWN,
			    new java.util.ArrayList<android.util.Pair<Float, Float>>(),
			    new java.util.ArrayList<android.util.Pair<Integer, Integer>>(),
			    MicrophoneInfo.SENSITIVITY_UNKNOWN, MicrophoneInfo.SPL_UNKNOWN,
			    MicrophoneInfo.SPL_UNKNOWN, MicrophoneInfo.DIRECTIONALITY_UNKNOWN);
			microphone.setId(deviceInfo.getId());
			microphones.add(microphone);
		}
		return microphones;
	}

	/* AOSP AudioManager.registerMediaButtonEventReceiver()/unregisterMediaButtonEventReceiver() (deprecated):
	 * through MediaSessionLegacyHelper, which keeps an active MediaSession per PendingIntent that forwards the
	 * media buttons to it. The context is the application's (AOSP: the AudioManager's context) */
	@Deprecated
	public void registerMediaButtonEventReceiver(android.content.ComponentName eventReceiver) {
		if (eventReceiver == null) {
			return;
		}
		android.content.Context context = android.app.ActivityThread.currentApplication();
		if (!eventReceiver.getPackageName().equals(context.getPackageName())) {
			android.util.Log.e("AudioManager", "registerMediaButtonEventReceiver() error: "
			                                   + "receiver and context package names don't match");
			return;
		}
		android.content.Intent mediaButtonIntent = new android.content.Intent(android.content.Intent.ACTION_MEDIA_BUTTON);
		mediaButtonIntent.setComponent(eventReceiver);
		android.app.PendingIntent pi = android.app.PendingIntent.getBroadcast(context, 0, mediaButtonIntent,
		                                                                      android.app.PendingIntent.FLAG_IMMUTABLE);
		registerMediaButtonIntent(pi, eventReceiver);
	}

	@Deprecated
	public void registerMediaButtonEventReceiver(android.app.PendingIntent eventReceiver) {
		if (eventReceiver == null) {
			return;
		}
		registerMediaButtonIntent(eventReceiver, null);
	}

	public void registerMediaButtonIntent(android.app.PendingIntent pi, android.content.ComponentName eventReceiver) {
		if (pi == null) {
			android.util.Log.e("AudioManager", "Cannot call registerMediaButtonIntent() with a null parameter");
			return;
		}
		android.content.Context context = android.app.ActivityThread.currentApplication();
		android.media.session.MediaSessionLegacyHelper helper = android.media.session.MediaSessionLegacyHelper.getHelper(context);
		helper.addMediaButtonListener(pi, eventReceiver, context);
	}

	@Deprecated
	public void unregisterMediaButtonEventReceiver(android.content.ComponentName eventReceiver) {
		if (eventReceiver == null) {
			return;
		}
		android.content.Context context = android.app.ActivityThread.currentApplication();
		android.content.Intent mediaButtonIntent = new android.content.Intent(android.content.Intent.ACTION_MEDIA_BUTTON);
		mediaButtonIntent.setComponent(eventReceiver);
		android.app.PendingIntent pi = android.app.PendingIntent.getBroadcast(context, 0, mediaButtonIntent,
		                                                                      android.app.PendingIntent.FLAG_IMMUTABLE);
		unregisterMediaButtonIntent(pi);
	}

	@Deprecated
	public void unregisterMediaButtonEventReceiver(android.app.PendingIntent eventReceiver) {
		if (eventReceiver == null) {
			return;
		}
		unregisterMediaButtonIntent(eventReceiver);
	}

	public void unregisterMediaButtonIntent(android.app.PendingIntent pi) {
		android.media.session.MediaSessionLegacyHelper helper =
		    android.media.session.MediaSessionLegacyHelper.getHelper(android.app.ActivityThread.currentApplication());
		helper.removeMediaButtonListener(pi);
	}

	@Deprecated public void registerRemoteControlClient(RemoteControlClient client) {
		if (client != null && client.getRcMediaIntent() != null)
			client.registerWithSession(android.media.session.MediaSessionLegacyHelper.getHelper(android.app.ActivityThread.currentApplication()));
	}

	@Deprecated public void unregisterRemoteControlClient(RemoteControlClient client) {
		if (client != null && client.getRcMediaIntent() != null)
			client.unregisterWithSession(android.media.session.MediaSessionLegacyHelper.getHelper(android.app.ActivityThread.currentApplication()));
	}

	// The host master volume is indexed linearly from 0 to 100. Report
	// relative gain, with negative infinity at the silent endpoint.
	public float getStreamVolumeDb(int stream, int index, int device) {
		if (!publicStream(stream) || index < getStreamMinVolume(stream) || index > getStreamMaxVolume(stream))
			throw new IllegalArgumentException("Invalid stream or index");
		if (device <= AudioDeviceInfo.TYPE_UNKNOWN || device > AudioDeviceInfo.TYPE_MULTICHANNEL_GROUP
		    || device == AudioDeviceInfo.TYPE_BUILTIN_MIC || device == AudioDeviceInfo.TYPE_FM_TUNER
		    || device == AudioDeviceInfo.TYPE_TV_TUNER || device == AudioDeviceInfo.TYPE_ECHO_REFERENCE)
			throw new IllegalArgumentException("Invalid output device");
		return (float)(20 * Math.log10((double)index / getStreamMaxVolume(stream)));
	}

	private static boolean publicStream(int stream) {
		return (stream >= STREAM_VOICE_CALL && stream <= STREAM_NOTIFICATION)
		    || stream == STREAM_DTMF || stream == STREAM_ACCESSIBILITY;
	}

	// Expose groups by the equivalent legacy stream. All map to the same
	// ALSA master control, with separate ring and notification mute policy.
	public int getVolumeGroupIdForAttributes(AudioAttributes attributes) {
		return AudioAttributes.toLegacyStreamType(java.util.Objects.requireNonNull(attributes));
	}

	public void adjustVolumeGroupVolume(int group, int direction, int flags) {
		if (group < 0 || group > STREAM_ACCESSIBILITY)
			throw new IllegalArgumentException(Integer.toString(group));
		adjustStreamVolume(group, direction, flags);
	}

	public boolean isVolumeGroupMuted(int group) {
		if (group < 0 || group > STREAM_ACCESSIBILITY)
			throw new IllegalArgumentException(Integer.toString(group));
		return isStreamMute(group);
	}

	public java.util.Set<Integer> getSupportedDeviceTypes(int direction) {
		if (direction != GET_DEVICES_INPUTS && direction != GET_DEVICES_OUTPUTS)
			throw new IllegalArgumentException(Integer.toString(direction));
		java.util.Set<Integer> types = new java.util.HashSet<>();
		for (AudioDeviceInfo device : getDevices(direction))
			types.add(device.getType());
		return types;
	}

	public int getAudioHwSyncForSession(int sessionId) {
		throw new UnsupportedOperationException("No hardware A/V sync on ALSA");
	}

	// Android's preferred mixers require a selectable hardware profile.
	// The host PCM sink has only its fixed, mixed output.
	private final Map<OnPreferredMixerAttributesChangedListener, java.util.concurrent.Executor> mixerListeners =
	    new java.util.IdentityHashMap<>();

	public synchronized void addOnPreferredMixerAttributesChangedListener(java.util.concurrent.Executor executor,
	    OnPreferredMixerAttributesChangedListener listener) {
		java.util.Objects.requireNonNull(executor);
		java.util.Objects.requireNonNull(listener);
		if (mixerListeners.containsKey(listener))
			throw new IllegalArgumentException("Listener already registered");
		mixerListeners.put(listener, executor);
	}

	public synchronized void removeOnPreferredMixerAttributesChangedListener(OnPreferredMixerAttributesChangedListener listener) {
		if (mixerListeners.remove(java.util.Objects.requireNonNull(listener)) == null)
			throw new IllegalArgumentException("Listener not registered");
	}

	public List<AudioMixerAttributes> getSupportedMixerAttributes(AudioDeviceInfo device) {
		java.util.Objects.requireNonNull(device);
		return java.util.Collections.emptyList();
	}

	public AudioMixerAttributes getPreferredMixerAttributes(AudioAttributes attributes, AudioDeviceInfo device) {
		java.util.Objects.requireNonNull(attributes);
		java.util.Objects.requireNonNull(device);
		return null;
	}

	public boolean setPreferredMixerAttributes(AudioAttributes attributes, AudioDeviceInfo device, AudioMixerAttributes mixer) {
		java.util.Objects.requireNonNull(attributes);
		java.util.Objects.requireNonNull(device);
		java.util.Objects.requireNonNull(mixer);
		return false;
	}

	public boolean clearPreferredMixerAttributes(AudioAttributes attributes, AudioDeviceInfo device) {
		java.util.Objects.requireNonNull(attributes);
		java.util.Objects.requireNonNull(device);
		return false;
	}

	private static volatile int currentRingerMode = RINGER_MODE_NORMAL;
	private static final int[] vibrateSettings = { VIBRATE_SETTING_ONLY_SILENT, VIBRATE_SETTING_ONLY_SILENT };

	@Deprecated public int getVibrateSetting(int type) {
		synchronized (vibrateSettings) {
			return type < 0 || type >= vibrateSettings.length ? VIBRATE_SETTING_OFF : vibrateSettings[type];
		}
	}

	@Deprecated public void setVibrateSetting(int type, int setting) {
		synchronized (vibrateSettings) {
			if (type < 0 || type >= vibrateSettings.length || setting < VIBRATE_SETTING_OFF
			    || setting > VIBRATE_SETTING_ONLY_SILENT || vibrateSettings[type] == setting)
				return;
			vibrateSettings[type] = setting;
		}
		broadcast(new android.content.Intent(VIBRATE_SETTING_CHANGED_ACTION)
		    .putExtra(EXTRA_VIBRATE_TYPE, type).putExtra(EXTRA_VIBRATE_SETTING, setting));
	}

	@Deprecated public boolean shouldVibrate(int type) {
		switch (getVibrateSetting(type)) {
			case VIBRATE_SETTING_ON: return getRingerMode() != RINGER_MODE_SILENT;
			case VIBRATE_SETTING_ONLY_SILENT: return getRingerMode() == RINGER_MODE_VIBRATE;
			default: return false;
		}
	}

	private static void broadcast(android.content.Intent intent) {
		android.content.Context app = android.app.ActivityThread.currentApplication();
		if (app != null)
			app.sendBroadcast(intent);
	}

	// User preferences are independent of the PCM port's actual capabilities.
	// Installs without WRITE_SETTINGS cannot change either global setting.
	private static final String SURROUND_MODE = "encoded_surround_output";
	private static final String SURROUND_FORMATS = "encoded_surround_output_enabled_formats";

	private static android.content.ContentResolver surroundWriter() {
		android.content.Context app = android.app.ActivityThread.currentApplication();
		if (app == null || !android.provider.Settings.System.canWrite(app))
			throw new SecurityException(android.Manifest.permission.WRITE_SETTINGS);
		return app.getContentResolver();
	}

	public int getEncodedSurroundMode() {
		android.content.Context app = android.app.ActivityThread.currentApplication();
		if (app == null)
			return ENCODED_SURROUND_OUTPUT_AUTO;
		int mode = android.provider.Settings.Global.getInt(app.getContentResolver(), SURROUND_MODE,
				ENCODED_SURROUND_OUTPUT_AUTO);
		return mode >= ENCODED_SURROUND_OUTPUT_AUTO && mode <= ENCODED_SURROUND_OUTPUT_MANUAL
				? mode : ENCODED_SURROUND_OUTPUT_UNKNOWN;
	}

	public boolean setEncodedSurroundMode(int mode) {
		if (mode < ENCODED_SURROUND_OUTPUT_AUTO || mode > ENCODED_SURROUND_OUTPUT_MANUAL)
			return false;
		return android.provider.Settings.Global.putInt(surroundWriter(), SURROUND_MODE, mode);
	}

	private static boolean surroundEncoding(int format) {
		switch (format) {
			case AudioFormat.ENCODING_AC3:
			case AudioFormat.ENCODING_E_AC3:
			case AudioFormat.ENCODING_DTS:
			case AudioFormat.ENCODING_DTS_HD:
			case AudioFormat.ENCODING_AAC_LC:
			case AudioFormat.ENCODING_DOLBY_TRUEHD:
			case AudioFormat.ENCODING_AC4:
			case AudioFormat.ENCODING_AC4_L4:
			case AudioFormat.ENCODING_E_AC3_JOC:
			case AudioFormat.ENCODING_DOLBY_MAT:
			case AudioFormat.ENCODING_MPEGH_BL_L3:
			case AudioFormat.ENCODING_MPEGH_BL_L4:
			case AudioFormat.ENCODING_MPEGH_LC_L3:
			case AudioFormat.ENCODING_MPEGH_LC_L4:
			case AudioFormat.ENCODING_DTS_UHD_P1:
			case AudioFormat.ENCODING_DRA:
			case AudioFormat.ENCODING_DTS_HD_MA:
			case AudioFormat.ENCODING_DTS_UHD_P2: return true;
			default: return false;
		}
	}

	static java.util.Set<Integer> surroundFormats(String value) {
		java.util.Set<Integer> formats = new java.util.LinkedHashSet<>();
		if (value != null && !value.isEmpty()) {
			for (String item : value.split(",")) {
				try {
					int format = Integer.parseInt(item.trim());
					if (surroundEncoding(format)) formats.add(format);
				} catch (NumberFormatException ignored) {
					// Keep valid entries when the preference was edited by hand.
				}
			}
		}
		return formats;
	}

	public boolean isSurroundFormatEnabled(int format) {
		if (!surroundEncoding(format))
			return false;
		android.content.Context app = android.app.ActivityThread.currentApplication();
		return app != null && surroundFormats(android.provider.Settings.Global.getString(
				app.getContentResolver(), SURROUND_FORMATS)).contains(format);
	}

	public boolean setSurroundFormatEnabled(int format, boolean enabled) {
		if (!surroundEncoding(format))
			return false;
		android.content.ContentResolver resolver = surroundWriter();
		synchronized (AudioManager.class) {
			java.util.Set<Integer> formats = surroundFormats(android.provider.Settings.Global.getString(
					resolver, SURROUND_FORMATS));
			if (enabled) formats.add(format);
			else formats.remove(format);
			return android.provider.Settings.Global.putString(resolver, SURROUND_FORMATS, android.text.TextUtils.join(",", formats));
		}
	}

    /* AOSP 16 API; no backing hardware/service in ATL */
    public int getRouting(int arg0) { return -1; }
    /* AOSP 16 API; no backing hardware/service in ATL */
    public boolean isCallScreeningModeSupported() { return false; }
	public boolean isRampingRingerEnabled() {
		android.content.Context app = android.app.ActivityThread.currentApplication();
		return app != null && android.provider.Settings.System.getInt(
		    app.getContentResolver(), "apply_ramping_ringer", 0) != 0;
	}
	@Deprecated public boolean registerRemoteController(RemoteController controller) {
		if (controller == null) return false;
		controller.startListeningToSessions();
		return true;
	}
    /* AOSP 16 API; no backing hardware/service in ATL */
    public void setBluetoothA2dpOn(boolean arg0) {  }
    /* AOSP 16 API; no backing hardware/service in ATL */
    public void setRouting(int arg0, int arg1, int arg2) {  }
	// Deprecated since API 23. Android keeps this diagnostic and leaves audio focus alone.
	@Deprecated public void setStreamSolo(int streamType, boolean state) {
		android.util.Log.w("AudioManager", "setStreamSolo has been deprecated. Do not use.");
	}
	@Deprecated public void unregisterRemoteController(RemoteController controller) {
		if (controller != null) controller.stopListeningToSessions();
	}

    /* AOSP 16 API; no backing hardware/service in ATL */
    public static interface OnPreferredMixerAttributesChangedListener {
        void onPreferredMixerAttributesChanged(android.media.AudioAttributes arg0, android.media.AudioDeviceInfo arg1, android.media.AudioMixerAttributes arg2);
    }
}
