package android.media;

import android.content.Context;
import android.media.metrics.LogSessionId;
import android.os.Handler;
import android.os.Looper;
import android.os.PersistableBundle;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Executor;
import android.view.Surface;
import java.io.File;
import java.io.FileDescriptor;
import java.io.IOException;

/*
 * Sound recording like AOSP's MediaRecorder: the microphone (ALSA, in the Flatpak PulseAudio) encoded and muxed
 * and an optional camera or surface video track by FFmpeg (android_media_MediaRecorder.c).
 */
public class MediaRecorder implements AudioRouting, MicrophoneDirection, AudioRecordingMonitor {
	public final class AudioSource {
		private AudioSource() {}
		public static final int DEFAULT = 0;
		public static final int MIC = 1;
		public static final int VOICE_UPLINK = 2;
		public static final int VOICE_DOWNLINK = 3;
		public static final int VOICE_CALL = 4;
		public static final int CAMCORDER = 5;
		public static final int VOICE_RECOGNITION = 6;
		public static final int VOICE_COMMUNICATION = 7;
		public static final int REMOTE_SUBMIX = 8;
		public static final int UNPROCESSED = 9;
		public static final int VOICE_PERFORMANCE = 10;
	}

	public final class VideoSource {
		private VideoSource() {}
		public static final int DEFAULT = 0;
		public static final int CAMERA = 1;
		public static final int SURFACE = 2;
	}

	public final class OutputFormat {
		private OutputFormat() {}
		public static final int DEFAULT = 0;
		public static final int THREE_GPP = 1;
		public static final int MPEG_4 = 2;
		public static final int RAW_AMR = 3;
		public static final int AMR_NB = 3;
		public static final int AMR_WB = 4;
		public static final int AAC_ADIF = 5;
		public static final int AAC_ADTS = 6;
		public static final int MPEG_2_TS = 8;
		public static final int WEBM = 9;
		public static final int HEIF = 10;
		public static final int OGG = 11;
	}

	public final class AudioEncoder {
		private AudioEncoder() {}
		public static final int DEFAULT = 0;
		public static final int AMR_NB = 1;
		public static final int AMR_WB = 2;
		public static final int AAC = 3;
		public static final int HE_AAC = 4;
		public static final int AAC_ELD = 5;
		public static final int VORBIS = 6;
		public static final int OPUS = 7;
	}

	public final class VideoEncoder {
		private VideoEncoder() {}
		public static final int DEFAULT = 0;
		public static final int H263 = 1;
		public static final int H264 = 2;
		public static final int MPEG_4_SP = 3;
		public static final int VP8 = 4;
		public static final int HEVC = 5;
		public static final int VP9 = 6;
		public static final int DOLBY_VISION = 7;
		public static final int AV1 = 8;
	}

	public static final class MetricsConstants {
		private MetricsConstants() {}
		public static final String AUDIO_BITRATE = "android.media.mediarecorder.audio-bitrate";
		public static final String AUDIO_CHANNELS = "android.media.mediarecorder.audio-channels";
		public static final String AUDIO_SAMPLERATE = "android.media.mediarecorder.audio-samplerate";
		public static final String AUDIO_TIMESCALE = "android.media.mediarecorder.audio-timescale";
		public static final String CAPTURE_FPS = "android.media.mediarecorder.capture-fps";
		public static final String CAPTURE_FPS_ENABLE = "android.media.mediarecorder.capture-fpsenable";
		public static final String FRAMERATE = "android.media.mediarecorder.frame-rate";
		public static final String HEIGHT = "android.media.mediarecorder.height";
		public static final String MOVIE_TIMESCALE = "android.media.mediarecorder.movie-timescale";
		public static final String ROTATION = "android.media.mediarecorder.rotation";
		public static final String VIDEO_BITRATE = "android.media.mediarecorder.video-bitrate";
		public static final String VIDEO_IFRAME_INTERVAL = "android.media.mediarecorder.video-iframe-interval";
		public static final String VIDEO_LEVEL = "android.media.mediarecorder.video-encoder-level";
		public static final String VIDEO_PROFILE = "android.media.mediarecorder.video-encoder-profile";
		public static final String VIDEO_TIMESCALE = "android.media.mediarecorder.video-timescale";
		public static final String WIDTH = "android.media.mediarecorder.width";
	}

