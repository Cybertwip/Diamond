// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.content.ContextWrapper;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.media.projection.MediaProjectionConfig;
import android.media.projection.MediaProjectionManager;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Parcel;
import java.lang.reflect.Field;
import junit.framework.TestCase;
import static android.media.projection.MediaProjectionConfig.*;

@SuppressWarnings("deprecation")
public class MediaCompatibilityTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
	}

	public void testPcmProfilesAndVolume() {
		AudioDeviceInfo speaker = new AudioDeviceInfo(1, AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, "default", true);
		AudioDeviceInfo mic = new AudioDeviceInfo(2, AudioDeviceInfo.TYPE_BUILTIN_MIC, "default", false);
		assertEquals(2, speaker.getChannelCounts().length);
		assertEquals(3, mic.getAudioProfiles().size());
		assertEquals(AudioFormat.CHANNEL_IN_STEREO, mic.getChannelMasks()[1]);
		assertEquals(AudioFormat.ENCODING_PCM_16BIT, speaker.getAudioProfiles().get(0).getFormat());
		int[] masks = speaker.getChannelMasks();
		masks[0] = -1;
		assertEquals(AudioFormat.CHANNEL_OUT_MONO, speaker.getChannelMasks()[0]);
		AudioManager manager = new AudioManager();
		assertEquals(Float.NEGATIVE_INFINITY, manager.getStreamVolumeDb(AudioManager.STREAM_MUSIC, 0, speaker.getType()), 0f);
		assertEquals(-6.0206f, manager.getStreamVolumeDb(AudioManager.STREAM_MUSIC, 50, speaker.getType()), 0.001f);
		assertEquals(0f, manager.getStreamVolumeDb(AudioManager.STREAM_MUSIC, 100, speaker.getType()), 0f);
		try { manager.getStreamVolumeDb(AudioManager.STREAM_MUSIC, 101, speaker.getType()); fail(); }
		catch (IllegalArgumentException expected) {}
		try { manager.getStreamVolumeDb(AudioManager.STREAM_MUSIC, 50, mic.getType()); fail(); }
		catch (IllegalArgumentException expected) {}
		try { manager.getSupportedDeviceTypes(AudioManager.GET_DEVICES_ALL); fail(); }
		catch (IllegalArgumentException expected) {}
		try { manager.getAudioHwSyncForSession(1); fail(); }
		catch (UnsupportedOperationException expected) {}
	}

	public void testScoSelectionAndVolumeGroups() {
		AudioDeviceInfo speaker = new AudioDeviceInfo(1, AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, "default", true);
		AudioDeviceInfo headset = new AudioDeviceInfo(2, AudioDeviceInfo.TYPE_BLUETOOTH_SCO, "bt", true);
		AudioManager manager = new AudioManager() {
			@Override public AudioDeviceInfo[] getDevices(int flags) { return new AudioDeviceInfo[] { speaker, headset }; }
			@Override public boolean isStreamMute(int stream) { return stream == AudioManager.STREAM_RING; }
		};
		java.util.List<AudioDeviceInfo> routes = new java.util.ArrayList<>();
		manager.addOnCommunicationDeviceChangedListener(Runnable::run, routes::add);
		manager.startBluetoothSco();
		manager.startBluetoothSco();
		assertTrue(manager.isBluetoothScoOn());
		manager.stopBluetoothSco();
		assertFalse(manager.isBluetoothScoOn());
		assertEquals(java.util.Arrays.asList(headset, speaker), routes);
		assertTrue(manager.getSupportedDeviceTypes(AudioManager.GET_DEVICES_OUTPUTS).contains(headset.getType()));
		AudioAttributes ring = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE).build();
		assertTrue(manager.isVolumeGroupMuted(manager.getVolumeGroupIdForAttributes(ring)));
		assertFalse(manager.isVolumeGroupMuted(manager.getVolumeGroupIdForAttributes(new AudioAttributes.Builder().build())));
	}

	public void testSpatializerListenersAndMixerValidation() {
		AudioManager manager = new AudioManager();
		Spatializer spatializer = manager.getSpatializer();
		assertSame(spatializer, manager.getSpatializer());
		Spatializer.OnHeadTrackerAvailableListener listener = (s, enabled) -> fail();
		spatializer.addOnHeadTrackerAvailableListener(Runnable::run, listener);
		try { spatializer.addOnHeadTrackerAvailableListener(Runnable::run, listener); fail(); }
		catch (IllegalArgumentException expected) {}
		spatializer.removeOnHeadTrackerAvailableListener(listener);
		try { spatializer.removeOnHeadTrackerAvailableListener(listener); fail(); }
		catch (IllegalArgumentException expected) {}
		AudioManager.OnPreferredMixerAttributesChangedListener mixer = (attrs, device, value) -> fail();
		manager.addOnPreferredMixerAttributesChangedListener(Runnable::run, mixer);
		try { manager.addOnPreferredMixerAttributesChangedListener(Runnable::run, mixer); fail(); }
		catch (IllegalArgumentException expected) {}
		manager.removeOnPreferredMixerAttributesChangedListener(mixer);
		try { manager.getSupportedMixerAttributes(null); fail(); }
		catch (NullPointerException expected) {}
		try { AudioManager.isOffloadedPlaybackSupported(null, new AudioAttributes.Builder().build()); fail(); }
		catch (NullPointerException expected) {}
	}

	public void testLegacyEditorCopiesAndClears() {
		RemoteControlClient client = new RemoteControlClient(null);
		RemoteControlClient.MetadataEditor editor = client.editMetadata(true);
		editor.putString(MediaMetadataRetriever.METADATA_KEY_TITLE, "Song")
		    .putLong(MediaMetadataRetriever.METADATA_KEY_DURATION, 4000)
		    .putObject(MediaMetadataRetriever.METADATA_KEY_YEAR, 2020L);
		editor.addEditableKey(MediaMetadataEditor.RATING_KEY_BY_USER);
		editor.apply();
		RemoteControlClient.MetadataEditor second = client.editMetadata(false);
		assertEquals("Song", second.getString(MediaMetadataRetriever.METADATA_KEY_TITLE, null));
		assertEquals(4000, second.getLong(MediaMetadataRetriever.METADATA_KEY_DURATION, 0));
		assertEquals(2020, second.getLong(MediaMetadataRetriever.METADATA_KEY_YEAR, 0));
		assertEquals(MediaMetadataEditor.RATING_KEY_BY_USER, second.getEditableKeys()[0]);
		second.removeEditableKeyBit(MediaMetadataEditor.RATING_KEY_BY_USER);
		assertNull(second.getEditableKeys());
		second.clear();
		assertNull(second.getString(MediaMetadataRetriever.METADATA_KEY_TITLE, null));
		assertEquals("Song", client.editMetadata(false).getString(MediaMetadataRetriever.METADATA_KEY_TITLE, null));
		try { second.putLong(MediaMetadataRetriever.METADATA_KEY_ARTIST, 123); fail(); }
		catch (IllegalArgumentException expected) {}
		try { second.clone(); fail(); } catch (CloneNotSupportedException expected) {}
		second.apply();
		assertNull(client.editMetadata(false).getString(MediaMetadataRetriever.METADATA_KEY_TITLE, null));
	}

	public void testLegacyPlaybackAndCommandsReachSession() throws Exception {
		MediaSession target = new MediaSession(new ContextWrapper(null), "test") {
			@Override protected void nativeSetCallback(MediaSession session) {}
			@Override protected void nativeSetState(int status, long actions, long position, long time,
			    float speed, String title, String artist, String album, long duration, String artUrl) {}
		};
		RemoteControlClient client = new RemoteControlClient(null);
		Field session = RemoteControlClient.class.getDeclaredField("session");
		session.setAccessible(true);
		session.set(client, target);
		assertSame(target, client.getMediaSession());
		int flags = RemoteControlClient.FLAG_KEY_MEDIA_PLAY | RemoteControlClient.FLAG_KEY_MEDIA_POSITION_UPDATE
		    | RemoteControlClient.FLAG_KEY_MEDIA_RATING;
		client.setPlaybackState(RemoteControlClient.PLAYSTATE_SKIPPING_FORWARDS, 420, 1.5f);
		client.setTransportControlFlags(flags);
		PlaybackState state = target.getController().getPlaybackState();
		assertEquals(PlaybackState.STATE_SKIPPING_TO_NEXT, state.getState());
		assertEquals(420, state.getPosition());
		assertEquals(1.5f, state.getPlaybackSpeed(), 0f);
		assertEquals(flags, RemoteControlClient.getRccControlFlagsFromActions(state.getActions()));
		client.editMetadata(true).putString(MediaMetadataRetriever.METADATA_KEY_ARTIST, "Test").apply();
		assertEquals("Test", target.getController().getMetadata().getString(MediaMetadata.METADATA_KEY_ARTIST));
		Field listener = RemoteControlClient.class.getDeclaredField("listener");
		listener.setAccessible(true);
		MediaSession.Callback callback = (MediaSession.Callback)listener.get(client);
		long[] seek = {0};
		Object[] rating = {null};
		client.setPlaybackPositionUpdateListener(value -> seek[0] = value);
		client.setMetadataUpdateListener((key, value) -> rating[0] = value);
		callback.onSeekTo(900);
		Rating heart = Rating.newHeartRating(true);
		callback.onSetRating(heart);
		assertEquals(900, seek[0]);
		assertSame(heart, rating[0]);
		client.setTransportControlFlags(0);
		callback.onSetRating(null);
		assertSame(heart, rating[0]);
		client.setPlaybackState(RemoteControlClient.PLAYSTATE_PAUSED);
		assertEquals(PlaybackState.PLAYBACK_POSITION_UNKNOWN, target.getController().getPlaybackState().getPosition());
		target.release();
	}

	public void testProjectionOptionsRoundTrip() {
		assertEquals(DEFAULT_PROJECTION_SOURCES, createConfigForUserChoice().getProjectionSources());
		assertEquals(PROJECTION_SOURCE_DISPLAY, createConfigForDefaultDisplay().getProjectionSources());
		Builder builder = new Builder().setSourceEnabled(PROJECTION_SOURCE_APP | PROJECTION_SOURCE_DISPLAY_REGION, true)
		    .setInitiallySelectedSource(PROJECTION_SOURCE_APP).setRequesterHint("share");
		MediaProjectionConfig config = builder.build();
		builder.setSourceEnabled(PROJECTION_SOURCE_APP, false);
		assertFalse(builder.build().isSourceEnabled(PROJECTION_SOURCE_APP));
		assertTrue(config.isSourceEnabled(PROJECTION_SOURCE_APP));
		assertEquals(PROJECTION_SOURCE_APP, config.getInitiallySelectedSource());
		assertEquals("share", config.getRequesterHint());
		Parcel parcel = Parcel.obtain();
		try {
			config.writeToParcel(parcel, 0);
			parcel.writeInt(123);
			parcel.setDataPosition(0);
			MediaProjectionConfig copy = CREATOR.createFromParcel(parcel);
			assertEquals(config, copy);
			assertEquals(config.hashCode(), copy.hashCode());
			assertEquals(123, parcel.readInt());
		} finally { parcel.recycle(); }
		Intent intent = new MediaProjectionManager().createScreenCaptureIntent(config);
		assertEquals(config, intent.getParcelableExtra(MediaProjectionManager.EXTRA_MEDIA_PROJECTION_CONFIG));
		try { builder.setInitiallySelectedSource(DEFAULT_PROJECTION_SOURCES); fail(); }
		catch (IllegalArgumentException expected) {}
		try { builder.setSourceEnabled(1, true); fail(); }
		catch (IllegalArgumentException expected) {}
	}

	public void testOwnContentRequiresDeclaredService() {
		ServiceInfo declaration = new ServiceInfo();
		ContextWrapper context = new ContextWrapper(null) {
			@Override public String getPackageName() { return "test.media"; }
			@Override public PackageManager getPackageManager() {
				return new PackageManager() {
					@Override public ResolveInfo resolveService(Intent intent, int flags) {
						ResolveInfo info = new ResolveInfo();
						info.serviceInfo = declaration;
						return info;
					}
				};
			}
		};
		Builder builder = new Builder();
		try { builder.setOwnAppContentProvided(context, true); fail(); }
		catch (IllegalArgumentException expected) {}
		declaration.exported = true;
		declaration.permission = "android.permission.MANAGE_MEDIA_PROJECTION";
		assertTrue(builder.setOwnAppContentProvided(context, true).build().isOwnAppContentProvided());
	}
}
