package android.media.audiofx;

import android.media.AudioFormat;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import java.lang.ref.WeakReference;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Arrays;
import java.util.concurrent.CopyOnWriteArrayList;

/** Visualization of PCM accepted by AudioTrack in this process. No system mix is captured. */
public class Visualizer {
	private OnServerDiedListener mServerDiedListener = null;

	public static final int STATE_UNINITIALIZED = 0;
	public static final int STATE_INITIALIZED = 1;
	public static final int STATE_ENABLED = 2;

	public static final int SCALING_MODE_NORMALIZED = 0;
	public static final int SCALING_MODE_AS_PLAYED = 1;

	public static final int MEASUREMENT_MODE_NONE = 0;
	public static final int MEASUREMENT_MODE_PEAK_RMS = 1 << 0;

	public static final int SUCCESS = 0;
	public static final int ERROR = -1;
	public static final int ALREADY_EXISTS = -2;
	public static final int ERROR_NO_INIT = -3;
	public static final int ERROR_BAD_VALUE = -4;
	public static final int ERROR_INVALID_OPERATION = -5;
	public static final int ERROR_NO_MEMORY = -6;
	public static final int ERROR_DEAD_OBJECT = -7;

	private static final int MIN_SIZE = 128;
	private static final int MAX_SIZE = 1024;
	private static final int MIN_INTERVAL_MS = 50;
	private static final CopyOnWriteArrayList<WeakReference<Visualizer>> active = new CopyOnWriteArrayList<>();
	private final WeakReference<Visualizer> registration = new WeakReference<>(this);
	private final int session;
	private int state = STATE_INITIALIZED;
	private int scaling = SCALING_MODE_NORMALIZED;
	private int measurements;
	private float[] samples = new float[MAX_SIZE];
	private int cursor;
	private int samplingRate;
	private long lastWrite;
	private Handler events;
	private int intervalMs;
	private boolean captureWaveform;
	private boolean captureSpectrum;
	private OnDataCaptureListener listener;

	public Visualizer(int audioSession) {
		if (audioSession < 0)
			throw new IllegalArgumentException();
		if (audioSession == 0)
			throw new UnsupportedOperationException();
		if (android.content.pm.PackageManager.deniedByUser("android.permission.RECORD_AUDIO"))
			throw new SecurityException();
		session = audioSession;
	}

	public static int[] getCaptureSizeRange() { return new int[] {MIN_SIZE, MAX_SIZE}; }

	// Android expresses listener rates in millihertz.
	public static int getMaxCaptureRate() { return 1000000 / MIN_INTERVAL_MS; }

	private void checkInitialized() {
		if (state == STATE_UNINITIALIZED)
			throw new IllegalStateException();
	}

	private void checkEnabled() {
		if (state != STATE_ENABLED)
			throw new IllegalStateException();
		if (SystemClock.elapsedRealtime() - lastWrite > 500)
			Arrays.fill(samples, 0);
	}

	public synchronized boolean getEnabled() {
		checkInitialized();
		return state == STATE_ENABLED;
	}

	public synchronized int setEnabled(boolean enable) {
		checkInitialized();
		if (getEnabled() == enable)
			return SUCCESS;
		if (enable) {
			state = STATE_ENABLED;
			active.add(registration);
			schedule();
		} else {
			state = STATE_INITIALIZED;
			active.remove(registration);
			if (events != null)
				events.removeCallbacks(capture);
			Arrays.fill(samples, 0);
			cursor = 0;
		}
		return SUCCESS;
	}

	public synchronized int getCaptureSize() {
		checkInitialized();
		return samples.length;
	}

	public synchronized int setCaptureSize(int size) {
		if (state != STATE_INITIALIZED)
			throw new IllegalStateException();
		if (size < MIN_SIZE || size > MAX_SIZE || Integer.bitCount(size) != 1)
			throw new IllegalArgumentException();
		samples = new float[size];
		cursor = 0;
		return SUCCESS;
	}

	public synchronized int setScalingMode(int mode) {
		checkInitialized();
		if (mode != SCALING_MODE_NORMALIZED && mode != SCALING_MODE_AS_PLAYED)
			return ERROR_BAD_VALUE;
		scaling = mode;
		return SUCCESS;
	}

	public synchronized int getScalingMode() {
		checkInitialized();
		return scaling;
	}

	public synchronized int setMeasurementMode(int mode) {
		checkInitialized();
		if ((mode & ~MEASUREMENT_MODE_PEAK_RMS) != 0)
			return ERROR_BAD_VALUE;
		measurements = mode;
		return SUCCESS;
	}