	public static final int MEDIA_RECORDER_ERROR_UNKNOWN = 1;
	public static final int MEDIA_ERROR_SERVER_DIED = 100;
	public static final int MEDIA_RECORDER_INFO_UNKNOWN = 1;
	public static final int MEDIA_RECORDER_INFO_MAX_DURATION_REACHED = 800;
	public static final int MEDIA_RECORDER_INFO_MAX_FILESIZE_REACHED = 801;
	public static final int MEDIA_RECORDER_INFO_MAX_FILESIZE_APPROACHING = 802;
	public static final int MEDIA_RECORDER_INFO_NEXT_OUTPUT_FILE_STARTED = 803;

	public interface OnErrorListener {
		void onError(MediaRecorder mr, int what, int extra);
	}

	public interface OnInfoListener {
		void onInfo(MediaRecorder mr, int what, int extra);
	}

	public MediaRecorder() {}
	public MediaRecorder(Context context) {}

	private int audioSource = -1;
	private int videoSource = -1;
	private int outputFormat;
	private int audioEncoder;
	private int samplingRate;
	private int channels = 1;
	private int bitRate;
	private String path;
	private FileDescriptor fd;
	private long recorder;
	private volatile boolean started;
	private volatile boolean paused;
	private final Object lifecycle = new Object();
	private final int sessionId = AudioManager.newAudioSessionId();
	private final AudioManager.RecordingMonitor monitor = new AudioManager.RecordingMonitor();
	private final AudioManager.Routes routes = new AudioManager.Routes();
	private AudioDeviceInfo preferred;
	private LogSessionId logSessionId = LogSessionId.LOG_SESSION_ID_NONE;
	private double captureRate;
	private String location;
	private boolean privacySensitive;
	private final Looper looper = Looper.myLooper();
	private Handler events;
	private volatile OnErrorListener errorListener;
	private volatile OnInfoListener infoListener;
	private volatile boolean pendingError;
	private int maxDuration;
	private long maxSize, lastStartMs, recordedMs;
	private boolean warned;

	/* AOSP StagefrightRecorder's defaults for a video track */
	private int videoEncoder;
	private int videoWidth = 176, videoHeight = 144, videoFrameRate = 30, videoBitRate = 192000;
	private int orientationHint;
	private android.hardware.Camera camera;
	private Surface inputSurface; // a PersistentSurface of setInputSurface()
	private ImageReader videoInput; // the consumer of the video source's frames
	private java.util.concurrent.ExecutorService videoThread;

	private static native long nativePrepare(String path, int fd, int outputFormat, boolean audio, int audioEncoder, int samplingRate, int channels, int bitRate,
	                                         String videoMime, int width, int height, int frameRate, int videoBitRate, int orientation);
	private static native long nativePrepareConfigured(String path, int fd, int outputFormat, boolean audio, int audioEncoder,
	    int samplingRate, int channels, int bitRate, String videoMime, int width, int height, int frameRate, int videoBitRate,
	    int orientation, String location, double captureRate);
	private static native long nativeOutputSize(long recorder);
	private static native int nativeWriteVideo(long recorder, long hardwareBuffer, java.nio.ByteBuffer[] planes, int[] rowStrides, int[] pixelStrides, int width, int height, long timestampNs);
	private static native void nativeStart(long recorder);
	private static native void nativePause(long recorder, boolean paused);
	private static native int nativeGetMaxAmplitude(long recorder);
	private static native boolean nativeStop(long recorder);

	public void setAudioSource(int audioSource) {
		this.audioSource = audioSource;
		privacySensitive = audioSource == AudioSource.CAMCORDER || audioSource == AudioSource.VOICE_COMMUNICATION;
	}

	/* AOSP StagefrightRecorder::setVideoSource(): DEFAULT is the camera */
	public void setVideoSource(int videoSource) {
		this.videoSource = videoSource == VideoSource.DEFAULT ? VideoSource.CAMERA : videoSource;
	}

