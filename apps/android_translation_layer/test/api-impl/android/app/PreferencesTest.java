// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.content.SharedPreferences;
import java.io.File;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import junit.framework.TestCase;

public class PreferencesTest extends TestCase {
	private File file;

	protected void setUp() throws Exception {
		file = File.createTempFile("testprefs", ".xml");
		assertTrue(file.delete());
	}

	protected void tearDown() {
		SharedPreferencesImpl.awaitPendingWrites();
		file.delete();
		new File(file.getPath() + ".bak").delete();
	}

	public void testCallbacksAndPersistence() {
		SharedPreferencesImpl prefs = new SharedPreferencesImpl(file, 0, 30);
		ArrayList<String> changes = new ArrayList<>();
		SharedPreferences.OnSharedPreferenceChangeListener listener = (sp, key) -> {
			assertSame(prefs, sp);
			changes.add(key);
		};
		prefs.registerOnSharedPreferenceChangeListener(listener);
		prefs.edit().putString("name", "first").apply();
		assertEquals("first", prefs.getString("name", null));
		prefs.edit().putString("name", "first").apply();
		assertEquals(Collections.singletonList("name"), changes);
		assertTrue(prefs.edit().putString("name", null).commit());
		assertFalse(prefs.contains("name"));
		prefs.edit().putInt("counter", 3).apply();
		prefs.edit().clear().putInt("count", 4).apply();
		assertEquals(Arrays.asList("name", "name", "counter", null, "count"), changes);
		prefs.unregisterOnSharedPreferenceChangeListener(listener);
		for (int i = 5; i < 11; i++) prefs.edit().putInt("count", i).apply();
		assertTrue(prefs.edit().putInt("count", 11).commit());
		assertEquals(5, changes.size());
		SharedPreferencesImpl fresh = new SharedPreferencesImpl(file, 0, 30);
		assertEquals(11, fresh.getInt("count", 0));
		assertFalse(fresh.contains("counter"));
	}

	public void testLegacyClearAndReentrantEdit() {
		SharedPreferencesImpl prefs = new SharedPreferencesImpl(file, 0, 29);
		ArrayList<String> changes = new ArrayList<>();
		SharedPreferences.OnSharedPreferenceChangeListener listener = (sp, key) -> {
			changes.add(key);
			if ("first".equals(key)) sp.edit().putBoolean("second", true).apply();
		};
		prefs.registerOnSharedPreferenceChangeListener(listener);
		prefs.edit().putInt("first", 1).apply();
		assertTrue(prefs.getBoolean("second", false));
		assertTrue(prefs.edit().clear().commit());
		assertTrue(prefs.getAll().isEmpty());
		assertEquals(Arrays.asList("first", "second"), changes);
		prefs.unregisterOnSharedPreferenceChangeListener(listener);
	}
}
