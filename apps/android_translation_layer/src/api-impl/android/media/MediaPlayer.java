package android.media;

import android.content.Context;
import android.content.res.AssetFileDescriptor;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.system.ErrnoException;
import android.system.Os;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.os.Parcel;
import android.os.Parcelable;
import android.os.PersistableBundle;
import java.io.BufferedReader;
import java.io.FileDescriptor;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.IOException;
import java.net.CookieHandler;
import java.net.CookieManager;
import java.net.HttpCookie;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/* Plays the data source like AOSP's NuPlayer: demuxer and decoders (libavformat, libavcodec) feed the
 * audio device on a playback thread of the player, and the video frames go to the Surface on a video
 * thread, each when the audio clock (what the device has played) reaches its time; a frame that is
 * more than 40 ms late is dropped, like NuPlayer's renderer does. The listeners are called on the
 * looper of the thread that created the player, like AOSP's. */
public class MediaPlayer implements AudioRouting, VolumeAutomation {
	public static final int MEDIA_ERROR_UNKNOWN = 1;
	public static final int MEDIA_ERROR_SERVER_DIED = 100;
	public static final int MEDIA_ERROR_IO = -1004;
	public static final int MEDIA_ERROR_MALFORMED = -1007;
	public static final int MEDIA_ERROR_UNSUPPORTED = -1010;
	public static final int MEDIA_ERROR_TIMED_OUT = -110;

	/* native_step() */
	private static final int STEP_END = -1;
	/* native_videoDecode() */
	private static final int VIDEO_END = -1;
	/* NuPlayer's renderer drops a video frame that is later than this (ms) */
	private static final int VIDEO_MAX_LATE_MS = 40;

	public static final int MEDIA_INFO_STARTED_AS_NEXT = 2;
	public static final int MEDIA_INFO_VIDEO_RENDERING_START = 3;

	/* AOSP's limits (NuPlayer and the audio sink's time stretch) */
	private static final float SPEED_MIN = 0.01f;
	private static final float SPEED_MAX = 20.0f;
	private static final float PITCH_MIN = 0.25f;
	private static final float PITCH_MAX = 4.0f;

	public static final int VIDEO_SCALING_MODE_SCALE_TO_FIT = 1;
	public static final int VIDEO_SCALING_MODE_SCALE_TO_FIT_WITH_CROPPING = 2;

	public interface OnCompletionListener {
		void onCompletion(MediaPlayer mp);
	}
	public interface OnErrorListener {
		boolean onError(MediaPlayer mp, int what, int extra);
	}
	public interface OnPreparedListener {
		void onPrepared(MediaPlayer mp);
	}
	public interface OnBufferingUpdateListener {
		void onBufferingUpdate(MediaPlayer mp, int percent);
	}
	public interface OnInfoListener {
		boolean onInfo(MediaPlayer mp, int what, int extra);
	}
	public interface OnSeekCompleteListener {
		void onSeekComplete(MediaPlayer mp);
	}
	public interface OnVideoSizeChangedListener {
		void onVideoSizeChanged(MediaPlayer mp, int width, int height);
	}
	public interface MediaPlayerControl {
	}

	/* the data source: a path or URL, or a region of a file descriptor (a dup, like AOSP's) */
	private String path;
	private FileDescriptor fd;
	private long fdOffset;
	private long fdLength;
	private MediaDataSource dataSource;

	private long nativePlayer; // 0 unless prepared
	private int duration;
	private int videoWidth;
	private volatile int videoScalingMode = VIDEO_SCALING_MODE_SCALE_TO_FIT;
	private int videoHeight;
	private volatile Surface surface;
	private volatile int position;
	private volatile int generation; // a stop/reset/release makes pending events and asynchronous prepares stale

	private final Object lock = new Object();
	/* guarded by lock */
	private Thread thread;
	private boolean playing;
	private final AudioManager.PlaybackOutput playbackOutput = new AudioManager.PlaybackOutput();
	private PlaybackMetrics metrics = new PlaybackMetrics();
	private boolean completed;
	private boolean looping;
	private int seekRequest = -1;
	private float leftVolume = 1.f;
	private float rightVolume = 1.f;
	private Thread videoThread;
	private int videoSeekGeneration; // a seek of the video is due when it differs from the video thread's
	private int videoSeekTarget;
	private boolean paused; // pause() after start(): getPlaybackParams() tells speed 0, like NuPlayer
	private boolean videoRenderingStarted;
	/* setPlaybackParams(): the speed (not 0) and pitch */
	private float speed = 1.f;
	private float pitch = 1.f;
	private MediaPlayer nextPlayer;

