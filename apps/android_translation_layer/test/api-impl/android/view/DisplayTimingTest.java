// SPDX-License-Identifier: GPL-3.0-only
package android.view;

import android.hardware.display.DisplayManager;
import android.os.Parcel;
import android.util.DisplayMetrics;
import java.util.ArrayList;
import junit.framework.TestCase;

public class DisplayTimingTest extends TestCase {
	private final Display display = new Display();
	private final DisplayManager manager = new DisplayManager();
	private final int originalRate = Math.round(display.getRefreshRate() * 1000);

	@Override
	protected void tearDown() {
		Display.setRefreshRate(originalRate);
	}

	public void testRateAndModeSnapshots() {
		Display.setRefreshRate(59940);
		Display.Mode mode = display.getMode();
		assertEquals(59.94f, display.getRefreshRate(), .0001f);
		assertEquals(mode.getRefreshRate(), display.getSupportedRefreshRates()[0], 0f);
		assertEquals(1_000_000_000_000L / 59940, display.getPresentationDeadlineNanos());
		assertEquals(mode, display.getSupportedModes()[0]);
		Display.setRefreshRate(120000);
		assertEquals(59.94f, mode.getVsyncRate(), .0001f);
		assertEquals(120f, display.getMode().getVsyncRate(), 0f);
		assertEquals(8_333_333L, Display.frameIntervalNanos());
		Display.setRefreshRate(0);
		assertEquals(60f, display.getRefreshRate(), 0f);
	}

	public void testDisplayLookupAndMetrics() {
		assertNull(manager.getDisplay(Display.INVALID_DISPLAY));
		assertNull(manager.getDisplay(7));
		assertEquals(Display.DEFAULT_DISPLAY, manager.getDisplay(0).getDisplayId());
		DisplayMetrics metrics = new DisplayMetrics();
		metrics.densityDpi = -1;
		metrics.noncompatWidthPixels = -1;
		display.getMetrics(metrics);
		assertEquals(DisplayMetrics.DENSITY_DEVICE, metrics.densityDpi);
		assertEquals(display.getWidth(), metrics.noncompatWidthPixels);
		assertEquals(display.getHeight(), metrics.heightPixels);
	}

	public void testModeParcelAndDefensiveCopies() {
		float[] rates = {120, 50};
		Display.Mode mode = new Display.Mode(3, 640, 480, 60, 120, rates, new int[]{3, 1});
		rates[1] = 30;
		mode.getSupportedHdrTypes()[0] = 8;
		assertEquals(50f, mode.getAlternativeRefreshRates()[0], 0f);
		assertEquals(1, mode.getSupportedHdrTypes()[0]);
		assertTrue(mode.matches(640, 480, 60));
		Parcel parcel = Parcel.obtain();
		try {
			mode.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			Display.Mode copy = Display.Mode.CREATOR.createFromParcel(parcel);
			assertEquals(mode, copy);
			assertEquals(mode.hashCode(), copy.hashCode());
			assertEquals(120f, copy.getVsyncRate(), 0f);
		} finally {
			parcel.recycle();
		}
	}

	public void testFilteredDisplayChanges() {
		ArrayList<Runnable> events = new ArrayList<>();
		ArrayList<Integer> ids = new ArrayList<>();
		DisplayManager.DisplayListener listener = new DisplayManager.DisplayListener() {
			public void onDisplayAdded(int id) { fail(); }
			public void onDisplayRemoved(int id) { fail(); }
			public void onDisplayChanged(int id) { ids.add(id); }
		};
		Display.setRefreshRate(60000);
		try {
			manager.registerDisplayListener(events::add, DisplayManager.EVENT_TYPE_DISPLAY_CHANGED, listener);
			Display.setRefreshRate(75000);
			assertTrue(events.isEmpty());
			manager.registerDisplayListener(events::add, DisplayManager.EVENT_TYPE_DISPLAY_REFRESH_RATE, listener);
			DisplayManager.notifyDisplayChanged(0);
			Display.setRefreshRate(90000);
			Display.setRefreshRate(90000);
			assertEquals(1, events.size());
			events.remove(0).run();
			assertEquals(Integer.valueOf(0), ids.get(0));
			Display.setRefreshRate(0);
			manager.unregisterDisplayListener(listener);
			events.remove(0).run();
			assertEquals(1, ids.size());
			try {
				manager.registerDisplayListener(events::add, 0, listener);
				fail("An empty filter must be rejected");
			} catch (IllegalArgumentException expected) {
			}
		} finally {
			manager.unregisterDisplayListener(listener);
		}
	}

	public void testModeReuseAndUnavailableHdr() {
		assertSame(display.getMode(), new Display().getMode());
		assertFalse(display.isHdr());
		assertNull(display.getHdrCapabilities());
		assertFalse(display.isHdrSdrRatioAvailable());
		assertEquals(1f, display.getHighestHdrSdrRatio(), 0f);
		assertNull(display.getPreferredWideGamutColorSpace());
		assertFalse(display.hasArrSupport());
		assertFalse(display.isMinimalPostProcessingSupported());
		int width = Display.window_width;
		try {
			Display.window_width = 0;
			assertFalse(display.isValid());
			assertEquals(Display.STATE_UNKNOWN, display.getState());
		} finally {
			Display.window_width = width;
		}
	}

	public void testOutputMetadataAndHdrListeners() {
		int[] types = {3, 2};
		Display.HdrCapabilities hdr = new Display.HdrCapabilities(types, 1000, 500, .5f);
		assertEquals(3, types[0]);
		types[0] = 0;
		Display.Output output = new Display.Output(2, null, null, hdr, null, 1234L, true, false);
		Display panel = new Display(output);
		assertEquals(2, panel.getDisplayId());
		assertEquals(1234L, panel.getAppVsyncOffsetNanos());
		assertTrue(panel.isHdr());
		assertEquals(3, panel.getMode().getSupportedHdrTypes()[1]);
		assertTrue(panel.hasArrSupport());
		output.updateHdrRatio(2f, 5f);
		ArrayList<Runnable> tasks = new ArrayList<>();
		ArrayList<Float> seen = new ArrayList<>();
		java.util.function.Consumer<Display> listener = d -> seen.add(d.getHdrSdrRatio());
		panel.registerHdrSdrRatioChangedListener(tasks::add, listener);
		panel.registerHdrSdrRatioChangedListener(tasks::add, listener);
		output.updateHdrRatio(2f, 5f);
		output.updateHdrRatio(3f, 5f);
		assertEquals(1, tasks.size());
		tasks.remove(0).run();
		assertEquals(3f, seen.get(0), 0f);
		assertEquals(5f, panel.getHighestHdrSdrRatio(), 0f);
		output.updateHdrRatio(4f, 5f);
		panel.unregisterHdrSdrRatioChangedListener(listener);
		tasks.remove(0).run();
		assertEquals(1, seen.size());
	}
}
