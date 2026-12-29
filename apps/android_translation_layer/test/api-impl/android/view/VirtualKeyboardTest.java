// SPDX-License-Identifier: GPL-3.0-only
package android.view;

import junit.framework.TestCase;

public class VirtualKeyboardTest extends TestCase {
	private KeyCharacterMap map;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		map = KeyCharacterMap.load(KeyCharacterMap.VIRTUAL_KEYBOARD);
	}

	public void testCharacterMap() {
		assertEquals(KeyCharacterMap.FULL, map.getKeyboardType());
		assertEquals('a', map.get(KeyEvent.KEYCODE_A, 0));
		assertEquals('A', map.get(KeyEvent.KEYCODE_A, KeyEvent.META_SHIFT_LEFT_ON));
		assertEquals('a', map.get(KeyEvent.KEYCODE_A, KeyEvent.META_CAPS_LOCK_ON | KeyEvent.META_SHIFT_ON));
		assertEquals(0, map.get(KeyEvent.KEYCODE_A, KeyEvent.META_CTRL_ON));
		assertEquals('3', map.getNumber(KeyEvent.KEYCODE_3));
		assertEquals('#', map.get(KeyEvent.KEYCODE_3, KeyEvent.META_SHIFT_ON));
		assertEquals('A', map.getDisplayLabel(KeyEvent.KEYCODE_A));
		assertEquals('a', map.getMatch(KeyEvent.KEYCODE_A, new char[] {'a', 'b'}, KeyEvent.META_SHIFT_ON));
		assertTrue(map.isPrintingKey(KeyEvent.KEYCODE_B));
		assertFalse(map.isPrintingKey(KeyEvent.KEYCODE_ENTER));
		int acute = map.get(KeyEvent.KEYCODE_E, KeyEvent.META_ALT_ON);
		assertTrue((acute & KeyCharacterMap.COMBINING_ACCENT) != 0);
		assertEquals('é', KeyCharacterMap.getDeadChar(acute & KeyCharacterMap.COMBINING_ACCENT_MASK, 'e'));
	}

	public void testLocationMappingRequiresKeyboard() {
		InputDevice seat = InputDevice.getAtlDevice(0);
		assertTrue(seat.isFullKeyboard());
		assertNull(seat.getBluetoothAddress());
		assertEquals(KeyEvent.KEYCODE_Q, seat.getKeyCodeForKeyLocation(KeyEvent.KEYCODE_Q));
		assertEquals(KeyEvent.KEYCODE_UNKNOWN, seat.getKeyCodeForKeyLocation(-1));
		assertEquals(KeyEvent.KEYCODE_UNKNOWN, seat.getKeyCodeForKeyLocation(KeyEvent.getMaxKeyCode() + 1));
		InputDevice mouse = new InputDevice.Builder().setSources(InputDevice.SOURCE_MOUSE).build();
		assertNull(mouse.getBluetoothAddress());
		assertEquals(KeyEvent.KEYCODE_UNKNOWN, mouse.getKeyCodeForKeyLocation(KeyEvent.KEYCODE_Q));
	}

	public void testSynthesizedInput() {
		KeyEvent[] keys = map.getEvents("aB!\n".toCharArray());
		StringBuilder typed = new StringBuilder();
		for (KeyEvent key : keys) {
			assertEquals(KeyCharacterMap.VIRTUAL_KEYBOARD, key.getDeviceId());
			if (key.getAction() == KeyEvent.ACTION_DOWN && key.getUnicodeChar() != 0)
				typed.append((char)key.getUnicodeChar());
		}
		assertEquals("aB!\n", typed.toString());
		assertEquals(KeyEvent.ACTION_UP, keys[keys.length - 1].getAction());
		assertNull(map.getEvents(new char[] {'\u0378'}));
		assertTrue(KeyCharacterMap.deviceHasKey(KeyEvent.KEYCODE_0));
		assertFalse(KeyCharacterMap.deviceHasKey(-1));
	}
}