	public void setOutputFormat(int outputFormat) {
		this.outputFormat = outputFormat;
	}

	public void setAudioEncoder(int audioEncoder) {
		this.audioEncoder = audioEncoder;
	}

	public void setVideoEncoder(int videoEncoder) {
		this.videoEncoder = videoEncoder;
	}

	/* MediaRecorder.VideoEncoder as the encoder's type; DEFAULT as AOSP's setDefaultVideoEncoderIfNecessary(): VP8 for
	 * WebM, else the codec of the camera's QUALITY_LOW profile, which is H.264 in ATL's profiles */
	private String videoMime(int encoder) {
		if (encoder == VideoEncoder.DEFAULT && outputFormat == OutputFormat.WEBM)
			return MediaFormat.MIMETYPE_VIDEO_VP8;
		switch (encoder) {
			case VideoEncoder.H263:
				return MediaFormat.MIMETYPE_VIDEO_H263;
			case VideoEncoder.MPEG_4_SP:
				return MediaFormat.MIMETYPE_VIDEO_MPEG4;
			case VideoEncoder.VP8:
				return MediaFormat.MIMETYPE_VIDEO_VP8;
			case VideoEncoder.HEVC:
				return MediaFormat.MIMETYPE_VIDEO_HEVC;
			case 6: /* VP9 */
				return MediaFormat.MIMETYPE_VIDEO_VP9;
			case 8: /* AV1 */
				return MediaFormat.MIMETYPE_VIDEO_AV1;
			default:
				return MediaFormat.MIMETYPE_VIDEO_AVC;
		}
	}

	/* AOSP MediaRecorder.setVideoEncodingProfileLevel(): the checks, then setParameter() for the video encoder; ATL's
	 * encoders take their default profile */
	public void setVideoEncodingProfileLevel(int profile, int level) {
		if (profile < 0) {
			throw new IllegalArgumentException("Video encoding profile is not positive");
		}
		if (level < 0) {
			throw new IllegalArgumentException("Video encoding level is not positive");
		}
	}

	/* AOSP MediaRecorder.setCamera() (deprecated): hands the camera to the native recorder, used for a CAMERA video
	 * source; its preview frames are recorded */
	public void setCamera(android.hardware.Camera c) {
		camera = c;
	}

	/* AOSP MediaRecorder.getSurface(): the input surface of a recorder prepared with VIDEO_SOURCE_SURFACE, else
	 * IllegalStateException */
	public Surface getSurface() {
		if (videoInput == null || videoSource != VideoSource.SURFACE)
			throw new IllegalStateException("failed to get surface");
		return videoInput.getSurface();
	}

	public void setVideoSize(int width, int height) {
		if (width <= 0 || height <= 0)
			throw new IllegalArgumentException("Video size must be positive");
		videoWidth = width;
		videoHeight = height;
	}

	public void setVideoFrameRate(int rate) {
		if (rate > 0)
			videoFrameRate = rate;
	}

	public void setVideoEncodingBitRate(int bitRate) {
		if (bitRate <= 0)
			throw new IllegalArgumentException("Video encoding bit rate is not positive");
		videoBitRate = bitRate;
	}

	/* AOSP: 0, 90, 180 or 270, written as the video's rotation in the container */
	public void setOrientationHint(int degrees) {
		if (degrees != 0 && degrees != 90 && degrees != 180 && degrees != 270)
			throw new IllegalArgumentException("Unsupported angle: " + degrees);
		orientationHint = degrees;
	}
	public void setMaxDuration(int maxDurationMs) {
		maxDuration = Math.max(0, maxDurationMs);
	}

	public void setMaxFileSize(long maxFilesizeBytes) {
		maxSize = Math.max(0, maxFilesizeBytes);
	}

	public void setOnErrorListener(OnErrorListener listener) {
		errorListener = listener;
	}

	public void setOnInfoListener(OnInfoListener listener) {
		infoListener = listener;
	}

	private Handler handler() {
		if (events == null)
			events = new Handler(looper != null ? looper : Looper.getMainLooper());
		return events;
	}

