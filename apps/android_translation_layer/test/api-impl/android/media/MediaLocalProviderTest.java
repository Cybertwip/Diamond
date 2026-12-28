// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.content.Intent;
import android.graphics.Bitmap;
import android.media.audiofx.Visualizer;
import android.media.projection.AppContentProjectionService;
import android.media.projection.AppContentProjectionSession;
import android.media.projection.AppContentRequest;
import android.media.projection.MediaProjectionAppContent;
import android.media.quality.MediaQualityManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import android.util.Size;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;
import junit.framework.TestCase;

public class MediaLocalProviderTest extends TestCase {
	@Override protected void setUp() {
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
	}

	private void pump(BooleanSupplier complete) throws Exception {
		Method next = MessageQueue.class.getDeclaredMethod("next");
		next.setAccessible(true);
		Handler handler = new Handler(Looper.myLooper());
		Runnable timeout = () -> fail("callback timeout");
		handler.postDelayed(timeout, 5000);
		try {
			while (!complete.getAsBoolean()) {
				Message msg = (Message) next.invoke(Looper.myQueue());
				msg.getTarget().dispatchMessage(msg);
			}
		} finally {
			handler.removeCallbacks(timeout);
		}
	}

	public void testPcmVisualizer() throws Exception {
		try { new Visualizer(0); fail(); } catch (UnsupportedOperationException expected) {}
		Visualizer effect = new Visualizer(62);
		try {
			assertEquals(20000, Visualizer.getMaxCaptureRate());
			assertEquals(Visualizer.SUCCESS, effect.setMeasurementMode(Visualizer.MEASUREMENT_MODE_PEAK_RMS));
			assertEquals(Visualizer.SUCCESS, effect.setScalingMode(Visualizer.SCALING_MODE_AS_PLAYED));
			try { effect.setCaptureSize(200); fail(); } catch (IllegalArgumentException expected) {}
			effect.setCaptureSize(128);
			effect.setEnabled(true);
			try { effect.setCaptureSize(256); fail(); } catch (IllegalStateException expected) {}
			short[] pcm = new short[256];
			Arrays.fill(pcm, (short)16384);
			byte[] waveform = new byte[128];
			Visualizer.onPcmWritten(63, pcm, 0, 128, 2, AudioFormat.ENCODING_PCM_16BIT, 48000, 1);
			effect.getWaveForm(waveform);
			assertEquals(128, waveform[0] & 255);
			Visualizer.onPcmWritten(62, pcm, 0, 128, 2, AudioFormat.ENCODING_PCM_16BIT, 48000, 1);
			assertEquals(48000000, effect.getSamplingRate());
			effect.getWaveForm(waveform);
			assertEquals(192, waveform[0] & 255);
			byte[] spectrum = new byte[128];
			effect.getFft(spectrum);
			assertEquals(64, spectrum[0]);
			for (int i = 1; i < spectrum.length; ++i)
				assertEquals(0, spectrum[i]);
			Visualizer.MeasurementPeakRms level = new Visualizer.MeasurementPeakRms();
			assertEquals(0, effect.getMeasurementPeakRms(level));
			assertEquals(-602, level.mPeak);
			assertEquals(-602, level.mRms);

			int[] mask = {0};
			Visualizer.OnDataCaptureListener listener = new Visualizer.OnDataCaptureListener() {
				public void onWaveFormDataCapture(Visualizer visualizer, byte[] samples, int rate) {
					assertEquals(48000000, rate);
					assertEquals(128, samples.length);
					mask[0] |= 1;
				}
				public void onFftDataCapture(Visualizer visualizer, byte[] samples, int rate) {
					assertEquals(48000000, rate);
					assertEquals(128, samples.length);
					mask[0] |= 2;
				}
			};
			assertEquals(Visualizer.ERROR_BAD_VALUE, effect.setDataCaptureListener(listener, 20001, true, true));
			assertEquals(Visualizer.SUCCESS, effect.setDataCaptureListener(listener, 20000, true, true));
			pump(() -> mask[0] == 3);
			assertEquals(Visualizer.SUCCESS, effect.setDataCaptureListener(null, 0, false, false));
		} finally {
			effect.release();
		}
		try { effect.getEnabled(); fail(); } catch (IllegalStateException expected) {}
	}