	private final Handler eventHandler;
	private OnPreparedListener onPreparedListener;
	private OnCompletionListener onCompletionListener;
	private OnErrorListener onErrorListener;
	private OnSeekCompleteListener onSeekCompleteListener;
	private OnVideoSizeChangedListener onVideoSizeChangedListener;
	private OnInfoListener onInfoListener;
	private volatile OnBufferingUpdateListener bufferingListener;
	private volatile int lastBufferPercent = -1;
	private boolean progressive;
	private SurfaceHolder holder;
	private boolean screenOnWhilePlaying;
	private android.os.PowerManager.WakeLock wakeLock;
	private boolean hasOutput;
	private final Map<AudioRouting.OnRoutingChangedListener, Handler> routingListeners = new java.util.HashMap<>();
	private AudioAttributes audioAttributes = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).build();

	public MediaPlayer() {
		Looper looper = Looper.myLooper();
		eventHandler = new Handler(looper != null ? looper : Looper.getMainLooper());
	}

	/* AOSP MediaPlayer(Context): the context only provides the attribution source, which ATL does not have */
	public MediaPlayer(Context context) {
		this();
		if (context == null)
			throw new NullPointerException();
	}

	/* AOSP MediaPlayer(Context, int): the session id of the player (AudioSystem.AUDIO_SESSION_ALLOCATE is 0) */
	private MediaPlayer(Context context, int sessionId) {
		this(context);
		if (sessionId != 0)
			mAudioSessionId = sessionId;
	}

	/* AOSP MediaPlayer.finalize(): releases the player */
	@Override
	protected void finalize() {
		release();
	}

	public static MediaPlayer create(Context context, int resid) {
		return create(context, resid, null, 0);
	}

	/* AOSP MediaPlayer.create(Context, int, AudioAttributes, int) */
	public static MediaPlayer create(Context context, int resid, AudioAttributes audioAttributes, int audioSessionId) {
		try {
			AssetFileDescriptor afd = context.getResources().openRawResourceFd(resid);
			if (afd == null)
				return null;
			MediaPlayer mp = new MediaPlayer(context, audioSessionId);
			mp.setAudioAttributes(audioAttributes != null ? audioAttributes : new AudioAttributes.Builder().build());
			mp.setDataSource(afd);
			afd.close();
			mp.prepare();
			return mp;
		} catch (IOException | RuntimeException e) {
			System.out.println("MediaPlayer.create(" + resid + ") failed: " + e);
			return null;
		}
	}

	public static MediaPlayer create(Context context, Uri uri) {
		return create(context, uri, null);
	}

	public static MediaPlayer create(Context context, Uri uri, SurfaceHolder holder) {
		return create(context, uri, holder, null, 0);
	}

	/* AOSP MediaPlayer.create(Context, Uri, SurfaceHolder, AudioAttributes, int) */
	public static MediaPlayer create(Context context, Uri uri, SurfaceHolder holder, AudioAttributes audioAttributes, int audioSessionId) {
		try {
			MediaPlayer mp = new MediaPlayer(context, audioSessionId);
			mp.setAudioAttributes(audioAttributes != null ? audioAttributes : new AudioAttributes.Builder().build());
			mp.setDataSource(context, uri);
			if (holder != null)
				mp.setDisplay(holder);
			mp.prepare();
			return mp;
		} catch (IOException | RuntimeException e) {
			System.out.println("MediaPlayer.create(" + uri + ") failed: " + e);
			return null;
		}
	}

	public void setDataSource(String path) throws IOException {
		closeSource();
		this.path = path.startsWith("file://") ? Uri.parse(path).getPath() : path;
	}

	public void setDataSource(Context context, Uri uri) throws IOException {
		String scheme = uri.getScheme();
		if (scheme == null || "file".equals(scheme)) {
			setDataSource(uri.getPath());
			return;
		}
		if ("http".equals(scheme) || "https".equals(scheme)) {
			setDataSource(uri.toString());
			return;
		}
		AssetFileDescriptor afd = context.getContentResolver().openAssetFileDescriptor(uri, "r");
		if (afd == null)
			throw new IOException("no data for " + uri);
		try {
			setDataSource(afd);
		} finally {
			afd.close();
		}
	}

	/* request headers are not supported */
	public void setDataSource(Context context, Uri uri, Map<String, String> headers) throws IOException {
		setDataSource(context, uri, headers, null);
	}

	/* AOSP MediaPlayer.setDataSource(Context, Uri, Map, List): cookies need a CookieManager as the default handler;
	 * headers and cookies are not supported */
	public void setDataSource(Context context, Uri uri, Map<String, String> headers, List<HttpCookie> cookies) throws IOException {
		if (context == null)
			throw new NullPointerException("context param can not be null.");
		if (uri == null)
			throw new NullPointerException("uri param can not be null.");
		if (cookies != null) {
			CookieHandler cookieHandler = CookieHandler.getDefault();
			if (cookieHandler != null && !(cookieHandler instanceof CookieManager))
				throw new IllegalArgumentException("The cookie handler has to be of CookieManager type when cookies are provided.");
		}
		setDataSource(context, uri);
	}

	public void setDataSource(AssetFileDescriptor afd) throws IOException {
		if (afd.getDeclaredLength() < 0)
			setDataSource(afd.getFileDescriptor());
		else
			setDataSource(afd.getFileDescriptor(), afd.getStartOffset(), afd.getDeclaredLength());
	}

	public void setDataSource(FileDescriptor fd) throws IOException {
		setDataSource(fd, 0, 0x7ffffffffffffffL);
	}

	public void setDataSource(FileDescriptor fd, long offset, long length) throws IOException {
		closeSource();
		try {
			this.fd = Os.dup(fd);
		} catch (ErrnoException e) {
			throw new IOException(e);
		}
		fdOffset = offset;
		fdLength = length;
	}

	/* AOSP API 23: the data come from the app's MediaDataSource (readAt() on the player's threads); it is closed when
	 * the player is reset or released */
	public void setDataSource(MediaDataSource dataSource) {
		if (dataSource == null)
			throw new IllegalArgumentException("dataSource must not be null");
		closeSource();
		this.dataSource = dataSource;
	}

	private long open() {
		return native_open(path, fd != null ? fd.getInt$() : -1, fdOffset, fdLength, dataSource);
	}

	public void prepare() throws IOException {
		long player = open();
		if (player == 0)
			throw new IOException("Prepare failed.: status=0x1");
		prepared(player);
		postEvent(this::videoSizeChanged);
		postEvent(() -> {
			if (onPreparedListener != null)
				onPreparedListener.onPrepared(this);
		});
	}

	/* NuPlayer reports the video size (0x0 without video) before the prepared event */
	private void videoSizeChanged() {
		if (onVideoSizeChangedListener != null)
			onVideoSizeChangedListener.onVideoSizeChanged(this, videoWidth, videoHeight);
	}

	public void prepareAsync() {
		int gen = generation;
		// Keep the source stable if reset() closes the descriptor while open is pending.
		String sourcePath = path;
		MediaDataSource source = dataSource;
		long offset = fdOffset, length = fdLength;
		final FileDescriptor sourceFd;
		try {
			sourceFd = fd == null ? null : Os.dup(fd);
		} catch (ErrnoException e) {
			postEvent(() -> error(MEDIA_ERROR_UNKNOWN, MEDIA_ERROR_IO));
			return;
		}
		new Thread(() -> {
			long player = native_open(sourcePath, sourceFd == null ? -1 : sourceFd.getInt$(), offset, length, source);
			if (!eventHandler.post(() -> {
				if (gen != generation || player == 0) {
					if (player != 0)
						native_release(player);
					closeDescriptor(sourceFd);
					if (gen == generation)
						error(MEDIA_ERROR_UNKNOWN, MEDIA_ERROR_UNSUPPORTED);
					return;
				}
				closeDescriptor(fd);
				fd = sourceFd;
				prepared(player);
				videoSizeChanged();
				if (gen == generation && onPreparedListener != null)
					onPreparedListener.onPrepared(this);
			})) {
				if (player != 0)
					native_release(player);
				closeDescriptor(sourceFd);
			}
		}, "MediaPlayer prepare").start();
	}

	private void prepared(long player) {
		nativePlayer = player;
		hasOutput = native_hasOutput(player);
		progressive = path != null && (path.regionMatches(true, 0, "http://", 0, 7)
		                              || path.regionMatches(true, 0, "https://", 0, 8));
		lastBufferPercent = -1;
		native_setPlaybackRate(player, speed, pitch);
		duration = native_getDuration(player);
		int size = native_getVideoSize(player);
		videoWidth = size >>> 16;
		videoHeight = size & 0xffff;
		position = 0;
		synchronized (lock) {
			completed = false;
		}
	}

	/* the listeners of a stale event (reset/release in between) are not called */
	private void postEvent(Runnable event) {
		int gen = generation;
		eventHandler.post(() -> {
			if (gen == generation)
				event.run();
		});
	}

	/* AOSP: an error not handled by the OnErrorListener completes the playback */
	private void error(int what, int extra) {
		synchronized (lock) {
			metrics.errors++;
			metrics.errorCode = what;
		}
		System.out.println("MediaPlayer error (" + what + ", " + extra + ")");
		boolean handled = onErrorListener != null && onErrorListener.onError(this, what, extra);
		if (!handled && onCompletionListener != null)
			onCompletionListener.onCompletion(this);
	}

	/* guarded by lock */
	private void ensureThread() {
		if (thread == null) {
			long player = nativePlayer;
			thread = new Thread(() -> playbackLoop(player), "MediaPlayer");
			thread.start();
		}
		if (videoThread == null && videoWidth > 0 && surface != null) {
			long player = nativePlayer;
			videoSeekTarget = position; // the video starts where the audio is
			videoSeekGeneration++;
			videoThread = new Thread(() -> videoLoop(player), "MediaPlayer video");
			videoThread.start();
		}
	}

	/* guarded by lock */
	private void seekVideo(int msec) {
		videoSeekTarget = msec;
		videoSeekGeneration++;
	}

	/* NuPlayer's video renderer: each frame waits until the audio clock reaches its time; after a seek
	 * the frame at the new position is shown at once, also while paused */
	private void videoLoop(long player) {
		Thread me = Thread.currentThread();
		int generation = videoSeekGeneration - 1;
		int loops = 0;      // the passes of setLooping() of the video, compared to the audio clock's
		int pts = -1;       // the decoded frame that waits for its time
		boolean ended = false;
		while (true) {
			int target = -1;
			synchronized (lock) {
				if (videoThread != me)
					return;
				if (generation != videoSeekGeneration) {
					generation = videoSeekGeneration;
					target = videoSeekTarget;
				} else if (!playing || ended) {
					try {
						lock.wait();
					} catch (InterruptedException e) {
					}
					continue;
				}
			}
			if (target >= 0) {
				native_videoSeek(player, target);
				loops = 0;
				pts = native_videoDecode(player);
				ended = pts < 0;
				if (pts >= 0)
					render(player, pts);
				pts = -1;
				continue;
			}
			if (pts < 0) {
				pts = native_videoDecode(player);
				if (pts < 0) {
					if (pts == VIDEO_END && isLooping()) {
						native_videoSeek(player, 0);
						loops++;
					} else {
						ended = true;
					}
					pts = -1;
					continue;
				}
			}
			long clock = native_clock(player);
			int clockLoops = (int)(clock >> 32);
			long wait = loops > clockLoops ? 10 : loops < clockLoops ? -VIDEO_MAX_LATE_MS - 1 : pts - (int)clock;
			if (wait > 0) {
				synchronized (lock) {
					if (videoThread == me && generation == videoSeekGeneration && playing) {
						try {
							lock.wait(Math.min(wait, 10));
						} catch (InterruptedException e) {
						}
					}
				}
				continue;
			}
			if (wait >= -VIDEO_MAX_LATE_MS) {
				render(player, pts);
			} else {
				synchronized (lock) {
					metrics.dropped++;
				}
			}
			pts = -1;
		}
	}

	/* the frame decoded last into the Surface: the widget of a SurfaceView, or a SurfaceTexture */
	private void render(long player, int pts) {
		Surface s = surface;
		if (s == null)
			return;
		if (s.widget != 0)
			native_showTexture(s.widget, native_videoTexture(player), videoScalingMode == VIDEO_SCALING_MODE_SCALE_TO_FIT_WITH_CROPPING);
		else if (s.surfaceTexture != null)
			s.surfaceTexture.queueBuffer(native_videoTexture(player), pts * 1000000L);
		else
			return;
		/* NuPlayer's renderer: once, with the first frame shown while playing */
		synchronized (lock) {
			metrics.frames++;
			if (videoRenderingStarted || !playing)
				return;
			videoRenderingStarted = true;
		}
		postEvent(() -> {
			if (onInfoListener != null)
				onInfoListener.onInfo(this, MEDIA_INFO_VIDEO_RENDERING_START, 0);
		});
	}

	private void playbackLoop(long player) {
		boolean running = false; // the device plays (not paused)
		int resumeAt = -1;       // a pause dropped the device's samples, resume from here
		while (true) {
			int seek;
			float left, right;
			boolean loop;
			synchronized (lock) {
				while (thread == Thread.currentThread() && !playing && seekRequest < 0 && !running) {
					try {
						lock.wait();
					} catch (InterruptedException e) {
					}
				}
				if (thread != Thread.currentThread())
					return;
				seek = seekRequest;
				seekRequest = -1;
				if (!playing && running) {
					native_pause(player);
					running = false;
					resumeAt = position;
				}
				if (seek < 0 && !playing)
					continue;
				float gain = shapers.gain();
				left = leftVolume * gain;
				right = rightVolume * gain;
				loop = looping;
			}
			if (seek >= 0) {
				native_seek(player, seek, true);
				position = seek;
				updateTimedText(seek);
				resumeAt = -1;
				postEvent(() -> {
					if (onSeekCompleteListener != null)
						onSeekCompleteListener.onSeekComplete(this);
				});
				continue;
			}
			if (!running) {
				if (resumeAt >= 0)
					native_seek(player, resumeAt, false);
				resumeAt = -1;
				running = true;
			}
			int ret = native_step(player, left, right, loop);
			if (progressive && bufferingListener != null && (ret >= 0 || ret == STEP_END)) {
				int percent = native_bufferedPercent(player, surface != null);
				if (percent >= 0)
					reportBuffering(ret == STEP_END ? 100 : percent);
			}
			if (ret >= 0) {
				position = ret;
				updateTimedText(ret);
				continue;
			}
			if (ret == STEP_END)
				native_drain(player); /* still playing: the video shows its last frames meanwhile */
			synchronized (lock) {
				setPlayingLocked(false);
				completed = true;
			}
			running = false;
			updateTimedText(-1);
			postEvent(this::updatePlaybackState);
			if (ret == STEP_END) {
				/* AOSP: the next player starts when this one has played everything */
				MediaPlayer next = nextPlayer;
				if (next != null && !loop) {
					next.start();
					next.postEvent(() -> {
						if (next.onInfoListener != null)
							next.onInfoListener.onInfo(next, MEDIA_INFO_STARTED_AS_NEXT, 0);
					});
				}
				if (duration > 0)
					position = duration;
				postEvent(() -> {
					if (onCompletionListener != null)
						onCompletionListener.onCompletion(this);
				});
			} else {
				postEvent(() -> error(MEDIA_ERROR_UNKNOWN, MEDIA_ERROR_IO));
			}
		}
	}

	public void start() {
		if (nativePlayer == 0) {
			System.out.println("MediaPlayer.start() called in state without data (not prepared)");
			return;
		}
		synchronized (lock) {
			if (completed) {
				completed = false;
				seekRequest = 0;
				seekVideo(0);
			}
			setPlayingLocked(true);
			paused = false;
			ensureThread();
			lock.notifyAll();
		}
		updatePlaybackState();
	}

	public void pause() {
		synchronized (lock) {
			if (playing)
				paused = true;
			setPlayingLocked(false);
			lock.notifyAll();
		}
		updatePlaybackState();
	}

	/* AOSP: before prepare only kept; once prepared speed 0 pauses (keeping the previous speed for start()), another
	 * speed starts the playback. Speed 0.01 to 20 (or 0), pitch 0.25 to 4, else IllegalArgumentException. The time
	 * stretch is libavfilter's atempo (AOSP's audio sink: Sonic). */
	public void setPlaybackParams(PlaybackParams params) {
		if (params == null)
			throw new IllegalArgumentException("params must not be null");
		if (nativePlayer == 0 && path == null && fd == null && dataSource == null)
			throw new IllegalStateException();
		float newSpeed = speed, newPitch = pitch;
		boolean speedSet = false;
		try {
			newSpeed = params.getSpeed();
			speedSet = true;
		} catch (IllegalStateException e) { // not set: unchanged
		}
		try {
			newPitch = params.getPitch();
		} catch (IllegalStateException e) {
		}
		if ((newSpeed != 0.f && newSpeed < SPEED_MIN) || newSpeed > SPEED_MAX || newPitch < PITCH_MIN || newPitch > PITCH_MAX)
			throw new IllegalArgumentException("Playback params are not supported: speed " + newSpeed + ", pitch " + newPitch);
		pitch = newPitch;
		if (newSpeed != 0.f)
			speed = newSpeed;
		if (nativePlayer == 0)
			return;
		native_setPlaybackRate(nativePlayer, speed, pitch);
		if (speedSet && newSpeed == 0.f)
			pause();
		else if (speedSet)
			start();
	}

	/* AOSP: speed 0 while paused */
	public PlaybackParams getPlaybackParams() {
		if (nativePlayer == 0 && path == null && fd == null && dataSource == null)
			throw new IllegalStateException();
		boolean isPaused;
		synchronized (lock) {
			isPaused = paused;
		}
		return new PlaybackParams().setSpeed(isPaused ? 0.f : speed).setPitch(pitch).setAudioFallbackMode(PlaybackParams.AUDIO_FALLBACK_MODE_DEFAULT);
	}

	/* AOSP: when this player reaches the end (not looping), the next one starts, as seamlessly as possible */
	public void setNextMediaPlayer(MediaPlayer next) {
		if (next == this)
			throw new IllegalArgumentException("Next player can't be self");
		nextPlayer = next;
	}

	public boolean isPlaying() {
		synchronized (lock) {
			return playing;
		}
	}

	public void seekTo(int msec) {
		if (nativePlayer == 0)
			return;
		synchronized (lock) {
			seekRequest = Math.max(0, msec);
			seekVideo(seekRequest);
			completed = false;
			ensureThread();
			lock.notifyAll();
		}
		position = Math.max(0, msec);
	}

	public void seekTo(long msec, int mode) {
		seekTo((int)msec);
	}

	public int getCurrentPosition() {
		return position;
	}

	public int getDuration() {
		return nativePlayer != 0 ? duration : -1;
	}

	public void setLooping(boolean looping) {
		synchronized (lock) {
			this.looping = looping;
		}
	}

	public boolean isLooping() {
		synchronized (lock) {
			return looping;
		}
	}

	public void setVolume(float leftVolume, float rightVolume) {
		synchronized (lock) {
			this.leftVolume = leftVolume;
			this.rightVolume = rightVolume;
		}
	}

	/* the playback thread ends, the decoder goes away; prepare() again to play */
	public void stop() {
		Thread t, v;
		synchronized (lock) {
			t = thread;
			thread = null;
			v = videoThread;
			videoThread = null;
			setPlayingLocked(false);
			seekRequest = -1;
			lock.notifyAll();
		}
		updatePlaybackState();
		for (Thread join : new Thread[] {t, v}) {
			if (join == null)
				continue;
			try {
				join.join();
			} catch (InterruptedException e) {
			}
		}
		generation++;
		if (nativePlayer != 0)
			native_release(nativePlayer);
		nativePlayer = 0;
		hasOutput = false;
		synchronized (lock) {
			visibleCue = null;
		}
		position = 0;
		synchronized (lock) {
			paused = false;
			videoRenderingStarted = false;
		}
	}

	public void reset() {
		stop();
		// Stale prepare callbacks must run to free any decoder and descriptor they own.
		closeSource();
		synchronized (lock) {
			looping = false;
			sync = new SyncParams().allowDefaults().setFrameRate(0);
			textTracks.clear();
			selectedText = null;
			metrics = new PlaybackMetrics();
			duration = -1;
			videoWidth = videoHeight = 0;
		}
		speed = pitch = 1.f;
		nextPlayer = null;
	}

	public void release() {
		reset();
		shapers.release();
		onPreparedListener = null;
		onTimedTextListener = null;
		onCompletionListener = null;
		onErrorListener = null;
		onSeekCompleteListener = null;
		onVideoSizeChangedListener = null;
		onInfoListener = null;
		bufferingListener = null;
		synchronized (routingListeners) {
			routingListeners.clear();
		}
		wakeLock = null;
		holder = null;
		surface = null;
	}

	private static void closeDescriptor(FileDescriptor fd) {
		if (fd != null) {
			try {
				Os.close(fd);
			} catch (ErrnoException e) {
			}
		}
	}

	private void closeSource() {
		closeDescriptor(fd);
		fd = null;
		path = null;
		if (dataSource != null) {
			try {
				dataSource.close();
			} catch (IOException e) {
			}
		}
		dataSource = null;
	}

	public void setOnCompletionListener(OnCompletionListener listener) {
		onCompletionListener = listener;
	}

	public void setOnErrorListener(OnErrorListener listener) {
		onErrorListener = listener;
	}

	public void setOnPreparedListener(OnPreparedListener listener) {
		onPreparedListener = listener;
	}

	public void setOnSeekCompleteListener(OnSeekCompleteListener listener) {
		onSeekCompleteListener = listener;
	}

	public void setOnVideoSizeChangedListener(OnVideoSizeChangedListener listener) {
		onVideoSizeChangedListener = listener;
	}

	/* AOSP: the video goes to the holder's Surface (null: no video output) */
	public void setDisplay(SurfaceHolder sh) {
		setSurface(sh != null ? sh.getSurface() : null);
		holder = sh;
		updatePlaybackState();
	}

	public void setSurface(Surface surface) {
		if (holder != null)
			holder.setKeepScreenOn(false);
		holder = null;
		this.surface = surface;
		synchronized (lock) {
			if (thread != null && nativePlayer != 0)
				ensureThread(); // the video thread starts at the current position
		}
	}

	public int getVideoWidth() {
		return nativePlayer != 0 ? videoWidth : 0;
	}

	public int getVideoHeight() {
		return nativePlayer != 0 ? videoHeight : 0;
	}

	/* AOSP: SCALE_TO_FIT (the default) stretches the frames over the Surface, SCALE_TO_FIT_WITH_CROPPING covers it
	 * keeping their aspect ratio; like AOSP's compositor this applies to a SurfaceView, a TextureView shows the
	 * whole frame */
	public void setVideoScalingMode(int mode) {
		if (mode != VIDEO_SCALING_MODE_SCALE_TO_FIT && mode != VIDEO_SCALING_MODE_SCALE_TO_FIT_WITH_CROPPING)
			throw new IllegalArgumentException("Scaling mode " + mode + " is not supported");
		videoScalingMode = mode;
	}

	public void setScreenOnWhilePlaying(boolean screenOn) {
		screenOnWhilePlaying = screenOn;
		updatePlaybackState();
	}

	private boolean routed;

	private void setPlayingLocked(boolean active) {
		if (playing == active)
			return;
		metrics.setPlaying(active, System.nanoTime());
		shapers.playing(active);
		playing = active;
		playbackOutput.update(audioAttributes, active && hasOutput);
	}

	private void updatePlaybackState() {
		boolean active = isPlaying();
		if (wakeLock != null && wakeLock.isHeld() != active) {
			if (active)
				wakeLock.acquire();
			else
				wakeLock.release();
		}
		if (holder != null)
			holder.setKeepScreenOn(active && screenOnWhilePlaying);
		synchronized (routingListeners) {
			if (routed == (active && hasOutput))
				return;
			routed = active && hasOutput;
			routingListeners.forEach((listener, handler) -> handler.post(() -> {
				synchronized (routingListeners) {
					if (routingListeners.get(listener) != handler)
						return;
				}
				listener.onRoutingChanged(this);
			}));
		}
	}

	public void setOnBufferingUpdateListener(OnBufferingUpdateListener listener) {
		bufferingListener = listener;
		lastBufferPercent = -1;
	}

	private void reportBuffering(int percent) {
		if (lastBufferPercent == percent)
			return;
		lastBufferPercent = percent;
		OnBufferingUpdateListener listener = bufferingListener;
		postEvent(() -> {
			if (listener != null && listener == bufferingListener)
				listener.onBufferingUpdate(this, percent);
		});
	}

	public void setOnInfoListener(OnInfoListener listener) {
		onInfoListener = listener;
	}
	public void setAudioAttributes(AudioAttributes attributes) {
		if (attributes == null)
			throw new IllegalArgumentException("Cannot set audio attributes to null");
		synchronized (lock) {
			audioAttributes = attributes;
			playbackOutput.update(attributes, playing && hasOutput);
		}
	}

	public void setAudioStreamType(int streamType) {
		setAudioAttributes(new AudioAttributes.Builder().setLegacyStreamType(streamType).build());
	}

	/* AOSP MediaPlayer.setAudioSessionId(): the session the player's audio is attached to (native, set before
	 * setDataSource()); ATL keeps it for getAudioSessionId(), 0 until set */
	private int mAudioSessionId;

	public void setAudioSessionId(int sessionId) {
		mAudioSessionId = sessionId;
	}

	public int getAudioSessionId() { return mAudioSessionId; }

	public void setWakeMode(Context context, int mode) {
		android.os.PowerManager power = (android.os.PowerManager)context.getSystemService(Context.POWER_SERVICE);
		if (wakeLock != null && wakeLock.isHeld())
			wakeLock.release();
		wakeLock = power.newWakeLock(mode | android.os.PowerManager.ON_AFTER_RELEASE, MediaPlayer.class.getName());
		wakeLock.setReferenceCounted(false);
		updatePlaybackState();
	}

	/* AOSP MediaPlayer.TrackInfo: ATL lists the tracks of the data source with MediaExtractor (the inband tracks) */
	public static class TrackInfo implements Parcelable {
		public static final int MEDIA_TRACK_TYPE_UNKNOWN = 0;
		public static final int MEDIA_TRACK_TYPE_VIDEO = 1;
		public static final int MEDIA_TRACK_TYPE_AUDIO = 2;
		public static final int MEDIA_TRACK_TYPE_TIMEDTEXT = 3;
		public static final int MEDIA_TRACK_TYPE_SUBTITLE = 4;
		public static final int MEDIA_TRACK_TYPE_METADATA = 5;

		final int mTrackType;
		final MediaFormat mFormat;

		TrackInfo(Parcel in) {
			mTrackType = in.readInt();
			mFormat = new MediaFormat();
			mFormat.setString(MediaFormat.KEY_MIME, in.readString());
			mFormat.setString("language", in.readString());
			if (mTrackType == MEDIA_TRACK_TYPE_SUBTITLE) {
				mFormat.setInteger("is-autoselect", in.readInt());
				mFormat.setInteger("is-default", in.readInt());
				mFormat.setInteger("is-forced-subtitle", in.readInt());
			} else if (mTrackType == MEDIA_TRACK_TYPE_AUDIO) {
				if (in.readBoolean())
					mFormat.setInteger("haptic-channel-count", in.readInt());
			}
		}

		TrackInfo(int type, MediaFormat format) {
			mTrackType = type;
			mFormat = format;
		}

		public int getTrackType() {
			return mTrackType;
		}

		public String getLanguage() {
			String language = mFormat.getString("language");
			return language == null ? "und" : language;
		}

		public boolean hasHapticChannels() {
			return mFormat != null && mFormat.containsKey("haptic-channel-count") && mFormat.getInteger("haptic-channel-count") > 0;
		}

		/* the format is not exposed for audio and video because it is incomplete */
		public MediaFormat getFormat() {
			if (mTrackType == MEDIA_TRACK_TYPE_TIMEDTEXT || mTrackType == MEDIA_TRACK_TYPE_SUBTITLE)
				return mFormat;
			return null;
		}

		@Override
		public int describeContents() {
			return 0;
		}

		@Override
		public void writeToParcel(Parcel dest, int flags) {
			dest.writeInt(mTrackType);
			dest.writeString(mFormat.getString(MediaFormat.KEY_MIME));
			dest.writeString(getLanguage());
			if (mTrackType == MEDIA_TRACK_TYPE_SUBTITLE) {
				dest.writeInt(mFormat.getInteger("is-autoselect"));
				dest.writeInt(mFormat.getInteger("is-default"));
				dest.writeInt(mFormat.getInteger("is-forced-subtitle"));
			} else if (mTrackType == MEDIA_TRACK_TYPE_AUDIO) {
				boolean hasHapticChannels = mFormat.containsKey("haptic-channel-count");
				dest.writeBoolean(hasHapticChannels);
				if (hasHapticChannels)
					dest.writeInt(mFormat.getInteger("haptic-channel-count"));
			}
		}

		@Override
		public String toString() {
			StringBuilder out = new StringBuilder(128);
			out.append(getClass().getName());
			out.append('{');
			switch (mTrackType) {
			case MEDIA_TRACK_TYPE_VIDEO:
				out.append("VIDEO");
				break;
			case MEDIA_TRACK_TYPE_AUDIO:
				out.append("AUDIO");
				break;
			case MEDIA_TRACK_TYPE_TIMEDTEXT:
				out.append("TIMEDTEXT");
				break;
			case MEDIA_TRACK_TYPE_SUBTITLE:
				out.append("SUBTITLE");
				break;
			default:
				out.append("UNKNOWN");
				break;
			}
			out.append(", " + mFormat.toString());
			out.append("}");
			return out.toString();
		}

		static final Parcelable.Creator<TrackInfo> CREATOR = new Parcelable.Creator<TrackInfo>() {
			@Override
			public TrackInfo createFromParcel(Parcel in) {
				return new TrackInfo(in);
			}

			@Override
			public TrackInfo[] newArray(int size) {
				return new TrackInfo[size];
			}
		};
	}

	/* AOSP MediaPlayer.getTrackInfo(): IllegalStateException when there is no data source (AOSP: native invoke fails
	 * before setDataSource); the tracks are those the demuxer finds (the inband tracks) */
	public TrackInfo[] getTrackInfo() {
		if (nativePlayer == 0)
			throw new IllegalStateException();
		MediaExtractor extractor = new MediaExtractor();
		try {
			if (path != null)
				extractor.setDataSource(path);
			else if (fd != null)
				extractor.setDataSource(fd, fdOffset, fdLength);
			else if (dataSource != null)
				extractor.setDataSource(dataSource);
			else
				throw new IllegalStateException();
			TrackInfo[] tracks = new TrackInfo[extractor.getTrackCount()];
			for (int i = 0; i < tracks.length; i++) {
				MediaFormat format = extractor.getTrackFormat(i);
				String mime = format.getString(MediaFormat.KEY_MIME);
				int type = TrackInfo.MEDIA_TRACK_TYPE_UNKNOWN;
				if (mime != null) {
					if (mime.startsWith("video/"))
						type = TrackInfo.MEDIA_TRACK_TYPE_VIDEO;
					else if (mime.startsWith("audio/"))
						type = TrackInfo.MEDIA_TRACK_TYPE_AUDIO;
					else if (mime.startsWith("text/") || mime.equals("application/x-subrip"))
						type = TrackInfo.MEDIA_TRACK_TYPE_SUBTITLE;
				}
				tracks[i] = new TrackInfo(type, format);
			}
			synchronized (lock) {
				int count = tracks.length;
				tracks = java.util.Arrays.copyOf(tracks, count + textTracks.size());
				for (int i = 0; i < textTracks.size(); ++i)
					tracks[count + i] = textTracks.get(i).info;
			}
			return tracks;
		} catch (IOException e) {
			throw new IllegalStateException(e);
		} finally {
			extractor.release();
		}
	}

	public int getSelectedTrack(int trackType) {
		TrackInfo[] tracks = getTrackInfo();
		if (trackType == TrackInfo.MEDIA_TRACK_TYPE_TIMEDTEXT) {
			synchronized (lock) {
				if (selectedText != null)
					for (int i = 0; i < tracks.length; i++)
						if (tracks[i] == selectedText.info)
							return i;
			}
		} else if (trackType == TrackInfo.MEDIA_TRACK_TYPE_VIDEO || trackType == TrackInfo.MEDIA_TRACK_TYPE_AUDIO) {
			for (int i = 0; i < tracks.length; i++)
				if (tracks[i].getTrackType() == trackType)
					return i;
		}
		return -1;
	}

	public interface OnTimedTextListener {
		void onTimedText(MediaPlayer mp, TimedText text);
	}

	public interface OnTimedMetaDataAvailableListener {
		void onTimedMetaDataAvailable(MediaPlayer mp, TimedMetaData data);
	}

	public interface OnSubtitleDataListener {
		void onSubtitleData(MediaPlayer mp, SubtitleData data);
	}

	public interface OnMediaTimeDiscontinuityListener {
		void onMediaTimeDiscontinuity(MediaPlayer mp, MediaTimestamp mts);
	}

	public interface OnDrmConfigHelper {
		void onDrmConfig(MediaPlayer mp);
	}

	public interface OnDrmInfoListener {
		void onDrmInfo(MediaPlayer mp, DrmInfo drmInfo);
	}

	public interface OnDrmPreparedListener {
		void onDrmPrepared(MediaPlayer mp, int status);
	}

	public static final int PREPARE_DRM_STATUS_SUCCESS = 0;
	public static final int PREPARE_DRM_STATUS_PROVISIONING_NETWORK_ERROR = 1;
	public static final int PREPARE_DRM_STATUS_PROVISIONING_SERVER_ERROR = 2;
	public static final int PREPARE_DRM_STATUS_PREPARATION_ERROR = 3;

	private volatile OnTimedTextListener onTimedTextListener;
	private OnTimedMetaDataAvailableListener onTimedMetaDataAvailableListener;
	private OnSubtitleDataListener onSubtitleDataListener;
	private OnMediaTimeDiscontinuityListener onMediaTimeDiscontinuityListener;
	private OnDrmConfigHelper onDrmConfigHelper;
	private OnDrmInfoListener onDrmInfoListener;
	private OnDrmPreparedListener onDrmPreparedListener;

	public void setOnTimedTextListener(OnTimedTextListener listener) {
		onTimedTextListener = listener;
	}

	public void setOnTimedMetaDataAvailableListener(OnTimedMetaDataAvailableListener listener) {
		onTimedMetaDataAvailableListener = listener;
	}

	public void setOnSubtitleDataListener(OnSubtitleDataListener listener, Handler handler) {
		if (listener == null)
			throw new IllegalArgumentException("Illegal null listener");
		if (handler == null)
			throw new IllegalArgumentException("Illegal null handler");
		onSubtitleDataListener = listener;
	}

	public void setOnSubtitleDataListener(OnSubtitleDataListener listener) {
		if (listener == null)
			throw new IllegalArgumentException("Illegal null listener");
		onSubtitleDataListener = listener;
	}

	public void clearOnSubtitleDataListener() {
		onSubtitleDataListener = null;
	}

	public void setOnMediaTimeDiscontinuityListener(OnMediaTimeDiscontinuityListener listener, Handler handler) {
		if (listener == null)
			throw new IllegalArgumentException("Illegal null listener");
		if (handler == null)
			throw new IllegalArgumentException("Illegal null handler");
		onMediaTimeDiscontinuityListener = listener;
	}

	public void setOnMediaTimeDiscontinuityListener(OnMediaTimeDiscontinuityListener listener) {
		if (listener == null)
			throw new IllegalArgumentException("Illegal null listener");
		onMediaTimeDiscontinuityListener = listener;
	}

	public void clearOnMediaTimeDiscontinuityListener() {
		onMediaTimeDiscontinuityListener = null;
	}

	public void setOnDrmConfigHelper(OnDrmConfigHelper listener) {
		onDrmConfigHelper = listener;
	}

	public void setOnDrmInfoListener(OnDrmInfoListener listener) {
		onDrmInfoListener = listener;
	}

	public void setOnDrmInfoListener(OnDrmInfoListener listener, Handler handler) {
		onDrmInfoListener = listener;
	}

	public void setOnDrmPreparedListener(OnDrmPreparedListener listener) {
		onDrmPreparedListener = listener;
	}

	public void setOnDrmPreparedListener(OnDrmPreparedListener listener, Handler handler) {
		onDrmPreparedListener = listener;
	}

	/* AOSP MediaPlayer.DrmInfo: ATL's demuxer reports no DRM scheme, so no instance is ever handed out */
	public static final class DrmInfo {
		private final Map<UUID, byte[]> mapPssh;
		private final UUID[] supportedSchemes;

		private DrmInfo(Map<UUID, byte[]> pssh, UUID[] supportedSchemes) {
			mapPssh = pssh;
			this.supportedSchemes = supportedSchemes;
		}

		public Map<UUID, byte[]> getPssh() {
			return mapPssh;
		}

		public UUID[] getSupportedSchemes() {
			return supportedSchemes;
		}
	}

	public static final class NoDrmSchemeException extends MediaDrmException {
		public NoDrmSchemeException(String detailMessage) {
			super(detailMessage);
		}
	}

	public static final class ProvisioningNetworkErrorException extends MediaDrmException {
		public ProvisioningNetworkErrorException(String detailMessage) {
			super(detailMessage);
		}
	}

	public static final class ProvisioningServerErrorException extends MediaDrmException {
		public ProvisioningServerErrorException(String detailMessage) {
			super(detailMessage);
		}
	}

	public static final class MetricsConstants {
		private MetricsConstants() {}

		public static final String MIME_TYPE_VIDEO = "android.media.mediaplayer.video.mime";
		public static final String CODEC_VIDEO = "android.media.mediaplayer.video.codec";
		public static final String WIDTH = "android.media.mediaplayer.width";
		public static final String HEIGHT = "android.media.mediaplayer.height";
		public static final String FRAMES = "android.media.mediaplayer.frames";
		public static final String FRAMES_DROPPED = "android.media.mediaplayer.dropped";
		public static final String MIME_TYPE_AUDIO = "android.media.mediaplayer.audio.mime";
		public static final String CODEC_AUDIO = "android.media.mediaplayer.audio.codec";
		public static final String DURATION = "android.media.mediaplayer.durationMs";
		public static final String PLAYING = "android.media.mediaplayer.playingMs";
		public static final String ERRORS = "android.media.mediaplayer.err";
		public static final String ERROR_CODE = "android.media.mediaplayer.errcode";
	}

	/* AOSP MediaPlayer DRM methods with no DRM scheme active (mActiveDrmScheme false, mDrmInfo null): the player has
	 * to be prepared for getDrmInfo(), which then returns null for unprotected media */
	public DrmInfo getDrmInfo() {
		if (nativePlayer == 0)
			throw new IllegalStateException("The Player has not been prepared yet");
		return null;
	}

	public void prepareDrm(UUID uuid) throws UnsupportedSchemeException, ResourceBusyException, ProvisioningNetworkErrorException, ProvisioningServerErrorException {
		throw new IllegalStateException("prepareDrm(): Wrong usage: The player must be prepared and DRM info be retrieved before this call.");
	}

	public void releaseDrm() throws NoDrmSchemeException {
		throw new NoDrmSchemeException("releaseDrm: No active DRM scheme to release.");
	}

	public MediaDrm.KeyRequest getKeyRequest(byte[] keySetId, byte[] initData, String mimeType, int keyType, Map<String, String> optionalParameters) throws NoDrmSchemeException {
		throw new NoDrmSchemeException("getKeyRequest: Has to set a DRM scheme first.");
	}

	public byte[] provideKeyResponse(byte[] keySetId, byte[] response) throws NoDrmSchemeException, DeniedByServerException {
		throw new NoDrmSchemeException("getKeyRequest: Has to set a DRM scheme first.");
	}

	public void restoreKeys(byte[] keySetId) throws NoDrmSchemeException {
		throw new NoDrmSchemeException("restoreKeys: Has to set a DRM scheme first.");
	}

	public String getDrmPropertyString(String propertyName) throws NoDrmSchemeException {
		throw new NoDrmSchemeException("getDrmPropertyString: Has to prepareDrm() first.");
	}

	public void setDrmPropertyString(String propertyName, String value) throws NoDrmSchemeException {
		throw new NoDrmSchemeException("setDrmPropertyString: Has to prepareDrm() first.");
	}

	/* AOSP MediaPlayer.getTimestamp() */
	public MediaTimestamp getTimestamp() {
		try {
			return new MediaTimestamp(getCurrentPosition() * 1000L, System.nanoTime(), isPlaying() ? getPlaybackParams().getSpeed() : 0.f);
		} catch (IllegalStateException e) {
			return null;
		}
	}

	/* The ALSA player uses the same default output as AudioTrack. */
	private AudioDeviceInfo mPreferredDevice;

	@Override
	public boolean setPreferredDevice(AudioDeviceInfo deviceInfo) {
		if (deviceInfo != null && (!deviceInfo.isSink() || deviceInfo.getId() != 1))
			return false;
		mPreferredDevice = deviceInfo;
		return true;
	}

	@Override
	public AudioDeviceInfo getPreferredDevice() {
		return mPreferredDevice;
	}

	@Override
	public AudioDeviceInfo getRoutedDevice() {
		if (!isPlaying() || !hasOutput)
			return null;
		return new AudioDeviceInfo(1, AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, "default", true);
	}

	public List<AudioDeviceInfo> getRoutedDevices() {
		AudioDeviceInfo device = getRoutedDevice();
		List<AudioDeviceInfo> devices = new ArrayList<>();
		if (device != null)
			devices.add(device);
		return devices;
	}

	@Override
	public void addOnRoutingChangedListener(AudioRouting.OnRoutingChangedListener listener, Handler handler) {
		synchronized (routingListeners) {
			if (listener != null)
				routingListeners.putIfAbsent(listener, handler != null ? handler : eventHandler);
		}
	}

	@Override
	public void removeOnRoutingChangedListener(AudioRouting.OnRoutingChangedListener listener) {
		synchronized (routingListeners) {
			routingListeners.remove(listener);
		}
	}

	private static native int native_bufferedPercent(long player, boolean video);
	private static native boolean native_hasOutput(long player);
	private static native long native_open(String path, int fd, long offset, long length, MediaDataSource dataSource);
	private static native int native_getDuration(long player);
	private static native int native_step(long player, float left, float right, boolean looping);
	private static native void native_pause(long player);
	private static native void native_drain(long player);
	private static native void native_setPlaybackRate(long player, float speed, float pitch);
	private static native void native_seek(long player, int msec, boolean user);
	private static native long native_clock(long player);
	private static native int native_getVideoSize(long player);
	private static native int native_videoDecode(long player);
	private static native void native_videoSeek(long player, int msec);
	private static native long native_videoTexture(long player);
	private static native void native_showTexture(long widget, long texture, boolean crop);
	private static native void native_release(long player);
	private final VolumeShaper.Mixer shapers = new VolumeShaper.Mixer();

	@Override public VolumeShaper createVolumeShaper(VolumeShaper.Configuration configuration) {
		return shapers.create(configuration);
	}
	public static final String MEDIA_MIMETYPE_TEXT_SUBRIP = MediaFormat.MIMETYPE_TEXT_SUBRIP;
	public static final int MEDIA_INFO_METADATA_UPDATE = 802;
	public static final int MEDIA_INFO_TIMED_TEXT_ERROR = 900;

	private static final class Cue {
		final long start, end;
		final TimedText text;

		Cue(long start, long end, String text) {
			this.start = start;
			this.end = end;
			this.text = new TimedText(text, null);
		}
	}

	static final class TextTrack {
		private static final java.util.regex.Pattern TIME = java.util.regex.Pattern.compile(
		    "(\\d{1,6}):(\\d{2}):(\\d{2})[,.](\\d{3})");
		final TrackInfo info;
		private final List<Cue> cues = new ArrayList<>();

		TextTrack() {
			MediaFormat format = new MediaFormat();
			format.setString(MediaFormat.KEY_MIME, MEDIA_MIMETYPE_TEXT_SUBRIP);
			format.setInteger("is-timed-text", 1);
			info = new TrackInfo(TrackInfo.MEDIA_TRACK_TYPE_TIMEDTEXT, format);
		}

		private static long time(java.util.regex.Matcher m) {
			return ((Long.parseLong(m.group(1)) * 60 + Integer.parseInt(m.group(2))) * 60
			    + Integer.parseInt(m.group(3))) * 1000 + Integer.parseInt(m.group(4));
		}

		void read(BufferedReader in) throws IOException {
			List<Cue> loaded = new ArrayList<>();
			String line;
			while ((line = in.readLine()) != null) {
				if (!line.contains("-->"))
					continue;
				java.util.regex.Matcher m = TIME.matcher(line);
				if (!m.find()) continue;
				long start = time(m);
				if (!m.find()) continue;
				long end = time(m);
				StringBuilder text = new StringBuilder();
				while ((line = in.readLine()) != null && !line.trim().isEmpty()) {
					if (text.length() > 0) text.append('\n');
					text.append(line);
				}
				if (end > start && text.length() > 0)
					loaded.add(new Cue(start, end, text.toString()));
			}
			if (loaded.isEmpty()) throw new IOException();
			loaded.sort((a, b) -> Long.compare(a.start, b.start));
			synchronized (this) {
				cues.addAll(loaded);
			}
		}

		synchronized TimedText at(int millis) {
			int low = 0, high = cues.size();
			while (low < high) {
				int mid = (low + high) >>> 1;
				if (cues.get(mid).start <= millis) low = mid + 1;
				else high = mid;
			}
			return low > 0 && millis < cues.get(low - 1).end ? cues.get(low - 1).text : null;
		}
	}

	private final List<TextTrack> textTracks = new ArrayList<>();
	private TextTrack selectedText;
	private TimedText visibleCue;

	private void updateTimedText(int millis) {
		synchronized (lock) {
			TimedText cue = selectedText == null ? null : selectedText.at(millis);
			if (visibleCue == cue) return;
			visibleCue = cue;
			postEvent(() -> {
				OnTimedTextListener listener = onTimedTextListener;
				if (listener != null) listener.onTimedText(this, cue);
			});
		}
	}

	private static void checkTextType(String mime) {
		if (!MEDIA_MIMETYPE_TEXT_SUBRIP.equals(mime))
			throw new IllegalArgumentException();
	}

	public void addTimedTextSource(Context context, Uri uri, String mime) throws IOException {
		if (uri.getScheme() == null || "file".equals(uri.getScheme())) {
			addTimedTextSource(uri.getPath(), mime);
			return;
		}
		checkTextType(mime);
		try (AssetFileDescriptor afd = context.getContentResolver().openAssetFileDescriptor(uri, "r")) {
			if (afd != null) addTimedTextSource(afd.getFileDescriptor(), afd.getStartOffset(),
			    afd.getDeclaredLength() < 0 ? Long.MAX_VALUE : afd.getDeclaredLength(), mime);
		}
	}

	public void addTimedTextSource(String path, String mime) throws IOException {
		checkTextType(mime);
		try (FileInputStream in = new FileInputStream(path)) {
			addTimedTextSource(in.getFD(), mime);
		}
	}

	public void addTimedTextSource(FileDescriptor fd, String mime) {
		addTimedTextSource(fd, 0, Long.MAX_VALUE, mime);
	}

	public void addTimedTextSource(FileDescriptor fd, long offset, long length, String mime) {
		checkTextType(mime);
		if (offset < 0 || length < 0) throw new IllegalArgumentException();
		final FileDescriptor copy;
		try {
			copy = Os.dup(fd);
		} catch (ErrnoException e) {
			throw new RuntimeException(e);
		}
		final int gen = generation;
		TextTrack track = new TextTrack();
		synchronized (lock) {
			textTracks.add(track);
		}
		// pread keeps the caller's file position intact even though dup shares it.
		new Thread(() -> {
			InputStream source = new InputStream() {
				long consumed;
				@Override public int read(byte[] b, int off, int len) throws IOException {
					if (len == 0) return 0;
					if (consumed >= length || offset > Long.MAX_VALUE - consumed) return -1;
					try {
						int count = Os.pread(copy, b, off, (int)Math.min(len, length - consumed), offset + consumed);
						consumed += count;
						return count == 0 ? -1 : count;
					} catch (ErrnoException e) {
						throw new IOException(e);
					}
				}
				@Override public int read() throws IOException {
					byte[] one = new byte[1];
					return read(one, 0, 1) < 0 ? -1 : one[0] & 255;
				}
			};
			int result;
			try (BufferedReader in = new BufferedReader(new InputStreamReader(source, "UTF-8"))) {
				track.read(in);
				result = MEDIA_INFO_METADATA_UPDATE;
			} catch (IOException e) {
				result = MEDIA_INFO_TIMED_TEXT_ERROR;
			} finally {
				closeDescriptor(copy);
			}
			final int info = result;
			postEvent(() -> {
				if (gen != generation) return;
				if (onInfoListener != null) onInfoListener.onInfo(this, info, 0);
				synchronized (lock) {
					if (selectedText == track) updateTimedText(position);
				}
			});
		}, "TimedTextReadThread").start();
	}

	public void selectTrack(int index) {
		selectTextTrack(index, true);
	}

	public void deselectTrack(int index) {
		selectTextTrack(index, false);
	}

	private void selectTextTrack(int index, boolean select) {
		TrackInfo[] tracks = getTrackInfo();
		if (index < 0 || index >= tracks.length) return;
		synchronized (lock) {
			for (TextTrack track : textTracks) {
				if (track.info == tracks[index] && (select || selectedText == track)) {
					selectedText = select ? track : null;
					updateTimedText(position);
					return;
				}
			}
		}
	}

	// No auxiliary effect engines are present. Zero detaches an effect.
	public void attachAuxEffect(int effectId) {
		if (nativePlayer == 0) throw new IllegalStateException();
		if (effectId != 0) postEvent(() -> error(MEDIA_ERROR_UNKNOWN, -22));
	}

	public void setAuxEffectSendLevel(float level) {
		if (Float.isNaN(level)) throw new IllegalArgumentException();
		synchronized (lock) {
			auxEffectSendLevel = Math.max(0f, Math.min(1f, level));
		}
	}

	private float auxEffectSendLevel;

	static final class PlaybackMetrics {
		int frames, dropped, errors, errorCode;
		private boolean active;
		private long started, elapsed;

		void setPlaying(boolean playing, long now) {
			if (active == playing)
				return;
			if (playing)
				started = now;
			else
				elapsed += now - started;
			active = playing;
		}

		PersistableBundle snapshot(long now, int duration, int width, int height) {
			PersistableBundle values = new PersistableBundle();
			values.putLong(MetricsConstants.PLAYING, (elapsed + (active ? now - started : 0)) / 1000000L);
			if (duration >= 0)
				values.putLong(MetricsConstants.DURATION, duration);
			if (width > 0 && height > 0) {
				values.putInt(MetricsConstants.WIDTH, width);
				values.putInt(MetricsConstants.HEIGHT, height);
				values.putInt(MetricsConstants.FRAMES, frames);
				values.putInt(MetricsConstants.FRAMES_DROPPED, dropped);
			}
			values.putInt(MetricsConstants.ERRORS, errors);
			if (errors > 0)
				values.putInt(MetricsConstants.ERROR_CODE, errorCode);
			return values;
		}
	}

	public PersistableBundle getMetrics() {
		synchronized (lock) {
			return metrics.snapshot(System.nanoTime(), duration, videoWidth, videoHeight);
		}
	}
	private SyncParams sync = new SyncParams().allowDefaults().setFrameRate(0);

	public SyncParams getSyncParams() {
		synchronized (lock) {
			if (nativePlayer == 0) throw new IllegalStateException();
			return new SyncParams().merged(sync);
		}
	}

	public void setSyncParams(SyncParams params) {
		synchronized (lock) {
			if (nativePlayer == 0) throw new IllegalStateException();
			SyncParams next = sync.merged(params);
			int source = next.getSyncSource();
			int mode = next.getAudioAdjustMode();
			// The renderer follows the audio clock when present and the system clock otherwise.
			if (source != SyncParams.SYNC_SOURCE_DEFAULT && source !=
			    (hasOutput ? SyncParams.SYNC_SOURCE_AUDIO : SyncParams.SYNC_SOURCE_SYSTEM_CLOCK)
			    || mode < SyncParams.AUDIO_ADJUST_MODE_DEFAULT || mode > SyncParams.AUDIO_ADJUST_MODE_RESAMPLE
			    || !Float.isFinite(next.getFrameRate()) || !Float.isFinite(next.getTolerance()))
				throw new IllegalArgumentException();
			sync = next;
		}
	}
}