	private void postError(int code) {
		if (errorListener != null && !pendingError) {
			pendingError = true;
			handler().post(() -> {
				OnErrorListener listener = errorListener;
				if (listener != null)
					listener.onError(this, MEDIA_RECORDER_ERROR_UNKNOWN, code);
			});
		}
	}

	private void scheduleLimit() {
		if (maxDuration <= 0 && maxSize <= 0)
			return;
		long remaining = Math.max(1, maxDuration - recordedMs);
		long delay = maxSize == 0 ? remaining : maxDuration == 0 ? 100 : Math.min(100, remaining);
		handler().postDelayed(checkLimit, delay);
	}

	private final Runnable checkLimit = this::checkLimit;

	private void checkLimit() {
		int event = 0;
		synchronized (lifecycle) {
			if (!started || paused)
				return;
			long now = android.os.SystemClock.elapsedRealtime();
			recordedMs += now - lastStartMs;
			lastStartMs = now;
			if (maxDuration > 0 && recordedMs >= maxDuration)
				event = MEDIA_RECORDER_INFO_MAX_DURATION_REACHED;
			else if (maxSize > 0) {
				long size = nativeOutputSize(recorder);
				if (size < 0) {
					postError((int)size);
					event = MEDIA_RECORDER_INFO_UNKNOWN;
				} else if (size >= maxSize) {
					event = MEDIA_RECORDER_INFO_MAX_FILESIZE_REACHED;
					if (nextOutput != null) {
						try {
							switchOutput();
							event = MEDIA_RECORDER_INFO_NEXT_OUTPUT_FILE_STARTED;
						} catch (IOException failure) {
							postError(0);
							event = MEDIA_RECORDER_INFO_UNKNOWN;
						}
					}
				} else if (!warned && size >= maxSize - maxSize / 10) {
					warned = true;
					event = MEDIA_RECORDER_INFO_MAX_FILESIZE_APPROACHING;
				}
			}
			if (event == 0 || event == MEDIA_RECORDER_INFO_MAX_FILESIZE_APPROACHING
			    || event == MEDIA_RECORDER_INFO_NEXT_OUTPUT_FILE_STARTED) {
				scheduleLimit();
			} else {
				try {
					stop();
				} catch (RuntimeException error) {
					postError(0);
				}
			}
		}
		OnInfoListener listener = infoListener;
		if (listener != null && event > MEDIA_RECORDER_INFO_UNKNOWN)
			listener.onInfo(this, event, 0);
	}

	private void cancelLimits() {
		if (events != null)
			events.removeCallbacks(checkLimit);
	}

	public void setAudioEncodingBitRate(int bitRate) {
		if (bitRate <= 0)
			throw new IllegalArgumentException("Audio encoding bit rate is not positive");
		this.bitRate = bitRate;
	}

	public void setAudioSamplingRate(int samplingRate) {
		if (samplingRate <= 0)
			throw new IllegalArgumentException("Audio sampling rate is not positive");
		this.samplingRate = samplingRate;
	}

	public void setAudioChannels(int numChannels) {
		if (numChannels <= 0)
			throw new IllegalArgumentException("Number of channels is not positive");
		this.channels = numChannels;
	}

	public void setOutputFile(String path) {
		this.path = path;
		this.fd = null;
	}

	public void setOutputFile(File file) {
		setOutputFile(file.getPath());
	}

	public void setOutputFile(FileDescriptor fd) {
		this.fd = fd;
		this.path = null;
	}

	public void prepare() throws IOException {
		synchronized (lifecycle) {
			if (path == null && fd == null)
				throw new IllegalStateException("No valid output file");
			if (recorder != 0)
				throw new IllegalStateException("Already prepared");
			if (!recordAudio() && videoSource < 0)
				throw new IllegalStateException("No audio or video source");
			if (recordAudio() && !AudioRecord.microphoneAvailable())
				throw new IOException("no microphone (outside a Flatpak only with ATL_UGLY_ENABLE_MICROPHONE)");
			prepareOutput(path, fd);
			/* the frames of the video source come to an encoder's input surface: the app's (SURFACE) or the camera's
			 * recording stream (CAMERA, AOSP CameraSource) */
			if (videoSource >= 0)
				videoInput = ImageReader.atl_newEncoderInput(inputSurface, videoWidth, videoHeight);
		}
	}