	public void testAppOwnedProjection() {
		Bitmap image = Bitmap.createBitmap(2, 2, Bitmap.Config.ARGB_8888);
		MediaProjectionAppContent item = new MediaProjectionAppContent(image, "tile", 8);
		image.recycle();
		AppContentProjectionSession[] active = new AppContentProjectionSession[1];
		ArrayList<AppContentRequest> requests = new ArrayList<>();
		ArrayList<String> log = new ArrayList<>();
		AppContentProjectionService service = new AppContentProjectionService() {
			@Override public void onContentRequest(AppContentRequest request) {
				requests.add(request);
			}
			@Override public void onContentRequestCanceled() { log.add("cancel"); }
			@Override public boolean onLoopbackProjectionStarted(AppContentProjectionSession session, int id) {
				active[0] = session;
				log.add("start" + id);
				return true;
			}
			@Override public void onSessionStopped(AppContentProjectionSession session) {
				assertSame(active[0], session);
				log.add("stop");
			}
		};
		Intent intent = new Intent(AppContentProjectionService.SERVICE_INTERFACE);
		assertNull(service.onBind(new Intent()));
		AppContentProjectionService.ContentBinder host = (AppContentProjectionService.ContentBinder) service.onBind(intent);
		assertFalse(host.startSession(8));
		Consumer<MediaProjectionAppContent[]> callback = items -> assertSame(item, items[0]);
		host.requestContent(new Size(2, 2), callback);
		host.requestContent(new Size(2, 2), callback);
		requests.get(0).provideContent(Collections.singletonList(item));
		assertFalse(host.startSession(8));
		requests.get(1).provideContent(Collections.singletonList(item));
		assertFalse(host.startSession(9));
		assertTrue(host.startSession(8));
		active[0].notifySessionStop();
		active[0].notifySessionStop();
		service.onUnbind(intent);
		assertFalse(host.startSession(8));
		assertEquals(Arrays.asList("cancel", "start8", "stop", "cancel"), log);
	}

	public void testNoAmbientBacklight() {
		MediaQualityManager quality = new MediaQualityManager();
		quality.registerAmbientBacklightCallback(Runnable::run, event -> fail());
		assertFalse(quality.isAmbientBacklightEnabled());
		quality.setAmbientBacklightEnabled(false);
		try { quality.setAmbientBacklightEnabled(true); fail(); } catch (UnsupportedOperationException expected) {}
		assertFalse(quality.isAmbientBacklightEnabled());
	}

	public void testLocalRouteProvider() throws Exception {
		ArrayList<String> log = new ArrayList<>();
		MediaRoute2ProviderService provider = new MediaRoute2ProviderService() {
			public void onSetRouteVolume(long request, String route, int volume) {
				assertEquals(5, volume);
				notifyRequestFailed(request, REASON_REJECTED);
				notifyRequestFailed(request, REASON_INVALID_COMMAND);
			}
			public void onCreateSession(long request, String caller, String route, Bundle args) {
				notifySessionCreated(request, new RoutingSessionInfo.Builder("session", caller).addSelectedRoute(route).build());
			}
			public void onReleaseSession(long request, String id) { notifySessionReleased(id); }
			public void onSetSessionVolume(long request, String id, int volume) { fail(); }
			public void onSelectRoute(long request, String id, String route) { fail(); }
			public void onDeselectRoute(long request, String id, String route) { fail(); }
			public void onTransferToRoute(long request, String id, String route) { fail(); }
		};
		Intent intent = new Intent(MediaRoute2ProviderService.SERVICE_INTERFACE);
		assertNull(provider.onBind(new Intent()));
		MediaRoute2ProviderService.ProviderBinder client = (MediaRoute2ProviderService.ProviderBinder) provider.onBind(intent);
		provider.notifyRoutes(Collections.singletonList(new MediaRoute2Info.Builder("output", "Output")
		    .addFeature(MediaRoute2Info.FEATURE_REMOTE_PLAYBACK).build()));
		MediaRoute2ProviderService.Callback callback = new MediaRoute2ProviderService.Callback() {
			public void onRoutesChanged(List<MediaRoute2Info> routes) { log.add(routes.get(0).getId()); }
			public void onSessionsUpdated(List<RoutingSessionInfo> sessions) { log.add("sessions" + sessions.size()); }
			public void onSessionCreated(long id, RoutingSessionInfo session) { log.add("created" + id); }
			public void onSessionReleased(RoutingSessionInfo session) { log.add("released"); }
			public void onRequestFailed(long id, int reason) { log.add("failed" + id + "-" + reason); }
		};
		client.setCallback(callback);
		client.setRouteVolume(2, "output", 1);
		client.setCallback(null);
		log.clear();
		client.setCallback(callback);
		client.requestCreateSession(1, "app", "unknown", null);
		client.requestCreateSession(2, "app", "output", null);
		pump(() -> log.size() == 3);
		assertNotNull(provider.getSessionInfo("session"));
		client.setRouteVolume(3, "output", 5);
		client.releaseSession(4, "session");
		pump(() -> log.size() == 5);
		assertEquals(Arrays.asList("output", "sessions0", "created2", "failed3-1", "released"), log);
		assertTrue(provider.getAllSessionInfo().isEmpty());
		provider.onUnbind(intent);
	}
}
