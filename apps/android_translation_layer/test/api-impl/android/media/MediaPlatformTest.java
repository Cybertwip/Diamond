// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.drm.DrmErrorEvent;
import android.drm.DrmInfo;
import android.drm.DrmInfoRequest;
import android.drm.DrmManagerClient;
import android.drm.DrmStore;
import android.media.midi.MidiDeviceService;
import android.media.midi.MidiReceiver;
import android.media.midi.MidiUmpDeviceService;
import android.media.projection.MediaProjectionManager;
import android.media.session.MediaController;
import android.media.session.MediaSession;
import android.os.Parcel;
import android.os.UserHandle;
import java.io.BufferedReader;
import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.io.StringReader;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.util.Collections;
import java.util.UUID;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

@SuppressWarnings("deprecation")
public class MediaPlatformTest extends TestCase {
	@Override protected void setUp() {
		String priority = System.getProperty("atl.test.process");
		if (priority != null) System.load(priority);
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	public void testSubRipBoundariesAndSeek() throws Exception {
		MediaPlayer.TextTrack track = new MediaPlayer.TextTrack();
		track.read(new BufferedReader(new StringReader(
		    "2\n00:00:05,000 --> 00:00:06,001\nsecond\n\n1\r\n00:00:01,005 --> 00:00:02,000\r\nfirst\r\nline two\r\n")));
		assertNull(track.at(1004));
		assertEquals("first\nline two", track.at(1005).getText());
		assertNull(track.at(2000));
		assertEquals("second", track.at(6000).getText());
		assertNull(track.at(6001));
		assertEquals("first\nline two", track.at(1250).getText());
		assertEquals("und", track.info.getLanguage());
		assertEquals(MediaPlayer.MEDIA_MIMETYPE_TEXT_SUBRIP, track.info.getFormat().getString(MediaFormat.KEY_MIME));
	}

	public void testVolumeCurvesAndSync() {
		VolumeShaper.Mixer mixer = new VolumeShaper.Mixer();
		VolumeShaper.Configuration ramp = new VolumeShaper.Configuration.Builder(VolumeShaper.Configuration.LINEAR_RAMP)
		    .setOptionFlags(0).build();
		VolumeShaper a = mixer.create(ramp);
		VolumeShaper b = mixer.create(ramp);
		VolumeShaper.Operation half = new VolumeShaper.Operation.Builder().setXOffset(.5f).build();
		a.apply(half);
		b.apply(half);
		assertEquals(.25f, mixer.gain(), .0001f);
		b.close();
		b.close();
		assertEquals(.5f, mixer.gain(), .0001f);
		a.replace(ramp, VolumeShaper.Operation.PLAY, true);
		assertEquals(.5f, a.getVolume(), .0001f);
		a.apply(VolumeShaper.Operation.REVERSE);
		mixer.release();
		try { a.getVolume(); fail(); } catch (IllegalStateException expected) {}
		SyncParams original = new SyncParams().allowDefaults().setFrameRate(24).setTolerance(.1f);
		SyncParams next = original.merged(new SyncParams().setSyncSource(SyncParams.SYNC_SOURCE_AUDIO));
		assertEquals(24f, next.getFrameRate(), 0f);
		assertEquals(.1f, next.getTolerance(), 0f);
		assertEquals(SyncParams.SYNC_SOURCE_AUDIO, next.getSyncSource());
		assertEquals(SyncParams.SYNC_SOURCE_DEFAULT, original.getSyncSource());
	}

	public void testSessionParcelsAndRoutes() {
		Context context = new ContextWrapper(null) {
			@Override public String getPackageName() { return "test.media.session"; }
			@Override public Context getApplicationContext() { return this; }
		};
		MediaSession session = new MediaSession(context, "player");
		MediaController.PlaybackInfo info = new MediaController.PlaybackInfo(2, 1, 15, 4, new AudioAttributes.Builder().build(), "volume");
		UserHandle user = android.os.Process.myUserHandle();
		RoutingSessionInfo route = new RoutingSessionInfo.Builder("id", context.getPackageName())
		    .addSelectedRoute("speaker").setTransferInitiator(user, context.getPackageName()).build();
		Parcel parcel = Parcel.obtain();
		try {
			session.getSessionToken().writeToParcel(parcel, 0);
			info.writeToParcel(parcel, 0);
			route.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			MediaSession.Token token = MediaSession.Token.CREATOR.createFromParcel(parcel);
			assertEquals(session.getSessionToken(), token);
			assertEquals("player", new MediaController(context, token).getTag());
			MediaController.PlaybackInfo restored = MediaController.PlaybackInfo.CREATOR.createFromParcel(parcel);
			assertEquals(4, restored.getCurrentVolume());
			assertEquals(15, restored.getMaxVolume());
			assertEquals("volume", restored.getVolumeControlId());
			assertEquals(info.getAudioAttributes().getUsage(), restored.getAudioAttributes().getUsage());
			RoutingSessionInfo copy = RoutingSessionInfo.CREATOR.createFromParcel(parcel);
			assertEquals(route, copy);
			assertEquals(user, copy.getTransferInitiatorUserHandle());
			assertEquals(context.getPackageName(), new RoutingSessionInfo.Builder(copy).build().getTransferInitiatorPackageName());
		} finally {
			parcel.recycle();
		}
		MediaRouter2 router = MediaRouter2.getInstance(context);
		assertFalse(router.showSystemOutputSwitcher());
		MediaRouter2.RoutingController controller = router.getSystemController();
		assertFalse(controller.wasTransferInitiatedBySelf());
		controller.release();
		assertFalse(controller.isReleased());
		try { router.setRouteVolume(controller.getSelectedRoutes().get(0), 1); fail(); }
		catch (UnsupportedOperationException expected) {}
		MediaRouter.RouteInfo local = new MediaRouter().getDefaultRoute();
		assertFalse(local.isConnecting());
		assertNull(local.getPresentationDisplay());
	}

	public void testUnsupportedSchemesAndCas() throws Exception {
		UUID scheme = new UUID(4, 5);
		assertFalse(MediaDrm.isCryptoSchemeSupported(scheme));
		assertFalse(MediaDrm.isCryptoSchemeSupported(scheme, "audio/mp4"));
		assertFalse(MediaDrm.isCryptoSchemeSupported(scheme, "video/mp4", MediaDrm.SECURITY_LEVEL_HW_SECURE_ALL));
		assertFalse(MediaCrypto.isCryptoSchemeSupported(scheme));
		try { MediaDrm.isCryptoSchemeSupported(null); fail(); } catch (NullPointerException expected) {}
		try { new MediaDrm(scheme); fail(); } catch (UnsupportedSchemeException expected) {}
		try { new MediaCrypto(scheme, new byte[1]); fail(); } catch (MediaCryptoException expected) {}
		assertNull(MediaCas.enumeratePlugins());
		assertFalse(MediaCas.isSystemIdSupported(1));
		try { new MediaCas(1); fail(); } catch (MediaCasException.UnsupportedCasException expected) {}
		try { new MediaDescrambler(1); fail(); } catch (MediaCasException.UnsupportedCasException expected) {}
		// A finalizer may receive an instance whose constructor threw before
		// acquiring a native resource. Exercise that state deterministically.
		Field field = sun.misc.Unsafe.class.getDeclaredField("theUnsafe");
		field.setAccessible(true);
		sun.misc.Unsafe allocator = (sun.misc.Unsafe)field.get(null);
		MediaCrypto crypto = (MediaCrypto)allocator.allocateInstance(MediaCrypto.class);
		MediaDescrambler descrambler = (MediaDescrambler)allocator.allocateInstance(MediaDescrambler.class);
		crypto.release();
		crypto.release();
		descrambler.close();
		descrambler.close();
		MediaExtractor.CasInfo metadata = new MediaExtractor.CasInfo(33, null, new byte[] {7});
		assertEquals(33, metadata.getSystemId());
		assertNull(metadata.getSession());
		assertEquals(7, metadata.getPrivateData()[0]);
		MediaExtractor extractor = new MediaExtractor();
		try { extractor.setMediaCas(null); fail(); } catch (NullPointerException expected) {}
		try { extractor.getCasInfo(0); fail(); } catch (IllegalArgumentException expected) {}
		extractor.release();
		try { extractor.setMediaCas(null); fail(); } catch (IllegalStateException expected) {}
		try { extractor.getCasInfo(0); fail(); } catch (IllegalStateException expected) {}
		MediaDrm.KeyRequest request = new MediaDrm.KeyRequest();
		assertEquals(MediaDrm.KeyRequest.REQUEST_TYPE_INITIAL, request.getRequestType());
		try { request.getData(); fail(); } catch (RuntimeException expected) {}
		try { new MediaDrm.ProvisionRequest().getDefaultUrl(); fail(); } catch (RuntimeException expected) {}
	}

	public void testLegacyDrmFailures() throws Exception {
		DrmManagerClient client = new DrmManagerClient(null);
		LinkedBlockingQueue<DrmErrorEvent> events = new LinkedBlockingQueue<>();
		try {
			client.setOnErrorListener((sender, event) -> events.add(event));
			assertEquals(0, client.getAvailableDrmEngines().length);
			assertFalse(client.canHandle("a.dcf", "video/mp4"));
			assertNull(client.getMetadata("a.dcf"));
			assertNull(client.getConstraints("a.dcf", DrmStore.Action.PLAY));
			assertEquals(DrmStore.RightsStatus.RIGHTS_INVALID, client.checkRightsStatus("a.dcf"));
			assertEquals(DrmStore.DrmObjectType.UNKNOWN, client.getDrmObjectType("a.dcf", null));
			assertEquals(-1, client.openConvertSession("video/mp4"));
			assertNull(client.convertData(-1, new byte[] {0}));
			assertNull(client.closeConvertSession(-1));
			assertEquals(DrmManagerClient.ERROR_NONE, client.processDrmInfo(
			    new DrmInfo(DrmInfoRequest.TYPE_REGISTRATION_INFO, new byte[] {1}, "video/mp4")));
			DrmErrorEvent first = events.poll(3, TimeUnit.SECONDS);
			assertNotNull(first);
			assertEquals(DrmErrorEvent.TYPE_PROCESS_DRM_INFO_FAILED, first.getType());
			assertTrue(first.getUniqueId() > 0);
			assertEquals(DrmManagerClient.ERROR_NONE, client.removeAllRights());
			DrmErrorEvent second = events.poll(3, TimeUnit.SECONDS);
			assertNotNull(second);
			assertEquals(first.getUniqueId(), second.getUniqueId());
			assertEquals(DrmErrorEvent.TYPE_REMOVE_ALL_RIGHTS_FAILED, second.getType());
		} finally {
			client.close();
		}
		client.release();
		assertEquals(DrmManagerClient.ERROR_UNKNOWN, client.removeAllRights());
		try { client.getAvailableDrmEngines(); fail(); } catch (IllegalStateException expected) {}
	}

	public void testAudioRecordDirectionWithoutCapture() throws Exception {
		// Exercise the public constructor without opening the host microphone.
		AudioRecord record;
		synchronized (PackageManager.class) {
			Field denied = PackageManager.class.getDeclaredField("deniedByUser");
			denied.setAccessible(true);
			Object saved = denied.get(null);
			try {
				denied.set(null, Collections.singleton("android.permission.RECORD_AUDIO"));
				AudioRecord defaults = new AudioRecord.Builder().build();
				try {
					assertEquals(AudioFormat.CHANNEL_IN_MONO, defaults.getChannelConfiguration());
					assertEquals(AudioFormat.ENCODING_PCM_16BIT, defaults.getAudioFormat());
					assertTrue(defaults.getBufferSizeInFrames() > 0);
					assertEquals(AudioRecord.ERROR_INVALID_OPERATION, defaults.read(new short[2], 0, 2));
				} finally {
					defaults.release();
				}
				record = new AudioRecord(MediaRecorder.AudioSource.MIC, 16000,
						AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, 2048);
			} finally {
				denied.set(null, saved);
			}
		}
		try {
			for (int direction : new int[]{MicrophoneDirection.MIC_DIRECTION_UNSPECIFIED,
					MicrophoneDirection.MIC_DIRECTION_TOWARDS_USER, MicrophoneDirection.MIC_DIRECTION_AWAY_FROM_USER,
					MicrophoneDirection.MIC_DIRECTION_EXTERNAL}) {
				assertFalse(record.setPreferredMicrophoneDirection(direction));
				assertEquals(AudioRecord.RECORDSTATE_STOPPED, record.getRecordingState());
				assertNull(record.getRoutedDevice());
			}
		} finally {
			record.release();
		}
	}

	public void testHeifSourceBorrowsStreamAndReportsUnknownSize() throws Exception {
		// Exercise the actual private MediaDataSource without needing a HEIF decoder.
		class BorrowedStream extends ByteArrayInputStream {
			boolean closed;
			BorrowedStream() { super(new byte[]{10, 20, 30, 40}); }
			@Override public void close() { closed = true; }
		}
		BorrowedStream bytes = new BorrowedStream();
		Class<?> ordered = Class.forName("android.media.ExifInterface$ByteOrderedDataInputStream");
		Constructor<?> stream = ordered.getDeclaredConstructor(InputStream.class);
		stream.setAccessible(true);
		Constructor<?> adapter = Class.forName("android.media.ExifInterface$1")
				.getDeclaredConstructor(ExifInterface.class, ordered);
		adapter.setAccessible(true);
		// The adapter uses only the captured stream, never the enclosing ExifInterface.
		MediaDataSource source = (MediaDataSource)adapter.newInstance(null, stream.newInstance(bytes));
		assertEquals(-1L, source.getSize());
		byte[] data = new byte[3];
		assertEquals(2, source.readAt(1, data, 1, 2));
		assertEquals(20, data[1]);
		assertEquals(30, data[2]);
		assertEquals(-1L, source.getSize());
		source.close();
		source.close();
		assertFalse(bytes.closed);
		assertEquals(40, bytes.read());
	}

	public void testAbsentServices() throws Exception {
		MediaRecorder recorder = new MediaRecorder();
		assertFalse(recorder.setPreferredMicrophoneDirection(MicrophoneDirection.MIC_DIRECTION_TOWARDS_USER));
		try { recorder.setNextOutputFile(new java.io.FileDescriptor()); fail(); }
		catch (IllegalStateException expected) {}
		recorder.release();
		java.lang.reflect.Constructor<android.media.midi.MidiManager> constructor =
		    android.media.midi.MidiManager.class.getDeclaredConstructor();
		constructor.setAccessible(true);
		android.media.midi.MidiManager midi = constructor.newInstance();
		assertEquals(0, midi.getDevices().length);
		assertTrue(midi.getDevicesForTransport(android.media.midi.MidiManager.TRANSPORT_MIDI_BYTE_STREAM).isEmpty());
		assertTrue(midi.getDevicesForTransport(android.media.midi.MidiManager.TRANSPORT_UNIVERSAL_MIDI_PACKETS).isEmpty());
		MidiDeviceService service = new MidiDeviceService() {
			@Override public MidiReceiver[] onGetInputPortReceivers() { return new MidiReceiver[0]; }
		};
		assertNull(service.getOutputPortReceivers());
		assertNull(service.onBind(new Intent(MidiDeviceService.SERVICE_INTERFACE)));
		MidiUmpDeviceService ump = new MidiUmpDeviceService() {
			@Override public java.util.List<MidiReceiver> onGetInputPortReceivers() { return java.util.Collections.emptyList(); }
		};
		assertNull(ump.onBind(new Intent(MidiUmpDeviceService.SERVICE_INTERFACE)));
		MediaProjectionManager projections = new MediaProjectionManager();
		assertNull(projections.getMediaProjection(android.app.Activity.RESULT_CANCELED, null));
		assertNull(projections.getMediaProjection(android.app.Activity.RESULT_OK, new Intent()));
	}

	public void testWaveSeekAndPartialReads() throws Exception {
		java.nio.ByteBuffer wave = java.nio.ByteBuffer.allocate(52).order(java.nio.ByteOrder.LITTLE_ENDIAN);
		wave.putInt(0x46464952).putInt(44).putInt(0x45564157).putInt(0x20746d66).putInt(16);
		wave.putShort((short)1).putShort((short)1).putInt(8000).putInt(16000).putShort((short)2).putShort((short)16);
		wave.putInt(0x61746164).putInt(8).putLong(0x0807060504030201L).rewind();
		MediaParser.SeekableInputReader input = new MediaParser.SeekableInputReader() {
			public long getPosition() { return wave.position(); }
			public long getLength() { return wave.limit(); }
			public void seekToPosition(long pos) { wave.position((int)pos); }
			public int read(byte[] data, int offset, int size) {
				int n = Math.min(wave.remaining(), Math.min(size, 3));
				wave.get(data, offset, n);
				return n == 0 ? -1 : n;
			}
		};
		MediaParser.SeekMap[] result = new MediaParser.SeekMap[1];
		java.io.ByteArrayOutputStream data = new java.io.ByteArrayOutputStream();
		MediaParser.OutputConsumer consumer = new MediaParser.OutputConsumer() {
			public void onTrackCountFound(int n) { assertEquals(1, n); }
			public void onTrackDataFound(int i, MediaParser.TrackData track) {
				assertEquals(8000, track.mediaFormat.getInteger(MediaFormat.KEY_SAMPLE_RATE));
			}
			public void onSeekMapFound(MediaParser.SeekMap map) { result[0] = map; }
			public void onSampleDataFound(int i, MediaParser.InputReader reader) throws java.io.IOException {
				byte[] chunk = new byte[3];
				data.write(chunk, 0, reader.read(chunk, 0, 3));
			}
			public void onSampleCompleted(int i, long time, int flags, int size, int offset, MediaCodec.CryptoInfo info) {
				assertEquals(250L, time);
				assertEquals(4, size);
			}
		};
		// Run this test with -DBuild.VERSION.SDK_INT=36 to exercise WAV parsing.
		// SDK_INT is final and shared with all tests in this process.
		if (android.os.Build.VERSION.SDK_INT < android.os.Build.VERSION_CODES.R) {
			try {
				MediaParser.create(consumer);
				fail();
			} catch (UnsupportedOperationException expected) {}
			return;
		}
		MediaParser parser = MediaParser.create(consumer);
		assertTrue(parser.advance(input));
		assertEquals(MediaParser.PARSER_NAME_WAV, parser.getParserName());
		assertEquals(500L, result[0].getDurationMicros());
		android.util.Pair<MediaParser.SeekPoint, MediaParser.SeekPoint> pair = result[0].getSeekPoints(251);
		assertEquals(48L, pair.first.position);
		assertEquals(375L, pair.second.timeMicros);
		parser.seek(pair.first);
		input.seekToPosition(pair.first.position);
		assertTrue(parser.advance(input));
		assertFalse(parser.advance(input));
		assertTrue(java.util.Arrays.equals(new byte[] {5, 6, 7, 8}, data.toByteArray()));
		parser.release();
	}
}