	public synchronized int getMeasurementMode() {
		checkInitialized();
		return measurements;
	}

	public synchronized int getSamplingRate() {
		checkInitialized();
		return samplingRate;
	}

	/** @hide Called only after native_write accepts whole PCM frames. */
	public static void onPcmWritten(int sessionId, Object data, int offset, int frames, int channels,
	                                int encoding, int sampleRate, float gain) {
		if (active.isEmpty() || frames <= 0 || channels <= 0)
			return;
		for (WeakReference<Visualizer> ref : active) {
			Visualizer visualizer = ref.get();
			if (visualizer == null)
				active.remove(ref);
			else if (sessionId == visualizer.session)
				visualizer.accept(data, offset, frames, channels, encoding, sampleRate, gain);
		}
	}

	private synchronized void accept(Object data, int offset, int frames, int channels, int encoding,
	                                 int rate, float gain) {
		if (state != STATE_ENABLED)
			return;
		int bytes;
		switch (encoding) {
			case AudioFormat.ENCODING_PCM_8BIT: bytes = 1; break;
			case AudioFormat.ENCODING_PCM_16BIT: bytes = 2; break;
			case AudioFormat.ENCODING_PCM_24BIT_PACKED: bytes = 3; break;
			case AudioFormat.ENCODING_PCM_32BIT:
			case AudioFormat.ENCODING_PCM_FLOAT: bytes = 4; break;
			default: return;
		}
		ByteBuffer buffer = data instanceof byte[] ? ByteBuffer.wrap((byte[]) data).order(ByteOrder.nativeOrder()) : null;
		int first = Math.max(0, frames - samples.length);
		if (buffer != null)
			buffer.position(offset + first * bytes * channels);
		for (int frame = first; frame < frames; frame++) {
			float sum = 0;
			for (int channel = 0; channel < channels; ++channel) {
				int index = frame * channels + channel;
				if (data instanceof float[]) {
					sum += ((float[]) data)[offset + index];
				} else if (data instanceof short[]) {
					if (bytes == 2) {
						sum += ((short[]) data)[offset + index] / 32768f;
					} else if (bytes == 1) {
						int packed = ((short[]) data)[offset + index / 2];
						int unsigned = (packed >>> (8 * (index & 1))) & 255;
						sum += (unsigned - 128) / 128f;
					} else {
						return;
					}
				} else if (buffer != null) {
					switch (encoding) {
						case AudioFormat.ENCODING_PCM_8BIT:
							sum += ((buffer.get() & 255) - 128) / 128f;
							break;
						case AudioFormat.ENCODING_PCM_16BIT:
							sum += buffer.getShort() / 32768f;
							break;
						case AudioFormat.ENCODING_PCM_24BIT_PACKED:
							int pcm = (buffer.get() & 255) | ((buffer.get() & 255) << 8) | (buffer.get() << 16);
							sum += pcm / 8388608f;
							break;
						case AudioFormat.ENCODING_PCM_32BIT:
							sum += buffer.getInt() / 2147483648f;
							break;
						case AudioFormat.ENCODING_PCM_FLOAT:
							sum += buffer.getFloat();
							break;
					}
				}
			}
			float value = sum * gain / channels;
			samples[cursor] = Float.isNaN(value) ? 0 : Math.max(-1f, Math.min(1f, value));
			cursor = (cursor + 1) % samples.length;
		}
		samplingRate = rate * 1000;
		lastWrite = SystemClock.elapsedRealtime();
	}

	public synchronized int getWaveForm(byte[] waveform) {
		checkEnabled();
		if (waveform.length < samples.length)
			throw new IllegalArgumentException();
		float peak = 0;
		if (scaling == SCALING_MODE_NORMALIZED)
			for (float sample : samples)
				peak = Math.max(peak, Math.abs(sample));
		float scale = peak > 0 ? 127 / peak : 128;
		for (int i = 0; i < samples.length; i++) {
			int value = 128 + Math.round(samples[(cursor + i) % samples.length] * scale);
			waveform[i] = (byte) Math.max(0, Math.min(255, value));
		}
		return SUCCESS;
	}