	/* the frames of the input surface into the recording, on a thread of the recorder (AOSP: the encoder's
	 * GraphicBufferSource) */
	private final class VideoWriter implements ImageReader.OnImageAvailableListener {
		// Reuse plane descriptors on this recording's single frame executor.
		private java.nio.ByteBuffer[] data;
		private int[] rowStrides, pixelStrides;

		@Override public void onImageAvailable(ImageReader reader) {
			Image image;
			while ((image = reader.acquireNextImageNoThrowISE()) != null) {
				try {
					long buffer = ImageReader.atl_hardwareBuffer(image);
					if (buffer == 0) {
						Image.Plane[] planes = ImageReader.atl_queuedPlanes(image);
						if (planes == null || planes.length == 0)
							continue;
						if (data == null || data.length != planes.length) {
							data = new java.nio.ByteBuffer[planes.length];
							rowStrides = new int[planes.length];
							pixelStrides = new int[planes.length];
						}
						for (int i = 0; i < planes.length; i++) {
							data[i] = planes[i].getBuffer();
							rowStrides[i] = planes[i].getRowStride();
							pixelStrides[i] = planes[i].getPixelStride();
						}
					}
					synchronized (MediaRecorder.this) {
						if (recorder != 0 && started && !paused && reader == videoInput) {
							int result = nativeWriteVideo(recorder, buffer, data, rowStrides, pixelStrides,
							    image.getWidth(), image.getHeight(), image.getTimestamp());
							if (result < 0)
								postError(result);
						}
					}
				} finally {
					if (data != null)
						java.util.Arrays.fill(data, null);
					image.close();
				}
			}
		}
	}

	private void stopVideo() {
		if (camera != null && videoSource == VideoSource.CAMERA)
			camera.atl_setRecordingReader(null);
		if (videoThread != null) {
			videoInput.setOnImageAvailableListener(null, null);
			videoThread.shutdown();
			try {
				videoThread.awaitTermination(5, java.util.concurrent.TimeUnit.SECONDS);
			} catch (InterruptedException e) {
			}
			videoThread = null;
		}
	}

	private void closeVideoInput() {
		if (videoInput != null && inputSurface == null)
			videoInput.close();
		videoInput = null;
	}

	public void start() {
		synchronized (lifecycle) {
			if (recorder == 0 || started)
				throw new IllegalStateException();
			if (videoSource == VideoSource.CAMERA && camera == null)
				throw new IllegalStateException("no camera for VIDEO_SOURCE_CAMERA (setCamera())");
			nativeStart(recorder);
			started = true;
			paused = warned = pendingError = false;
			recordedMs = 0;
			lastStartMs = android.os.SystemClock.elapsedRealtime();
			scheduleLimit();
			if (videoInput != null) {
				videoThread = java.util.concurrent.Executors.newSingleThreadExecutor();
				videoInput.setOnImageAvailableListenerWithExecutor(new VideoWriter(), videoThread);
				if (videoSource == VideoSource.CAMERA) {
					camera.atl_setRecordingReader(videoInput);
				}
			}
			updateInput(true);
		}
	}

	public void pause() {
		synchronized (lifecycle) {
			if (!started)
				throw new IllegalStateException();
			if (paused)
				return;
			paused = true;
			cancelLimits();
			recordedMs += android.os.SystemClock.elapsedRealtime() - lastStartMs;
			synchronized (this) {
				nativePause(recorder, true);
			}
			updateInput(false);
		}
	}

	public void resume() {
		synchronized (lifecycle) {
			if (!started)
				throw new IllegalStateException();
			if (!paused)
				return;
			synchronized (this) {
				nativePause(recorder, false);
			}
			paused = false;
			lastStartMs = android.os.SystemClock.elapsedRealtime();
			scheduleLimit();
			updateInput(true);
		}
	}

