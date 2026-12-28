// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.media.MediaRouter.*;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import junit.framework.TestCase;

public class AudioRoutesTest extends TestCase {
	private final AudioManager manager = new AudioManager() {
		int volume = 6;
		@Override public boolean isVolumeFixed() { return false; }
		@Override public int getStreamVolume(int stream) { return volume; }
		@Override public void setStreamVolume(int stream, int index, int flags) { volume = index; }
	};
	private final MediaRouter router = new MediaRouter(manager);

	public void testVolumeRangeAndLocalOutput() {
		RouteInfo device = router.getDefaultRoute();
		assertEquals(6, device.getVolume());
		device.requestUpdateVolume(-1);
		assertEquals(5, device.getVolume());
		device.requestSetVolume(1200);
		assertEquals(100, device.getVolume());
		device.requestSetVolume(-1);
		assertEquals(0, device.getVolume());
		try { manager.getStreamMinVolume(6); fail(); } catch (IllegalArgumentException expected) {}
		try { manager.getStreamMaxVolume(200); fail(); } catch (IllegalArgumentException expected) {}
		assertFalse(manager.registerRemoteController(null));
		manager.unregisterRemoteController(null);
	}

	public void testGroupLifecycleAndScaling() {
		List<String> events = new ArrayList<>();
		router.addCallback(0, new SimpleCallback() {
			@Override public void onRouteAdded(MediaRouter r, RouteInfo added) { events.add("add"); }
			@Override public void onRouteGrouped(MediaRouter r, RouteInfo member, RouteGroup group, int index) {
				events.add("join " + index);
			}
			@Override public void onRouteUngrouped(MediaRouter r, RouteInfo member, RouteGroup group) {
				events.add("leave");
			}
			@Override public void onRouteRemoved(MediaRouter r, RouteInfo removed) { events.add("remove"); }
		}, MediaRouter.CALLBACK_FLAG_UNFILTERED_EVENTS);
		RouteCategory category = router.createRouteCategory("outputs", true);
		UserRouteInfo a = router.createUserRoute(category), b = router.createUserRoute(category);
		VolumeCallback volumes = new VolumeCallback() {
			@Override public void onVolumeSetRequest(RouteInfo r, int value) { ((UserRouteInfo)r).setVolume(value); }
			@Override public void onVolumeUpdateRequest(RouteInfo r, int dir) { ((UserRouteInfo)r).setVolume(r.getVolume() + dir); }
		};
		a.setName("A");
		b.setName("B");
		for (UserRouteInfo route : Arrays.asList(a, b)) {
			route.setVolumeMax(route == a ? 20 : 10);
			route.setVolumeHandling(RouteInfo.PLAYBACK_VOLUME_VARIABLE);
			route.setVolume(5);
			route.setVolumeCallback(volumes);
		}
		router.addUserRoute(a);
		assertEquals(2, router.getRouteCount());
		RouteGroup group = a.getGroup();
		assertSame(group, router.getRouteAt(1));
		assertSame(group, group.getGroup());
		group.addRoute(b, 0);
		assertEquals("B, A", group.getName());
		assertEquals(20, group.getVolumeMax());
		assertEquals(5, group.getVolume());
		group.requestSetVolume(12);
		assertEquals(12, a.getVolume());
		assertEquals(6, b.getVolume());
		group.requestUpdateVolume(-1);
		assertEquals(11, group.getVolume());
		b.setName("C");
		assertEquals("C, A", group.getName());
		try { group.addRoute(a); fail(); } catch (IllegalStateException expected) {}
		UserRouteInfo other = router.createUserRoute(router.createRouteCategory("other", true));
		try { group.addRoute(other); fail(); } catch (IllegalArgumentException expected) {}
		router.selectRoute(MediaRouter.ROUTE_TYPE_USER, group);
		assertSame(group, router.getSelectedRoute(MediaRouter.ROUTE_TYPE_USER));
		group.removeRoute(0);
		assertNull(b.getGroup());
		assertEquals("A", group.getName());
		router.removeUserRoute(a);
		assertNull(a.getGroup());
		assertEquals(1, router.getRouteCount());
		assertEquals(1, router.getCategoryCount());
		assertSame(router.getDefaultRoute(), router.getSelectedRoute(0));
		assertEquals(Arrays.asList("add", "join 0", "join 0", "leave", "leave", "remove"), events);
	}

	public void testClearMixedRoutes() {
		RouteCategory category = router.createRouteCategory("speakers", true);
		UserRouteInfo one = router.createUserRoute(category);
		UserRouteInfo two = router.createUserRoute(category);
		router.addUserRoute(one);
		one.getGroup().addRoute(two);
		router.addUserRoute(router.createUserRoute(router.createRouteCategory("screens", false)));
		router.clearUserRoutes();
		assertNull(one.getGroup());
		assertNull(two.getGroup());
		assertEquals(1, router.getRouteCount());
		assertEquals(1, router.getCategoryCount());
	}

	public void testLatencyTracksActivePcmBuffers() {
		AudioManager.PlaybackOutput out = new AudioManager.PlaybackOutput();
		AudioAttributes attributes = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).build();
		out.configure(AudioManager.STREAM_MUSIC, 240, 48000);
		out.update(attributes, true);
		try {
			assertEquals(5, manager.getOutputLatency(AudioManager.STREAM_MUSIC));
			assertEquals(AudioManager.OUTPUT_LATENCY_MS, manager.getOutputLatency(AudioManager.STREAM_RING));
		} finally { out.update(attributes, false); }
		assertEquals(AudioManager.OUTPUT_LATENCY_MS, manager.getOutputLatency(AudioManager.STREAM_MUSIC));
	}

	public void testUiEffectsHaveFiniteDecayAndSeparateKeySamples() {
		manager.loadSoundEffects();
		try {
			short[] click = AudioManager.soundSample(AudioManager.FX_KEY_CLICK);
			short[] invalid = AudioManager.soundSample(AudioManager.FX_KEYPRESS_INVALID);
			assertFalse(Arrays.equals(click, invalid));
			int peak = 0;
			for (short sample : click)
				peak = Math.max(peak, Math.abs(sample));
			assertTrue(peak > 8000);
			assertTrue(Math.abs(click[click.length - 1]) < peak / 100);
			manager.playSoundEffect(-1, 1f);
			manager.playSoundEffect(AudioManager.FX_KEY_CLICK, 0f);
		} finally { manager.unloadSoundEffects(); }
	}

	public void testSurroundPreferencesRejectUnknownFormats() {
		assertFalse(manager.setEncodedSurroundMode(4));
		assertFalse(manager.setEncodedSurroundMode(AudioManager.ENCODED_SURROUND_OUTPUT_UNKNOWN));
		assertFalse(manager.setSurroundFormatEnabled(AudioFormat.ENCODING_PCM_16BIT, true));
		assertFalse(manager.isSurroundFormatEnabled(AudioFormat.ENCODING_PCM_16BIT));
		assertTrue(AudioManager.surroundFormats(null).isEmpty());
		assertEquals(Arrays.asList(AudioFormat.ENCODING_AC3, AudioFormat.ENCODING_DTS),
				new ArrayList<>(AudioManager.surroundFormats("5, 7,unexpected,2,5,-1")));
	}
}
