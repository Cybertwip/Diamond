// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import java.nio.ByteBuffer;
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

	public void testDefaultStream() {
		track = new AudioTrack.Builder().build();
		assertEquals(AudioTrack.STATE_INITIALIZED, track.getState());
		assertEquals(AudioTrack.PLAYSTATE_STOPPED, track.getPlayState());
		assertEquals(AudioFormat.ENCODING_PCM_16BIT, track.getAudioFormat());
		assertEquals(2, track.getChannelCount());
		assertEquals(AudioTrack.getNativeOutputSampleRate(AudioManager.STREAM_MUSIC), track.getSampleRate());
		assertTrue(track.getBufferCapacityInFrames() > 0);
		assertEquals(track.getBufferCapacityInFrames(), track.getStartThresholdInFrames());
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