	public int getMaxAmplitude() {
		synchronized (lifecycle) {
			return started ? nativeGetMaxAmplitude(recorder) : 0;
		}
	}

	public void stop() {
		synchronized (lifecycle) {
			if (!started)
				throw new IllegalStateException();
			cancelLimits();
			closeNextOutput();
			stopVideo();
			boolean ok;
			synchronized (this) {
				ok = recorder != 0 && nativeStop(recorder);
				recorder = 0;
				started = false;
			}
			closeVideoInput();
			updateInput(false);
			/* AOSP: "a RuntimeException is intentionally thrown to the application, if no valid audio/video data has been
			 * received when stop() is called" */
			if (!ok)
				throw new RuntimeException("stop failed.");
		}
	}

	public void reset() {
		synchronized (lifecycle) {
			closeNextOutput();
			stopVideo();
			if (events != null)
				events.removeCallbacksAndMessages(null);
			synchronized (this) {
				if (recorder != 0)
					nativeStop(recorder);
				recorder = 0;
				started = false;
			}
			closeVideoInput();
			updateInput(false);
			maxDuration = 0;
			maxSize = 0;
			captureRate = 0;
			location = null;
			logSessionId = LogSessionId.LOG_SESSION_ID_NONE;
			privacySensitive = paused = pendingError = false;
			preferred = null;
			audioSource = videoSource = -1;
			outputFormat = audioEncoder = samplingRate = bitRate = 0;
			videoEncoder = orientationHint = 0;
			videoWidth = 176;
			videoHeight = 144;
			videoFrameRate = 30;
			videoBitRate = 192000;
			camera = null;
			inputSurface = null;
			channels = 1;
			path = null;
			fd = null;
		}
	}

	public void release() {
		synchronized (lifecycle) {
			reset();
			monitor.release();
			routes.release();
			errorListener = null;
			infoListener = null;
		}
	}

	/* AOSP MediaRecorder.setPreviewDisplay(): only remembers the surface (mSurface) for prepare() */
	private android.view.Surface mSurface;

	public void setPreviewDisplay(android.view.Surface sv) {
		mSurface = sv;
	}

	/* AOSP MediaRecorder.setProfile(): applies the profile through the public setters */
	public void setProfile(CamcorderProfile profile) {
		setOutputFormat(profile.fileFormat);
		setVideoFrameRate(profile.videoFrameRate);
		setVideoSize(profile.videoFrameWidth, profile.videoFrameHeight);
		setVideoEncodingBitRate(profile.videoBitRate);
		setVideoEncoder(profile.videoCodec);
		if (profile.quality >= CamcorderProfile.QUALITY_TIME_LAPSE_LOW &&
		    profile.quality <= CamcorderProfile.QUALITY_TIME_LAPSE_QVGA) {
			// Nothing needs to be done. Call to setCaptureRate() enables
			// time lapse video recording.
		} else {
			setAudioEncodingBitRate(profile.audioBitRate);
			setAudioChannels(profile.audioChannels);
			setAudioSamplingRate(profile.audioSampleRate);
			setAudioEncoder(profile.audioCodec);
		}
	}
	private FileDescriptor nextOutput;

	public void setNextOutputFile(File file) throws IOException {
		try (java.io.RandomAccessFile out = new java.io.RandomAccessFile(file, "rw")) {
			setNextOutputFile(out.getFD());
		}
	}

	public void setNextOutputFile(FileDescriptor output) throws IOException {
		synchronized (lifecycle) {
			if (recorder == 0) throw new IllegalStateException();
			if (nextOutput != null || output == null || !output.valid()) throw new IOException();
			try {
				nextOutput = android.system.Os.dup(output);
			} catch (android.system.ErrnoException e) {
				throw new IOException(e);
			}
		}
	}

	private void closeNextOutput() {
		if (nextOutput != null) {
			try {
				android.system.Os.close(nextOutput);
			} catch (android.system.ErrnoException ignored) {
			}
			nextOutput = null;
		}
	}