	// Radix-2 real input transform. The first two bytes contain DC and
	// Nyquist, followed by signed real/imaginary pairs for positive bins.
	public synchronized int getFft(byte[] fft) {
		checkEnabled();
		int n = samples.length;
		if (fft.length < n)
			throw new IllegalArgumentException();
		byte[] wave = new byte[n];
		getWaveForm(wave);
		double[] re = new double[n], im = new double[n];
		int shift = 32 - Integer.numberOfTrailingZeros(n);
		for (int i = 0; i < n; ++i)
			re[Integer.reverse(i) >>> shift] = (wave[i] & 255) - 128;
		for (int size = 2; size <= n; size *= 2) {
			for (int k = 0; k < size / 2; ++k) {
				double phase = -2 * Math.PI * k / size;
				double c = Math.cos(phase), s = Math.sin(phase);
				for (int a = k; a < n; a += size) {
					int b = a + size / 2;
					double x = c * re[b] - s * im[b];
					double y = c * im[b] + s * re[b];
					re[b] = re[a] - x;
					im[b] = im[a] - y;
					re[a] += x;
					im[a] += y;
				}
			}
		}
		fft[0] = (byte) Math.round(re[0] / n);
		fft[1] = (byte) Math.round(re[n / 2] / n);
		for (int i = 1; i < n / 2; i++) {
			fft[2 * i] = (byte) Math.round(re[i] / n);
			fft[2 * i + 1] = (byte) Math.round(im[i] / n);
		}
		return SUCCESS;
	}

	public static final class MeasurementPeakRms {
		public int mPeak;
		public int mRms;
	}

	private static int millibels(double level) {
		return level <= 0 ? -9600 : (int) Math.max(-9600, Math.round(2000 * Math.log10(level)));
	}

	public synchronized int getMeasurementPeakRms(MeasurementPeakRms measurement) {
		if (measurement == null)
			return ERROR_BAD_VALUE;
		checkEnabled();
		if ((measurements & MEASUREMENT_MODE_PEAK_RMS) == 0)
			return ERROR_INVALID_OPERATION;
		double peak = 0;
		double energy = 0;
		for (float sample : samples) {
			peak = Math.max(peak, Math.abs(sample));
			energy += sample * sample;
		}
		measurement.mPeak = millibels(peak);
		measurement.mRms = millibels(Math.sqrt(energy / samples.length));
		return SUCCESS;
	}

	public interface OnServerDiedListener {
		void onServerDied();
	}

	public synchronized int setServerDiedListener(OnServerDiedListener listener) {
		if (state == STATE_UNINITIALIZED)
			return ERROR_NO_INIT;
		mServerDiedListener = listener;
		return SUCCESS;
	}

	public synchronized void release() {
		if (state == STATE_UNINITIALIZED)
			return;
		setEnabled(false);
		listener = null;
		events = null;
		mServerDiedListener = null;
		state = STATE_UNINITIALIZED;
	}

	private void schedule() {
		if (state == STATE_ENABLED && events != null && listener != null && (captureWaveform || captureSpectrum))
			events.postDelayed(capture, intervalMs);
	}

	private final Runnable capture = new Runnable() {
		@Override public void run() {
			OnDataCaptureListener target;
			byte[] wave = null, spectrum = null;
			int rate;
			synchronized (Visualizer.this) {
				target = listener;
				if (target == null || state != STATE_ENABLED)
					return;
				if (captureWaveform)
					getWaveForm(wave = new byte[samples.length]);
				if (captureSpectrum)
					getFft(spectrum = new byte[samples.length]);
				rate = samplingRate;
				schedule();
			}
			if (wave != null)
				target.onWaveFormDataCapture(Visualizer.this, wave, rate);
			if (spectrum != null)
				target.onFftDataCapture(Visualizer.this, spectrum, rate);
		}
	};

	public synchronized int setDataCaptureListener(OnDataCaptureListener listener, int rate, boolean waveform, boolean fft) {
		if (state == STATE_UNINITIALIZED)
			return ERROR_NO_INIT;
		if (listener != null && (rate <= 0 || rate > getMaxCaptureRate()))
			return ERROR_BAD_VALUE;
		if (events != null)
			events.removeCallbacks(capture);
		if (listener != null && events == null) {
			Looper looper = Looper.myLooper() == null ? Looper.getMainLooper() : Looper.myLooper();
			if (looper == null)
				return ERROR_NO_INIT;
			events = new Handler(looper);
		}
		this.listener = listener;
		captureWaveform = waveform;
		captureSpectrum = fft;
		if (listener != null)
			intervalMs = (1000000 + rate - 1) / rate;
		schedule();
		return SUCCESS;
	}

	public interface OnDataCaptureListener {
		void onWaveFormDataCapture(Visualizer visualizer, byte[] waveform, int samplingRate);

		void onFftDataCapture(Visualizer visualizer, byte[] fft, int samplingRate);
	}
}
