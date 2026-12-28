// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.os.Handler;
import android.os.HandlerThread;
import java.io.RandomAccessFile;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

/** Playback tests use a virtual ALSA default output with a controllable playback clock. */
public class AudioTrackTest extends TestCase {
	private AudioTrack track;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
	}

	@Override protected void tearDown() {
		if (track != null)
			track.release();
	}

	private static void expect(Class<? extends RuntimeException> type, Runnable action) {
		try {
			action.run();
			fail("Expected " + type.getSimpleName());
		} catch (RuntimeException e) {
			if (!type.isInstance(e))
				throw e;
		}
	}

	public void testPlayingRouteNotifications() throws Exception {
		track = new AudioTrack.Builder().build();
		assertNull(track.getRoutedDevice());
		assertTrue(track.getRoutedDevices().isEmpty());
		HandlerThread thread = new HandlerThread("audio-route");
		thread.start();
		try {
			Handler handler = new Handler(thread.getLooper());
			List<AudioRouting> targets = new ArrayList<>();
			AudioRouting.OnRoutingChangedListener listener = targets::add;
			track.addOnRoutingChangedListener(listener, handler);
			track.addOnRoutingChangedListener(listener, handler);
			track.play();
			track.play();
			assertEquals(AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, track.getRoutedDevice().getType());
			track.pause();
			assertNull(track.getRoutedDevice());
			CountDownLatch drained = new CountDownLatch(1);
			assertTrue(handler.post(drained::countDown));
			assertTrue(drained.await(5, TimeUnit.SECONDS));
			assertEquals(Arrays.asList(track, track), targets);
			track.removeOnRoutingChangedListener(listener);
			track.play();
			track.stop();
			CountDownLatch last = new CountDownLatch(1);
			assertTrue(handler.post(last::countDown));
			assertTrue(last.await(5, TimeUnit.SECONDS));
			assertEquals(2, targets.size());
		} finally {
			thread.quit();
			thread.join(5000);
		}
	}

	public void testDefaultStream() {
		track = new AudioTrack.Builder().build();
		assertEquals(AudioTrack.STATE_INITIALIZED, track.getState());
		assertEquals(AudioTrack.PLAYSTATE_STOPPED, track.getPlayState());
		assertFalse(track.isOffloadedPlayback());
		assertEquals(AudioTrack.PERFORMANCE_MODE_NONE, track.getPerformanceMode());
		assertEquals(AudioTrack.DUAL_MONO_MODE_OFF, track.getDualMonoMode());
		assertEquals(Float.NEGATIVE_INFINITY, track.getAudioDescriptionMixLeveldB(), 0f);
		assertEquals(AudioFormat.ENCODING_PCM_16BIT, track.getAudioFormat());
		assertEquals(2, track.getChannelCount());
		assertEquals(AudioTrack.getNativeOutputSampleRate(AudioManager.STREAM_MUSIC), track.getSampleRate());
		assertTrue(track.getBufferCapacityInFrames() > 0);
		assertEquals(track.getBufferCapacityInFrames(), track.getStartThresholdInFrames());
	}

	public void testPlaybackConfigurationCallbacks() throws Exception {
		AudioManager manager = new AudioManager();
		AudioAttributes game = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_GAME).build();
		track = new AudioTrack.Builder().setAudioAttributes(game).build();
		HandlerThread thread = new HandlerThread("playback-callback");
		List<List<AudioPlaybackConfiguration>> changes = new ArrayList<>();
		List<Thread> deliveries = new ArrayList<>();
		AudioManager.AudioPlaybackCallback callback = new AudioManager.AudioPlaybackCallback() {
			@Override public void onPlaybackConfigChanged(List<AudioPlaybackConfiguration> configs) {
				changes.add(configs);
				deliveries.add(Thread.currentThread());
			}
		};
		thread.start();
		try {
			Handler handler = new Handler(thread.getLooper());
			manager.registerAudioPlaybackCallback(callback, handler);
			manager.registerAudioPlaybackCallback(callback, handler);
			track.play();
			track.play();
			track.pause();
			track.play();
			track.stop();
			CountDownLatch drained = new CountDownLatch(1);
			assertTrue(handler.post(drained::countDown));
			assertTrue(drained.await(5, TimeUnit.SECONDS));
			assertEquals(4, changes.size());
			for (Thread delivery : deliveries)
				assertSame(thread, delivery);
			assertEquals(1, changes.get(0).size());
			assertEquals(game, changes.get(0).get(0).getAudioAttributes());
			assertTrue(changes.get(1).isEmpty());
			assertEquals(changes.get(0), changes.get(2));
			assertTrue(changes.get(3).isEmpty());

			manager.unregisterAudioPlaybackCallback(callback);
			track.play();
			assertTrue(manager.isMusicActive());
			track.release();
			assertTrue(manager.getActivePlaybackConfigurations().isEmpty());
			CountDownLatch finished = new CountDownLatch(1);
			assertTrue(handler.post(finished::countDown));
			assertTrue(finished.await(5, TimeUnit.SECONDS));
			assertEquals(4, changes.size());
		} finally {
			manager.unregisterAudioPlaybackCallback(callback);
			thread.quit();
			thread.join(5000);
		}
	}

	public void testBuilderFillsMissingFieldsWithoutMutatingFormat() {
		AudioFormat format = new AudioFormat.Builder().setSampleRate(48000).build();
		track = new AudioTrack.Builder().setAudioFormat(format).build();
		assertEquals(48000, track.getSampleRate());
		assertEquals(2, track.getChannelCount());
		assertEquals(AudioFormat.ENCODING_PCM_16BIT, track.getAudioFormat());
		assertEquals(0, format.getChannelMask());
		assertEquals(AudioFormat.ENCODING_INVALID, format.getEncoding());
	}

	public void testInvalidBuilderOptions() {
		AudioTrack.Builder builder = new AudioTrack.Builder();
		expect(IllegalArgumentException.class, () -> builder.setTransferMode(2));
		expect(IllegalArgumentException.class, () -> builder.setBufferSizeInBytes(0));
		expect(IllegalArgumentException.class, () -> builder.setPerformanceMode(-1));
		expect(UnsupportedOperationException.class, () -> builder.setTransferMode(AudioTrack.MODE_STATIC).build());
		expect(UnsupportedOperationException.class, () -> builder.setTransferMode(AudioTrack.MODE_STREAM)
		    .setBufferSizeInBytes(5).build());
	}

	public void testPerformanceHintDoesNotOverwriteCallerAttributes() {
		// DEEP_BUFFER is an internal flag. Public setFlags() filters it out.
		AudioAttributes original = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
		    .replaceFlags(AudioAttributes.FLAG_DEEP_BUFFER).build();
		track = new AudioTrack.Builder().setAudioAttributes(original)
		    .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY).build();
		int configured = track.getAudioAttributes().getAllFlags();
		assertTrue((configured & AudioAttributes.FLAG_LOW_LATENCY) != 0);
		assertEquals(0, configured & AudioAttributes.FLAG_DEEP_BUFFER);
		assertTrue((original.getAllFlags() & AudioAttributes.FLAG_DEEP_BUFFER) != 0);
		assertEquals(AudioTrack.PERFORMANCE_MODE_NONE, track.getPerformanceMode());
	}

	public void testStartThresholdBounds() {
		track = new AudioTrack.Builder().build();
		assertEquals(1, track.setStartThresholdInFrames(1));
		expect(IllegalArgumentException.class, () -> track.setStartThresholdInFrames(0));
		expect(IllegalArgumentException.class, () -> track.setStartThresholdInFrames(-1));
		assertEquals(1, track.getStartThresholdInFrames());
		assertEquals(track.getBufferCapacityInFrames(), track.setStartThresholdInFrames(Integer.MAX_VALUE));
		assertEquals(track.getBufferCapacityInFrames(), track.getStartThresholdInFrames());
	}

	public void testStaticTrackRejectsStartThreshold() {
		track = new AudioTrack.Builder().setTransferMode(AudioTrack.MODE_STATIC).setBufferSizeInBytes(4096).build();
		expect(IllegalStateException.class, () -> track.getStartThresholdInFrames());
		expect(IllegalStateException.class, () -> track.setStartThresholdInFrames(1));
	}

	private void staticTrack(int encoding, int frames) {
		AudioFormat format = new AudioFormat.Builder().setEncoding(encoding).setSampleRate(48000)
		    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build();
		track = new AudioTrack.Builder().setTransferMode(AudioTrack.MODE_STATIC).setAudioFormat(format)
		    .setBufferSizeInBytes(frames * format.getFrameSizeInBytes()).build();
		assertEquals(AudioTrack.STATE_NO_STATIC_DATA, track.getState());
		assertEquals(frames, track.getBufferSizeInFrames());
		assertEquals(frames, track.getBufferCapacityInFrames());
	}

	// The test PCM captures S16_LE samples after a four-byte playback clock.
	private static RandomAccessFile capture() throws Exception {
		String path = System.getenv("ATL_TEST_PCM");
		assertNotNull("Set ATL_TEST_PCM for the virtual output", path);
		return new RandomAccessFile(path, "rw");
	}

	private static void checkSamples(int offset, short... expected) throws Exception {
		try (RandomAccessFile pcm = capture()) {
			long end = 4L + 2L * (offset + expected.length);
			long deadline = System.nanoTime() + 5000000000L;
			while (pcm.length() < end && System.nanoTime() < deadline)
				Thread.sleep(5);
			assertEquals("Captured byte count", end, pcm.length());
			pcm.seek(4L + offset * 2L);
			byte[] data = new byte[2 * expected.length];
			pcm.readFully(data);
			ByteBuffer samples = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN);
			for (int i = 0; i < expected.length; i++)
				assertEquals("PCM sample " + (offset + i), expected[i], samples.getShort());
		}
	}

	private void advanceClock(int frames, int expectedHead) throws Exception {
		try (RandomAccessFile pcm = capture()) {
			pcm.writeInt(frames);
		}
		long deadline = System.nanoTime() + 5000000000L;
		while (track.getPlaybackHeadPosition() != expectedHead && System.nanoTime() < deadline)
			Thread.sleep(5);
		assertEquals(expectedHead, track.getPlaybackHeadPosition());
	}

	private static short[] indices(int count) {
		short[] data = new short[count];
		for (int i = 0; i < count; i++)
			data[i] = (short)(100 + i);
		return data;
	}

	public void testStaticStateAndBounds() throws Exception {
		staticTrack(AudioFormat.ENCODING_PCM_16BIT, 32);
		expect(IllegalStateException.class, () -> track.play());
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.reloadStaticData());
		assertEquals(AudioTrack.ERROR_BAD_VALUE, track.setPlaybackHeadPosition(-1));
		assertEquals(AudioTrack.ERROR_BAD_VALUE, track.setPlaybackHeadPosition(33));
		assertEquals(AudioTrack.SUCCESS, track.setPlaybackHeadPosition(32));
		assertEquals(AudioTrack.ERROR_BAD_VALUE, track.setLoopPoints(-1, 32, 1));
		assertEquals(AudioTrack.ERROR_BAD_VALUE, track.setLoopPoints(8, 23, 1));
		assertEquals(AudioTrack.ERROR_BAD_VALUE, track.setLoopPoints(8, 33, 1));
		assertEquals(AudioTrack.ERROR_BAD_VALUE, track.setLoopPoints(0, 32, -2));
		assertEquals(AudioTrack.SUCCESS, track.setLoopPoints(0, 32, 1));
		assertEquals(AudioTrack.SUCCESS, track.setLoopPoints(0, 0, 0));
		assertEquals(0, track.write(new byte[1], 0, 1));
		assertEquals(AudioTrack.STATE_NO_STATIC_DATA, track.getState());
		assertEquals(32, track.write(indices(32), 0, 32));
		assertEquals(AudioTrack.STATE_INITIALIZED, track.getState());
		checkSamples(0);
		track.play();
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.setLoopPoints(0, 32, -1));
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.setPlaybackHeadPosition(0));
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.reloadStaticData());
		checkSamples(0, indices(32));
		track.release();
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.setPlaybackHeadPosition(0));
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.setLoopPoints(0, 32, 1));
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.reloadStaticData());
	}

	public void testStreamRejectsStaticControls() {
		track = new AudioTrack.Builder().build();
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.setLoopPoints(0, 32, -1));
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.setPlaybackHeadPosition(0));
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.reloadStaticData());
	}

	public void testFiniteLoopCrossesOutputBlocksThenPlaysTail() throws Exception {
		staticTrack(AudioFormat.ENCODING_PCM_16BIT, 32);
		short[] source = indices(35);
		assertEquals(32, track.write(source, 1, 34, AudioTrack.WRITE_NON_BLOCKING));
		short[] expected = new short[32 + 15 * 16];
		System.arraycopy(source, 1, expected, 0, 20);
		for (int i = 0; i < 15; i++)
			System.arraycopy(source, 5, expected, 20 + 16 * i, 16);
		System.arraycopy(source, 21, expected, expected.length - 12, 12);
		Arrays.fill(source, (short)0);
		assertEquals(AudioTrack.SUCCESS, track.setLoopPoints(4, 20, 15));
		track.play();
		checkSamples(0, expected);
		advanceClock(expected.length, expected.length);
		track.stop();
		assertEquals(0, track.getPlaybackHeadPosition());
		track.play();
		checkSamples(expected.length, Arrays.copyOfRange(indices(33), 1, 33));
	}

	public void testPauseInsideLoopPreservesRemainingRepetitions() throws Exception {
		staticTrack(AudioFormat.ENCODING_PCM_16BIT, 32);
		short[] data = indices(32);
		track.write(data, 0, data.length);
		assertEquals(AudioTrack.SUCCESS, track.setLoopPoints(4, 20, 2));
		track.play();
		short[] expected = new short[64];
		System.arraycopy(data, 0, expected, 0, 20);
		System.arraycopy(data, 4, expected, 20, 16);
		System.arraycopy(data, 4, expected, 36, 28);
		checkSamples(0, expected);
		advanceClock(25, 25);
		track.pause();
		track.flush();
		assertEquals(25, track.getPlaybackHeadPosition());
		track.play();
		checkSamples(64, Arrays.copyOfRange(expected, 25, 64));
		advanceClock(39, 64);
		track.pause();
		assertEquals(AudioTrack.SUCCESS, track.setPlaybackHeadPosition(20));
		assertEquals(64, track.getPlaybackHeadPosition());
		track.play();
		checkSamples(103, Arrays.copyOfRange(data, 20, 32));
		track.pause();
		assertEquals(AudioTrack.SUCCESS, track.reloadStaticData());
		assertEquals(0, track.getPlaybackHeadPosition());
		track.play();
		checkSamples(115, data);
	}

	public void testInfiniteLoopSeekAndRelease() throws Exception {
		staticTrack(AudioFormat.ENCODING_PCM_16BIT, 32);
		short[] data = indices(32);
		track.write(data, 0, data.length);
		assertEquals(AudioTrack.SUCCESS, track.setPlaybackHeadPosition(31));
		assertEquals(AudioTrack.SUCCESS, track.setLoopPoints(3, 19, -1));
		track.play();
		short[] expected = new short[track.bufferSizeInFrames];
		for (int i = 0; i < expected.length; i++)
			expected[i] = data[3 + i % 16];
		checkSamples(0, expected);
		track.pause();
		assertEquals(AudioTrack.SUCCESS, track.setPlaybackHeadPosition(19));
		track.play();
		checkSamples(expected.length, Arrays.copyOfRange(data, 19, 32));
		track.pause();
		assertEquals(AudioTrack.SUCCESS, track.setLoopPoints(3, 19, -1));
		track.play();
		checkSamples(expected.length + 13, expected);
		track.release();
		assertEquals(AudioTrack.STATE_UNINITIALIZED, track.getState());
	}

	public void testStaticDirectBufferAndPrefixReplacement() throws Exception {
		staticTrack(AudioFormat.ENCODING_PCM_16BIT, 4);
		ByteBuffer input = ByteBuffer.allocateDirect(12).order(ByteOrder.LITTLE_ENDIAN);
		input.asShortBuffer().put(indices(6));
		input.position(2);
		ByteBuffer readOnly = input.asReadOnlyBuffer();
		assertEquals(8, track.write(readOnly, 10, AudioTrack.WRITE_BLOCKING));
		assertEquals(10, readOnly.position());
		assertEquals(2, track.write(new byte[] { 0, 42, 0 }, 1, 2));
		track.play();
		checkSamples(0, (short)42, (short)102, (short)103, (short)104);
	}

	public void testStaticFloatMix() throws Exception {
		staticTrack(AudioFormat.ENCODING_PCM_FLOAT, 4);
		assertEquals(4, track.write(new float[] { 0f, 1f, -1f, .25f, -.25f }, 1, 4, AudioTrack.WRITE_BLOCKING));
		track.setVolume(.5f);
		track.play();
		checkSamples(0, (short)16384, (short)-16384, (short)4096, (short)-4096);
	}

	public void testLongSampleSeeksBeyondHardwareQueue() throws Exception {
		staticTrack(AudioFormat.ENCODING_PCM_16BIT, 24000);
		assertTrue(track.getBufferCapacityInFrames() > track.bufferSizeInFrames);
		short[] data = indices(24000);
		assertEquals(data.length, track.write(data, 0, data.length));
		assertEquals(AudioTrack.SUCCESS, track.setPlaybackHeadPosition(23984));
		track.play();
		checkSamples(0, Arrays.copyOfRange(data, 23984, 24000));
	}

	public void testPrefillWaitsForPlayAndEnoughFrames() {
		track = new AudioTrack.Builder().setBufferSizeInBytes(4096).build();
		AudioTimestamp stamp = new AudioTimestamp();
		track.setStartThresholdInFrames(64);
		assertEquals(126, track.write(new short[126], 0, 126));
		assertFalse(track.getTimestamp(stamp));
		track.play();
		assertEquals(AudioTrack.PLAYSTATE_PLAYING, track.getPlayState());
		assertEquals(0, track.getPlaybackHeadPosition());
		assertFalse(track.getTimestamp(stamp));
		ByteBuffer lastFrame = ByteBuffer.allocateDirect(8);
		lastFrame.position(2);
		assertEquals(4, track.write(lastFrame, 5, AudioTrack.WRITE_NON_BLOCKING));
		assertEquals(6, lastFrame.position());
		assertTrue(track.getTimestamp(stamp));
		track.pause();
		assertFalse(track.getTimestamp(stamp));
		track.play();
		assertTrue(track.getTimestamp(stamp));
	}

	public void testPrefilledTrackStartsOnPlay() {
		track = new AudioTrack.Builder().build();
		track.setStartThresholdInFrames(32);
		assertEquals(128, track.write(new byte[128], 0, 128));
		assertEquals(0, track.getPlaybackHeadPosition());
		track.play();
		assertTrue(track.getTimestamp(new AudioTimestamp()));
	}

	public void testLowerThresholdWhileFillingAndFlush() {
		track = new AudioTrack.Builder().build();
		AudioTimestamp stamp = new AudioTimestamp();
		track.play();
		assertEquals(128, track.write(new byte[128], 0, 128));
		assertFalse(track.getTimestamp(stamp));
		assertEquals(32, track.setStartThresholdInFrames(32));
		assertTrue(track.getTimestamp(stamp));
		track.stop();
		track.flush();
		assertEquals(0, track.getPlaybackHeadPosition());
		assertEquals(32, track.getStartThresholdInFrames());
		track.play();
		assertFalse(track.getTimestamp(stamp));
	}

	public void testReleaseInvalidatesTrack() {
		track = new AudioTrack.Builder().build();
		track.play();
		track.release();
		track.release();
		assertEquals(AudioTrack.STATE_UNINITIALIZED, track.getState());
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.write(new byte[4], 0, 4));
		expect(IllegalStateException.class, () -> track.play());
		expect(IllegalStateException.class, () -> track.stop());
		expect(IllegalStateException.class, () -> track.pause());
		expect(IllegalStateException.class, () -> track.getStartThresholdInFrames());
		expect(IllegalStateException.class, () -> track.setStartThresholdInFrames(1));
	}

	public void testReleaseInterruptsBlockedWriter() throws Exception {
		track = new AudioTrack.Builder().setBufferSizeInBytes(4096).build();
		int capacityBytes = track.getBufferCapacityInFrames() * 4;
		byte[] data = new byte[capacityBytes * 2];
		int[] result = { -1 };
		track.play();
		Thread writer = new Thread(() -> result[0] = track.write(data, 0, data.length));
		writer.start();
		// The virtual PCM starts at capacity, then waits without consuming data.
		long deadline = System.nanoTime() + 5000000000L;
		AudioTimestamp stamp = new AudioTimestamp();
		while (System.nanoTime() < deadline && !track.getTimestamp(stamp))
			Thread.sleep(5);
		assertTrue(track.getTimestamp(stamp));
		assertTrue(writer.isAlive());
		track.release();
		writer.join(5000);
		assertFalse(writer.isAlive());
		assertEquals(capacityBytes, result[0]);
	}

	public void testPcmRejectsOffloadAndPresentationSelection() {
		track = new AudioTrack.Builder().build();
		AudioTrack.StreamEventCallback callback = new AudioTrack.StreamEventCallback() {};
		expect(IllegalArgumentException.class, () -> track.registerStreamEventCallback(Runnable::run, null));
		expect(IllegalArgumentException.class, () -> track.unregisterStreamEventCallback(null));
		expect(IllegalStateException.class, () -> track.registerStreamEventCallback(Runnable::run, callback));
		expect(IllegalStateException.class, () -> track.unregisterStreamEventCallback(callback));
		expect(IllegalArgumentException.class, () -> track.setPresentation(null));
		assertEquals(AudioTrack.ERROR_INVALID_OPERATION, track.setPresentation(new AudioPresentation.Builder(1).build()));
	}
}