	private void prepareOutput(String path, FileDescriptor fd) throws IOException {
		String mime = videoSource >= 0 ? videoMime(videoEncoder) : null;
		int outputFd = fd != null ? fd.getInt$() : -1;
		if (location == null && captureRate == 0)
			recorder = nativePrepare(path, outputFd, outputFormat, recordAudio(), audioEncoder, samplingRate, channels,
			    bitRate, mime, videoWidth, videoHeight, videoFrameRate, videoBitRate, orientationHint);
		else
			recorder = nativePrepareConfigured(path, outputFd, outputFormat, recordAudio(), audioEncoder, samplingRate, channels,
			    bitRate, mime, videoWidth, videoHeight, videoFrameRate, videoBitRate, orientationHint, location, captureRate);
		if (recorder == 0)
			throw new IOException("prepare failed (microphone, encoder or file)");
	}

	// The muxer owns its encoder and audio input. Reopen them at the boundary,
	// retaining the video input surface, duration budget and routing callbacks.
	// lifecycle serializes control calls, this excludes the video writer.
	private synchronized void switchOutput() throws IOException {
		long previous = recorder;
		recorder = 0;
		try {
			if (!nativeStop(previous)) throw new IOException();
			prepareOutput(null, nextOutput);
			nativeStart(recorder);
			warned = false;
		} finally {
			closeNextOutput();
		}
	}

	@Override public void addOnRoutingChangedListener(AudioRouting.OnRoutingChangedListener listener, android.os.Handler handler) {
		routes.add(listener, handler);
	}

	@Override public void removeOnRoutingChangedListener(AudioRouting.OnRoutingChangedListener listener) {
		routes.remove(listener);
	}

	public void setPrivacySensitive(boolean sensitive) {
		if (audioSource < 0 || recorder != 0)
			throw new IllegalStateException();
		if (audioSource != AudioSource.DEFAULT && audioSource != AudioSource.MIC
		    && audioSource != AudioSource.CAMCORDER && audioSource != AudioSource.VOICE_RECOGNITION
		    && audioSource != AudioSource.VOICE_COMMUNICATION && audioSource != AudioSource.UNPROCESSED
		    && audioSource != AudioSource.VOICE_PERFORMANCE)
			throw new IllegalArgumentException(Integer.toString(audioSource));
		privacySensitive = sensitive;
	}

	public boolean isPrivacySensitive() {
		return privacySensitive;
	}

	public void setCaptureRate(double fps) {
		if (!Double.isFinite(fps) || fps <= 0)
			throw new IllegalArgumentException(Double.toString(fps));
		captureRate = fps;
	}

	public void setLocation(float latitude, float longitude) {
		if (!(latitude >= -90 && latitude <= 90 && longitude >= -180 && longitude <= 180))
			throw new IllegalArgumentException("Invalid recording location");
		location = String.format(java.util.Locale.ROOT, "%+08.4f%+09.4f/", latitude, longitude);
	}

	@Override public boolean setPreferredMicrophoneDirection(int direction) {
		// The host lacks microphone array direction controls.
		return false;
	}

	@Override public boolean setPreferredMicrophoneFieldDimension(float zoom) {
		if (!(zoom >= -1f && zoom <= 1f))
			throw new IllegalArgumentException(Float.toString(zoom));
		return false;
	}

	public List<MicrophoneInfo> getActiveMicrophones() throws IOException {
		if (getRoutedDevice() == null)
			return new ArrayList<>();
		List<MicrophoneInfo> active = new ArrayList<>();
		for (MicrophoneInfo microphone : new AudioManager().getMicrophones())
			if (microphone.getId() == 2)
				active.add(microphone);
		return active;
	}

	@Override public AudioRecordingConfiguration getActiveRecordingConfiguration() {
		return monitor.current();
	}

	@Override public void registerAudioRecordingCallback(Executor executor, AudioManager.AudioRecordingCallback callback) {
		monitor.register(executor, callback);
	}

	@Override public void unregisterAudioRecordingCallback(AudioManager.AudioRecordingCallback callback) {
		monitor.unregister(callback);
	}

	private boolean recordAudio() {
		// Time-lapse output has a different timebase and omits the microphone.
		return audioSource >= 0 && captureRate == 0;
	}

