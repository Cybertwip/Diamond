// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.media.MediaCodecInfo.AudioCapabilities;
import android.media.MediaCodecInfo.CodecCapabilities;
import android.media.MediaCodecInfo.VideoCapabilities;
import android.media.quality.MediaQualityManager;
import android.media.quality.SoundProfileHandle;
import android.os.Parcel;
import junit.framework.TestCase;

import static android.media.MediaCodecInfo.CodecProfileLevel.*;
import static android.media.MediaFormat.*;

@SuppressWarnings("deprecation")
public class MediaCapabilitiesTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	public void testAudioRateAndChannelLimits() {
		CodecCapabilities caps = CodecCapabilities.createFromProfileLevel(MIMETYPE_AUDIO_MPEG, 0, 0);
		assertNull(caps.getVideoCapabilities());
		AudioCapabilities mp3 = caps.getAudioCapabilities();
		assertEquals(1, mp3.getMinInputChannelCount());
		assertEquals(2, mp3.getMaxInputChannelCount());
		assertTrue(mp3.isSampleRateSupported(44100));
		assertFalse(mp3.isSampleRateSupported(44099));
		assertFalse(mp3.isSampleRateSupported(-1));
		assertEquals(9, mp3.getSupportedSampleRateRanges().length);
		mp3.getSupportedSampleRates()[0] = 0;
		assertEquals(8000, mp3.getSupportedSampleRates()[0]);
		MediaFormat input = createAudioFormat(MIMETYPE_AUDIO_MPEG, 48000, 2);
		assertTrue(caps.isFormatSupported(input));
		input.setInteger(KEY_CHANNEL_COUNT, 3);
		assertFalse(caps.isFormatSupported(input));
		input.setInteger(KEY_CHANNEL_COUNT, 1);
		input.setInteger(KEY_BIT_RATE, 320001);
		assertFalse(caps.isFormatSupported(input));
		AudioCapabilities opus = CodecCapabilities.createFromProfileLevel(MIMETYPE_AUDIO_OPUS, 0, 0).getAudioCapabilities();
		assertTrue(opus.isSampleRateSupported(48000));
		assertFalse(opus.isSampleRateSupported(44100));
		AudioCapabilities raw = CodecCapabilities.createFromProfileLevel(MIMETYPE_AUDIO_RAW, 0, 0).getAudioCapabilities();
		assertNull(raw.getSupportedSampleRates());
		assertTrue(raw.isSampleRateSupported(12345));
		assertFalse(raw.isSampleRateSupported(192001));
	}

	public void testVideoLevelBudgets() {
		CodecCapabilities caps = CodecCapabilities.createFromProfileLevel(MIMETYPE_VIDEO_AVC, AVCProfileHigh, AVCLevel31);
		assertNull(caps.getAudioCapabilities());
		assertEquals(32, caps.getMaxSupportedInstances());
		VideoCapabilities video = caps.getVideoCapabilities();
		assertTrue(video.areSizeAndRateSupported(1280, 720, 30));
		assertFalse(video.areSizeAndRateSupported(1280, 720, 31));
		assertFalse(video.isSizeSupported(1281, 720));
		assertEquals(1280, video.getSupportedWidthsFor(720).getUpper().intValue());
		assertEquals(17500000, video.getBitrateRange().getUpper().intValue());
		assertTrue(caps.isFormatSupported(createVideoFormat(MIMETYPE_VIDEO_AVC, 1280, 720)));
		assertFalse(caps.isFormatSupported(createVideoFormat(MIMETYPE_VIDEO_AVC, 1920, 1080)));
		assertNull(CodecCapabilities.createFromProfileLevel(MIMETYPE_VIDEO_AVC, AVCProfileExtended, AVCLevel31));
		assertNull(CodecCapabilities.createFromProfileLevel(MIMETYPE_VIDEO_HEVC, HEVCProfileMain, 3));
		assertNull(CodecCapabilities.createFromProfileLevel("video/unknown", 1, 1));
		assertTrue(CodecCapabilities.createFromProfileLevel(MIMETYPE_VIDEO_VP9, VP9Profile0, VP9Level51)
		    .getVideoCapabilities().isSizeSupported(3840, 2160));
		assertTrue(CodecCapabilities.createFromProfileLevel(MIMETYPE_VIDEO_AV1, AV1ProfileMain8, AV1Level4)
		    .getVideoCapabilities().isSizeSupported(1920, 1080));
		assertEquals(1, video.getWidthAlignment());
		assertEquals(1, video.getHeightAlignment());
		assertTrue(video.getSupportedPerformancePoints().isEmpty());
	}

	public void testCodecErrorActions() {
		MediaCodec.CodecException error = new MediaCodec.CodecException(-7, 1, "test");
		assertTrue(error.isTransient());
		assertFalse(error.isRecoverable());
		assertEquals("android.media.MediaCodec.error_neg_7", error.getDiagnosticInfo());
		error = new MediaCodec.CodecException(7, 2, "test");
		assertFalse(error.isTransient());
		assertTrue(error.isRecoverable());
	}

	public void testPortAndAudioPolicy() {
		AudioDeviceInfo speaker = new AudioDeviceInfo(1, AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, "default", true);
		assertEquals(0, speaker.getSampleRates().length);
		assertEquals(0, speaker.getChannelIndexMasks().length);
		assertEquals(0, speaker.getEncapsulationModes().length);
		assertEquals(0, speaker.getEncapsulationMetadataTypes().length);
		assertEquals(AudioFormat.CHANNEL_INVALID, speaker.getSpeakerLayoutChannelMask());
		assertFalse(AudioManager.isHapticPlaybackSupported());
		AudioManager am = new AudioManager();
		assertFalse(am.isCallScreeningModeSupported());
		am.setParameters("atl.test.parameter=1");
		assertEquals("", am.getParameters("atl.test.parameter"));
		try { am.getAudioHwSyncForSession(1); fail(); }
		catch (UnsupportedOperationException expected) {}
		Spatializer spatializer = am.getSpatializer();
		assertEquals(Spatializer.SPATIALIZER_IMMERSIVE_LEVEL_NONE, spatializer.getImmersiveAudioLevel());
		assertFalse(spatializer.isAvailable());
		assertFalse(spatializer.isEnabled());
		assertFalse(spatializer.isHeadTrackerAvailable());
		assertTrue(spatializer.getSpatializedChannelMasks().isEmpty());
		assertFalse(MediaActionSound.mustPlayShutterSound());
		Ringtone ringtone = new Ringtone(null, false);
		assertFalse(ringtone.setHapticGeneratorEnabled(true));
		assertFalse(ringtone.isHapticGeneratorEnabled());
	}

	public void testQualitySettingsAndHandle() {
		MediaQualityManager q = new MediaQualityManager();
		try {
			q.setAutoPictureQualityEnabled(true);
			q.setAutoSoundQualityEnabled(true);
			q.setSuperResolutionEnabled(true);
			MediaQualityManager copy = new MediaQualityManager();
			assertTrue(copy.isAutoPictureQualityEnabled());
			assertTrue(copy.isAutoSoundQualityEnabled());
			assertTrue(copy.isSuperResolutionEnabled());
			assertFalse(copy.isAmbientBacklightEnabled());
			try { q.setAmbientBacklightSettings(null); fail(); }
			catch (NullPointerException expected) {}
		} finally {
			q.setAutoPictureQualityEnabled(false);
			q.setAutoSoundQualityEnabled(false);
			q.setSuperResolutionEnabled(false);
		}
		Parcel parcel = Parcel.obtain();
		try {
			SoundProfileHandle handle = new SoundProfileHandle(99887766L);
			assertEquals(0, handle.describeContents());
			handle.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			assertEquals(handle.getId(), SoundProfileHandle.CREATOR.createFromParcel(parcel).getId());
		} finally {
			parcel.recycle();
		}
	}
}
