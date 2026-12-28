// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.media.metrics.BundleSession;
import android.media.metrics.EditingEndedEvent;
import android.media.metrics.EditingSession;
import android.media.metrics.MediaMetricsManager;
import android.media.metrics.NetworkEvent;
import android.media.metrics.PlaybackErrorEvent;
import android.media.metrics.PlaybackMetrics;
import android.media.metrics.PlaybackSession;
import android.media.metrics.PlaybackStateEvent;
import android.media.metrics.TrackChangeEvent;
import android.os.PersistableBundle;
import junit.framework.TestCase;

public class MediaMetricsTest extends TestCase {
	private static final String PREFIX = "android.media.metrics.";

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
	}

	public void testReportSnapshotsAndSessionExpiry() {
		MediaMetricsManager manager = new MediaMetricsManager();
		MediaRecorder recorder = new MediaRecorder();
		PlaybackSession session = manager.createPlaybackSession();
		recorder.setLogSessionId(session.getSessionId());
		try (PlaybackSession second = manager.createPlaybackSession()) {
			session.reportNetworkEvent(new NetworkEvent.Builder().setNetworkType(NetworkEvent.NETWORK_TYPE_WIFI).build());
			session.reportPlaybackStateEvent(new PlaybackStateEvent.Builder().setState(PlaybackStateEvent.STATE_PLAYING).build());
			session.reportTrackChangeEvent(new TrackChangeEvent.Builder(TrackChangeEvent.TRACK_TYPE_AUDIO)
			    .setTrackState(TrackChangeEvent.TRACK_STATE_ON).build());
			session.reportPlaybackErrorEvent(new PlaybackErrorEvent.Builder().setException(new Exception("private"))
			    .setErrorCode(7).setSubErrorCode(12).build());
			session.reportPlaybackMetrics(new PlaybackMetrics.Builder().setVideoFramesPlayed(48)
			    .setNetworkBytesRead(4096).build());
			PersistableBundle metrics = recorder.getMetrics();
			assertEquals(48, metrics.getInt(PREFIX + "framesPlayed"));
			assertEquals(4096L, metrics.getLong(PREFIX + "networkBytes"));
			assertEquals(7, metrics.getInt(PREFIX + "errorCode"));
			assertEquals(12, metrics.getInt(PREFIX + "subErrorCode"));
			assertEquals(1, metrics.getInt(PREFIX + "playbackErrors"));
			assertEquals(NetworkEvent.NETWORK_TYPE_WIFI, metrics.getInt(PREFIX + "networkType"));
			assertEquals(TrackChangeEvent.TRACK_STATE_ON, metrics.getInt(PREFIX + "trackState"));
			assertEquals(PlaybackStateEvent.STATE_PLAYING, metrics.getInt(PREFIX + "playbackState"));
			metrics.clear();
			assertFalse(recorder.getMetrics().isEmpty());
			assertTrue(MediaMetricsManager.atlSnapshot(second.getSessionId().getStringId()).isEmpty());
			session.close();
			session.reportNetworkEvent(new NetworkEvent.Builder().build());
			assertTrue(recorder.getMetrics().isEmpty());
		} finally {
			session.close();
			recorder.release();
		}
	}

	public void testEditingAndBundleMetrics() {
		MediaMetricsManager manager = new MediaMetricsManager();
		try (EditingSession edit = manager.createEditingSession(); BundleSession bundle = manager.createBundleSession()) {
			edit.reportEditingEndedEvent(new EditingEndedEvent.Builder(EditingEndedEvent.FINAL_STATE_SUCCEEDED)
			    .setFinalProgressPercent(100f).build());
			PersistableBundle edited = MediaMetricsManager.atlSnapshot(edit.getSessionId().getStringId());
			assertEquals(100.0, edited.getDouble(PREFIX + "editingProgress"), 0.0);
			PersistableBundle report = new PersistableBundle();
			report.putString("url", "private");
			report.putInt(BundleSession.KEY_STATSD_ATOM, 322);
			bundle.reportBundleMetrics(report);
			PersistableBundle snapshot = MediaMetricsManager.atlSnapshot(bundle.getSessionId().getStringId());
			assertEquals(322, snapshot.getInt(PREFIX + "atom"));
			assertFalse(snapshot.containsKey("url"));
		}
	}
}
