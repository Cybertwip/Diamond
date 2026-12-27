// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.os.PersistableBundle;
import junit.framework.TestCase;
import static android.media.MediaPlayer.MetricsConstants.*;

public class PlaybackTest extends TestCase {
	public void testConcurrentMusicOutputs() {
		AudioManager manager = new AudioManager();
		Object one = new Object(), two = new Object();
		try {
			assertFalse(manager.isMusicActive());
			AudioManager.updateMusicOutput(one, AudioManager.STREAM_ALARM, true);
			assertFalse(manager.isMusicActive());
			AudioManager.updateMusicOutput(one, AudioManager.STREAM_MUSIC, true);
			AudioManager.updateMusicOutput(one, AudioManager.STREAM_MUSIC, true);
			AudioManager.updateMusicOutput(two, AudioManager.STREAM_MUSIC, true);
			AudioManager.updateMusicOutput(one, AudioManager.STREAM_MUSIC, false);
			assertTrue(manager.isMusicActive());
			AudioManager.updateMusicOutput(two, AudioManager.STREAM_ALARM, true);
			assertFalse(manager.isMusicActive());
		} finally {
			AudioManager.updateMusicOutput(one, AudioManager.STREAM_MUSIC, false);
			AudioManager.updateMusicOutput(two, AudioManager.STREAM_MUSIC, false);
		}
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
