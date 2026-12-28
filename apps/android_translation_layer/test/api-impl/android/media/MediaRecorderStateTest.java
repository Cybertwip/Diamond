/*
 * Recorder configuration and recording observers without opening capture devices.
 */
package android.media;

import java.io.IOException;
import android.media.metrics.LogSessionId;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.PersistableBundle;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

public class MediaRecorderStateTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
	}

	public void testPrepareNeedsSourceAndFile() throws IOException {
		MediaRecorder r = new MediaRecorder();
		r.setAudioSource(MediaRecorder.AudioSource.MIC);
		r.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4);
		r.setAudioEncoder(MediaRecorder.AudioEncoder.AAC);
		try {
			r.prepare();
			fail("prepare() without an output file");
		} catch (IllegalStateException expected) {
		}
		r.reset();
		r.setOutputFile("/nonexistent/a.m4a");
		try {
			r.prepare();
			fail("prepare() without an audio source");
		} catch (IllegalStateException expected) {
		}
	}

	public void testStartNeedsPrepare() {
		MediaRecorder r = new MediaRecorder();
		r.setAudioSource(MediaRecorder.AudioSource.MIC);
		try {
			r.start();
			fail("start() before prepare()");
		} catch (IllegalStateException expected) {
		}
		assertEquals(0, r.getMaxAmplitude());
	}

	public void testVideoNeedsOutputBeforeOpeningCamera() throws IOException {
		MediaRecorder r = new MediaRecorder();
		r.setVideoSource(MediaRecorder.VideoSource.CAMERA);
		try {
			r.prepare();
			fail("prepare() without an output");
		} catch (IllegalStateException expected) {
		}
	}

	public void testProfilesCaptureRateAndReset() {
		MediaRecorder r = new MediaRecorder();
		r.setVideoSource(MediaRecorder.VideoSource.SURFACE);
		r.setVideoProfile(new EncoderProfiles.VideoProfile(MediaRecorder.VideoEncoder.H264, 800, 480, 25, 400000, 0));
		r.setOrientationHint(90);
		r.setAudioSource(MediaRecorder.AudioSource.MIC);
		r.setAudioProfile(new EncoderProfiles.AudioProfile(MediaRecorder.AudioEncoder.AAC, 2, 44100, 128000, 0));
		r.setLogSessionId(new LogSessionId("recording"));
		assertEquals("recording", r.getLogSessionId().getStringId());
		PersistableBundle before = r.getMetrics();
		assertEquals(44100, before.getInt(MediaRecorder.MetricsConstants.AUDIO_SAMPLERATE));
		assertEquals(2, before.getInt(MediaRecorder.MetricsConstants.AUDIO_CHANNELS));
		assertEquals(128000, before.getInt(MediaRecorder.MetricsConstants.AUDIO_BITRATE));
		assertEquals(90, before.getInt(MediaRecorder.MetricsConstants.ROTATION));
		assertEquals(25, before.getInt(MediaRecorder.MetricsConstants.FRAMERATE));
		assertEquals(800, before.getInt(MediaRecorder.MetricsConstants.WIDTH));
		assertEquals(480, before.getInt(MediaRecorder.MetricsConstants.HEIGHT));
		assertEquals(400000, before.getInt(MediaRecorder.MetricsConstants.VIDEO_BITRATE));
		r.setCaptureRate(0.5);
		assertFalse(r.getMetrics().containsKey(MediaRecorder.MetricsConstants.AUDIO_CHANNELS));
		assertEquals(0.5, r.getMetrics().getDouble(MediaRecorder.MetricsConstants.CAPTURE_FPS), 0.0);
		assertFalse(before.containsKey(MediaRecorder.MetricsConstants.CAPTURE_FPS));
		r.reset();
		assertSame(LogSessionId.LOG_SESSION_ID_NONE, r.getLogSessionId());
		assertTrue(r.getMetrics().isEmpty());
	}

	public void testPrivacyInputAndBounds() throws IOException {
		MediaRecorder r = new MediaRecorder();
		try { r.setPrivacySensitive(true); fail(); } catch (IllegalStateException expected) {}
		r.setAudioSource(MediaRecorder.AudioSource.CAMCORDER);
		assertTrue(r.isPrivacySensitive());
		r.setPrivacySensitive(false);
		assertFalse(r.isPrivacySensitive());
		r.setLocation(-90, 180);
		try { r.setLocation(91, 0); fail(); } catch (IllegalArgumentException expected) {}
		try { r.setLocation(0, Float.NaN); fail(); } catch (IllegalArgumentException expected) {}
		try { r.setCaptureRate(Double.POSITIVE_INFINITY); fail(); } catch (IllegalArgumentException expected) {}
		try { r.setCaptureRate(-1); fail(); } catch (IllegalArgumentException expected) {}
		try { r.setPreferredMicrophoneFieldDimension(1.1f); fail(); } catch (IllegalArgumentException expected) {}
		AudioDeviceInfo mic = new AudioDeviceInfo(2, AudioDeviceInfo.TYPE_BUILTIN_MIC, "default", false);
		assertTrue(r.setPreferredDevice(mic));
		assertFalse(r.setPreferredDevice(new AudioDeviceInfo(1, AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, "default", true)));
		assertSame(mic, r.getPreferredDevice());
		assertTrue(r.getRoutedDevices().isEmpty());
		assertTrue(r.getActiveMicrophones().isEmpty());
		assertNull(r.getActiveRecordingConfiguration());
		r.release();
		assertNull(r.getPreferredDevice());
	}

	public void testRecordingObservers() throws Exception {
		AudioManager manager = new AudioManager();
		AudioManager.RecordingMonitor monitor = new AudioManager.RecordingMonitor();
		HandlerThread thread = new HandlerThread("recording");
		List<List<AudioRecordingConfiguration>> observed = new ArrayList<>();
		CountDownLatch delivered = new CountDownLatch(2);
		AudioManager.AudioRecordingCallback global = new AudioManager.AudioRecordingCallback() {
			@Override public void onRecordingConfigChanged(List<AudioRecordingConfiguration> configs) {
				observed.add(configs);
				delivered.countDown();
			}
		};
		List<AudioRecordingConfiguration> local = new ArrayList<>();
		AudioManager.AudioRecordingCallback own = new AudioManager.AudioRecordingCallback() {
			@Override public void onRecordingConfigChanged(List<AudioRecordingConfiguration> configs) {
				local.addAll(configs);
			}
		};
		List<Runnable> queue = new ArrayList<>();
		thread.start();
		try {
			manager.registerAudioRecordingCallback(global, new Handler(thread.getLooper()));
			monitor.register(queue::add, own);
			try { monitor.register(queue::add, own); fail(); } catch (IllegalArgumentException expected) {}
			AudioFormat format = new AudioFormat.Builder().setSampleRate(48000).build();
			monitor.started(24, MediaRecorder.AudioSource.MIC, format);
			monitor.started(24, MediaRecorder.AudioSource.MIC, format);
			assertSame(format, monitor.current().getClientFormat());
			assertEquals(24, monitor.current().getClientAudioSessionId());
			assertEquals(1, queue.size());
			monitor.unregister(own);
			queue.remove(0).run();
			assertTrue(local.isEmpty());
			monitor.stopped();
			assertTrue(delivered.await(3, TimeUnit.SECONDS));
			assertEquals(1, observed.get(0).size());
			assertTrue(observed.get(1).isEmpty());
			monitor.register(Runnable::run, own);
			monitor.started(25, MediaRecorder.AudioSource.MIC, format);
			assertSame(monitor.current(), local.get(0));
		} finally {
			manager.unregisterAudioRecordingCallback(global);
			monitor.release();
			thread.quit();
			thread.join(3000);
		}
		assertNull(monitor.current());
	}

	public void testAospConstants() {
		assertEquals(6, MediaRecorder.AudioEncoder.VORBIS);
		assertEquals(7, MediaRecorder.AudioEncoder.OPUS);
		assertEquals(2, MediaRecorder.OutputFormat.MPEG_4);
		assertEquals(11, MediaRecorder.OutputFormat.OGG);
	}
}
