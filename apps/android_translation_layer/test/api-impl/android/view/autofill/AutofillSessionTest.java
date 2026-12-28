// SPDX-License-Identifier: GPL-3.0-only
package android.view.autofill;

import android.atl.ATLLoadedApp;
import android.content.ComponentName;
import android.graphics.Rect;
import android.os.Looper;
import android.view.View;
import junit.framework.TestCase;

public class AutofillSessionTest extends TestCase {
	private static final class Client implements AutofillManager.AutofillClient {
		ComponentName component = new ComponentName("test", "host");
		StringBuilder calls = new StringBuilder();
		int next;
		public ComponentName getAutofillServiceComponentName() { return component; }
		public AutofillId autofillClientGetNextAutofillId() { return new AutofillId(++next); }
		public boolean request(AutofillId id, Rect bounds, boolean manual) {
			calls.append(manual ? "M" : "A");
			if (bounds != null) bounds.setEmpty();
			return true;
		}
		public void update(AutofillId id, AutofillValue value) { calls.append("U"); }
		public void visibilityChanged(AutofillId id, boolean visible) { calls.append(visible ? "V" : "I"); }
		public void hide(AutofillId id) { calls.append("H"); }
		public void finish(boolean save) { calls.append(save ? "S" : "C"); }
		public void disableAutofillServices() { component = null; }
	}

	public void testNoService() {
		AutofillManager manager = new AutofillManager();
		assertFalse(manager.isAutofillSupported());
		assertFalse(manager.isEnabled());
		assertNull(manager.getNextAutofillId());
		assertNull(manager.getAutofillServiceComponentName());
		manager.commit();
		manager.cancel();
	}

	public void testSessionCallbacksAndVirtualVisibility() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		View view = new View(ATLLoadedApp.getPrimaryApplication().getApplication());
		Client client = new Client();
		AutofillManager manager = new AutofillManager(client);
		assertTrue(manager.isEnabled());
		assertFalse(manager.getNextAutofillId().equals(manager.getNextAutofillId()));
		StringBuilder events = new StringBuilder();
		AutofillManager.AutofillCallback callback = new AutofillManager.AutofillCallback() {
			@Override public void onAutofillEvent(View v, int event) { events.append(event); }
			@Override public void onAutofillEvent(View v, int virtualId, int event) {
				assertEquals(42, virtualId);
				events.append(event);
			}
		};
		manager.registerCallback(callback);
		manager.notifyViewEntered(view);
		manager.notifyViewEntered(view);
		manager.notifyValueChanged(view);
		Rect bounds = new Rect(1, 1, 20, 25);
		manager.requestAutofill(view, 42, bounds);
		assertFalse(bounds.isEmpty());
		manager.notifyValueChanged(view, 42, AutofillValue.forText("value"));
		manager.notifyViewVisibilityChanged(view, 42, false);
		manager.commit();
		manager.commit();
		assertEquals("AUHMUHIS", client.calls.toString());
		assertEquals("1212", events.toString());
		manager.unregisterCallback(callback);
		manager.requestAutofill(view);
		manager.disableAutofillServices();
		assertFalse(manager.isEnabled());
		assertEquals("AUHMUHISMHC", client.calls.toString());
		assertEquals("1212", events.toString());
	}
}
