// SPDX-License-Identifier: GPL-3.0-only
package android.view;

import android.provider.Settings;
import android.provider.Settings.Secure;
import android.view.accessibility.AccessibilityManager;
import android.view.accessibility.CaptioningManager;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import junit.framework.TestCase;

public class UiPreferencesTest extends TestCase {
	private final HashMap<String, String> original = new HashMap<>();

	private void set(String key, String value) {
		String property = "atl.settings.secure." + key;
		if (!original.containsKey(property))
			original.put(property, System.getProperty(property));
		System.setProperty(property, value);
	}

	@Override protected void tearDown() {
		for (Map.Entry<String, String> entry : original.entrySet()) {
			if (entry.getValue() == null)
				System.clearProperty(entry.getKey());
			else
				System.setProperty(entry.getKey(), entry.getValue());
		}
	}

	public void testCaptionSettings() {
		set(Secure.ACCESSIBILITY_CAPTIONING_ENABLED, "1");
		set(Secure.ACCESSIBILITY_CAPTIONING_FONT_SCALE, "1.25");
		set(Secure.ACCESSIBILITY_CAPTIONING_LOCALE, "es_MX");
		set(Secure.ACCESSIBILITY_CAPTIONING_PRESET, "2");
		CaptioningManager manager = new CaptioningManager();
		assertTrue(manager.isEnabled());
		assertEquals(1.25f, manager.getFontScale(), 0f);
		assertEquals(new Locale("es", "MX"), manager.getLocale());
		assertSame(CaptioningManager.CaptionStyle.PRESETS[2], manager.getUserStyle());
		set(Secure.ACCESSIBILITY_CAPTIONING_PRESET, "-1");
		set(Secure.ACCESSIBILITY_CAPTIONING_FOREGROUND_COLOR, "-65536");
		assertEquals(0xffff0000, manager.getUserStyle().foregroundColor);
		set(Secure.ACCESSIBILITY_CAPTIONING_PRESET, "12345");
		assertSame(CaptioningManager.CaptionStyle.DEFAULT, manager.getUserStyle());
	}

	public void testRecommendedTimeoutAndInvalidSettings() throws Exception {
		set(Secure.ACCESSIBILITY_INTERACTIVE_UI_TIMEOUT_MS, "5000");
		set(Secure.ACCESSIBILITY_NON_INTERACTIVE_UI_TIMEOUT_MS, "3000");
		AccessibilityManager manager = new AccessibilityManager();
		assertEquals(5000, manager.getRecommendedTimeoutMillis(1000,
				AccessibilityManager.FLAG_CONTENT_CONTROLS | AccessibilityManager.FLAG_CONTENT_TEXT));
		assertEquals(3000, manager.getRecommendedTimeoutMillis(1000, AccessibilityManager.FLAG_CONTENT_ICONS));
		assertEquals(9000, manager.getRecommendedTimeoutMillis(9000, AccessibilityManager.FLAG_CONTENT_CONTROLS));
		assertEquals(1000, manager.getRecommendedTimeoutMillis(1000, 0));
		assertNull(Secure.getString(null, "does_not_exist"));
		set(Secure.ACCESSIBILITY_INTERACTIVE_UI_TIMEOUT_MS, "bad");
		assertEquals(1000, manager.getRecommendedTimeoutMillis(1000, AccessibilityManager.FLAG_CONTENT_CONTROLS));
		try {
			Secure.getInt(null, Secure.ACCESSIBILITY_INTERACTIVE_UI_TIMEOUT_MS);
			fail();
		} catch (Settings.SettingNotFoundException expected) {}
	}

	public void testGestureDefaultsAndTickFilter() {
		assertTrue(ViewConfiguration.getDoubleTapTimeout() > ViewConfiguration.getDoubleTapMinTime());
		assertTrue(ViewConfiguration.getScrollFriction() > 0);
		assertTrue(ViewConfiguration.getPressedStateDuration() < ViewConfiguration.getLongPressTimeout());
		assertEquals(ViewConfiguration.NO_HAPTIC_SCROLL_TICK_INTERVAL,
				new ViewConfiguration().getHapticScrollFeedbackTickInterval(0, MotionEvent.AXIS_SCROLL,
						InputDevice.SOURCE_TOUCHSCREEN));
	}
}
