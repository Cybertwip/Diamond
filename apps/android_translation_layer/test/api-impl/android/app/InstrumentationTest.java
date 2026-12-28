// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.view.InputDevice;
import android.view.KeyEvent;
import junit.framework.TestCase;

public class InstrumentationTest extends TestCase {
	public void testDefaultTimeSourceAndFlags() {
		KeyEvent original = new KeyEvent(0, 0, KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_A,
				0, 0, 7, 5, 0, InputDevice.SOURCE_UNKNOWN);
		KeyEvent copy = Instrumentation.injectionEvent(original, 123);
		assertNotSame(original, copy);
		assertEquals(123L, copy.getDownTime());
		assertEquals(123L, copy.getEventTime());
		assertEquals(InputDevice.SOURCE_KEYBOARD, copy.getSource());
		assertEquals(KeyEvent.FLAG_FROM_SYSTEM, copy.getFlags());
		assertEquals(7, copy.getDeviceId());
		assertEquals(5, copy.getScanCode());
		assertEquals(InputDevice.SOURCE_UNKNOWN, original.getSource());
		assertEquals(0L, original.getEventTime());
		assertEquals(0, original.getFlags());
	}

	public void testPreserveControllerEvent() {
		KeyEvent original = new KeyEvent(10, 20, KeyEvent.ACTION_UP, KeyEvent.KEYCODE_BUTTON_A,
				3, KeyEvent.META_SHIFT_ON, 4, 8, KeyEvent.FLAG_CANCELED, InputDevice.SOURCE_GAMEPAD);
		KeyEvent copy = Instrumentation.injectionEvent(original, 90);
		assertEquals(10L, copy.getDownTime());
		assertEquals(20L, copy.getEventTime());
		assertEquals(InputDevice.SOURCE_GAMEPAD, copy.getSource());
		assertEquals(KeyEvent.FLAG_CANCELED | KeyEvent.FLAG_FROM_SYSTEM, copy.getFlags());
		assertEquals(3, copy.getRepeatCount());
		assertEquals(KeyEvent.ACTION_UP, copy.getAction());
		assertEquals(KeyEvent.KEYCODE_BUTTON_A, copy.getKeyCode());
		assertEquals(KeyEvent.META_SHIFT_ON, copy.getMetaState());
	}

	public void testPerformanceSnapshotsMergeWithTypedResults() {
		for (String key : new String[]{"atl.test.process", "atl.activity.native"}) {
			String library = System.getProperty(key);
			if (library != null) System.load(library);
		}
		Instrumentation test = new Instrumentation();
		assertFalse(test.isProfiling());
		test.startProfiling();
		test.stopProfiling();
		test.setAutomaticPerformanceSnapshots();
		test.startPerformanceSnapshot();
		android.os.Bundle input = new android.os.Bundle();
		input.putInt("value", 42);
		android.os.Bundle result = test.snapshotResults(input);
		assertEquals(42, result.getInt("value"));
		assertFalse(input.containsKey("execution_time"));
		assertTrue(result.containsKey("cpu_time"));
		assertTrue(result.containsKey("execution_time"));
		assertTrue(result.containsKey("pre_sent_transactions"));
		assertTrue(result.containsKey("sent_transactions"));
		assertTrue(result.getLong("java_size") > 0);
		assertTrue(result.containsKey("global_alloc_count"));
		assertEquals(result.getLong("java_size"), test.snapshotResults(null).getLong("java_size"));
	}
}
