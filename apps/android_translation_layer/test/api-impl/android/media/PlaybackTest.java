// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.os.PersistableBundle;
import java.util.List;
import junit.framework.TestCase;
import static android.media.MediaPlayer.MetricsConstants.*;

public class PlaybackTest extends TestCase {
	public void testConcurrentMusicOutputs() {
		AudioManager manager = new AudioManager();
		AudioManager.PlaybackOutput one = new AudioManager.PlaybackOutput();
		AudioManager.PlaybackOutput two = new AudioManager.PlaybackOutput();
		AudioAttributes alarm = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build();
		AudioAttributes music = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).build();
		try {
			assertFalse(manager.isMusicActive());
			one.update(alarm, true);
			assertFalse(manager.isMusicActive());
			List<AudioPlaybackConfiguration> first = manager.getActivePlaybackConfigurations();
			assertEquals(1, first.size());
			one.update(music, true);
			one.update(music, true);
			assertEquals(alarm, first.get(0).getAudioAttributes());
			assertEquals(music, manager.getActivePlaybackConfigurations().get(0).getAudioAttributes());
			two.update(music, true);
			List<AudioPlaybackConfiguration> both = manager.getActivePlaybackConfigurations();
			assertEquals(2, both.size());
			assertFalse(both.get(0).equals(both.get(1)));
			both.clear();
			assertEquals(2, new AudioManager().getActivePlaybackConfigurations().size());
			one.update(music, false);
			assertTrue(manager.isMusicActive());
			two.update(alarm, true);
			assertFalse(manager.isMusicActive());
			assertEquals(1, manager.getActivePlaybackConfigurations().size());
		} finally {
			one.update(music, false);
			two.update(music, false);
		}
		assertTrue(manager.getActivePlaybackConfigurations().isEmpty());
	}

	public void testMetricsCountOnlyPlayingIntervals() {
		MediaPlayer.PlaybackMetrics metrics = new MediaPlayer.PlaybackMetrics();
		metrics.setPlaying(true, 0L);
		metrics.setPlaying(true, 1000000L);
		PersistableBundle first = metrics.snapshot(3000000L, -1, 0, 0);
		assertEquals(3L, first.getLong(PLAYING));
		assertFalse(first.containsKey(DURATION));
		assertFalse(first.containsKey(FRAMES));
		assertFalse(first.containsKey(ERROR_CODE));
		metrics.setPlaying(false, 4000000L);
		metrics.setPlaying(true, 9000000L);
		metrics.setPlaying(false, 11000000L);
		metrics.frames = 3;
		metrics.dropped = metrics.errors = 1;
		metrics.errorCode = MediaPlayer.MEDIA_ERROR_UNKNOWN;
		PersistableBundle last = metrics.snapshot(17000000L, 42000, 320, 240);
		assertEquals(6L, last.getLong(PLAYING));
		assertEquals(42000L, last.getLong(DURATION));
		assertEquals(320, last.getInt(WIDTH));
		assertEquals(240, last.getInt(HEIGHT));
		assertEquals(3, last.getInt(FRAMES));
		assertEquals(1, last.getInt(FRAMES_DROPPED));
		assertEquals(1, last.getInt(ERRORS));
		assertEquals(MediaPlayer.MEDIA_ERROR_UNKNOWN, last.getInt(ERROR_CODE));
		assertEquals(0, first.getInt(ERRORS));
	}
}