	private void updateInput(boolean active) {
		if (!active) {
			if (monitor.current() != null) {
				monitor.stopped();
				routes.changed(this);
			}
		} else if (recordAudio() && monitor.current() == null) {
			AudioFormat format = new AudioFormat.Builder()
			    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
			    .setSampleRate(samplingRate > 0 ? samplingRate : 8000)
			    .setChannelMask(channels == 2 ? AudioFormat.CHANNEL_IN_STEREO : AudioFormat.CHANNEL_IN_MONO)
			    .build();
			routes.changed(this);
			monitor.started(sessionId, audioSource, format);
		}
	}

	public static final int getAudioSourceMax() {
		return AudioSource.VOICE_PERFORMANCE;
	}

	public LogSessionId getLogSessionId() {
		return logSessionId;
	}

	public void setLogSessionId(LogSessionId id) {
		logSessionId = java.util.Objects.requireNonNull(id);
	}

	public PersistableBundle getMetrics() {
		PersistableBundle metrics = android.media.metrics.MediaMetricsManager.atlSnapshot(logSessionId.getStringId());
		if (recordAudio()) {
			metrics.putInt(MetricsConstants.AUDIO_CHANNELS, channels);
			metrics.putInt(MetricsConstants.AUDIO_SAMPLERATE, samplingRate > 0 ? samplingRate : 8000);
			metrics.putInt(MetricsConstants.AUDIO_BITRATE, bitRate);
		}
		if (videoSource >= 0) {
			metrics.putInt(MetricsConstants.WIDTH, videoWidth);
			metrics.putInt(MetricsConstants.HEIGHT, videoHeight);
			metrics.putInt(MetricsConstants.FRAMERATE, videoFrameRate);
			metrics.putInt(MetricsConstants.ROTATION, orientationHint);
			metrics.putInt(MetricsConstants.VIDEO_BITRATE, videoBitRate);
			metrics.putInt(MetricsConstants.CAPTURE_FPS_ENABLE, captureRate > 0 ? 1 : 0);
			if (captureRate > 0)
				metrics.putDouble(MetricsConstants.CAPTURE_FPS, captureRate);
		}
		return metrics;
	}

	@Override public AudioDeviceInfo getPreferredDevice() {
		return preferred;
	}

	@Override public boolean setPreferredDevice(AudioDeviceInfo device) {
		if (device != null && !device.isSource())
			return false;
		preferred = device;
		return true;
	}

	@Override public AudioDeviceInfo getRoutedDevice() {
		if (!started || paused || !recordAudio())
			return null;
		return new AudioDeviceInfo(2, AudioDeviceInfo.TYPE_BUILTIN_MIC, "default", false);
	}

	@Override public List<AudioDeviceInfo> getRoutedDevices() {
		AudioDeviceInfo device = getRoutedDevice();
		List<AudioDeviceInfo> result = new ArrayList<>();
		if (device != null)
			result.add(device);
		return result;
	}

	public void setAudioProfile(EncoderProfiles.AudioProfile profile) {
		setAudioEncoder(profile.getCodec());
		setAudioChannels(profile.getChannels());
		setAudioSamplingRate(profile.getSampleRate());
		setAudioEncodingBitRate(profile.getBitrate());
	}

	public void setVideoProfile(EncoderProfiles.VideoProfile profile) {
		setVideoEncoder(profile.getCodec());
		setVideoSize(profile.getWidth(), profile.getHeight());
		setVideoFrameRate(profile.getFrameRate());
		setVideoEncodingBitRate(profile.getBitrate());
	}

	@Override protected void finalize() {
		if (recorder != 0)
			release();
	}

    /* AOSP setInputSurface(): a PersistentSurface (MediaCodec.createPersistentInputSurface()) as the input of
     * VIDEO_SOURCE_SURFACE, before prepare() */
    public void setInputSurface(Surface surface) {
        if (!(surface instanceof MediaCodec.PersistentSurface))
            throw new IllegalArgumentException("not a PersistentSurface");
        inputSurface = surface;
    }
}
