// SPDX-License-Identifier: GPL-3.0-only
package android.view.inputmethod;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.inputmethodservice.InputMethodService;
import android.os.Binder;
import android.os.IBinder;
import android.os.Looper;
import android.view.View;
import junit.framework.TestCase;

public class InputSessionTest extends TestCase {
	private final InputMethodManager manager = new InputMethodManager();
	private final IBinder token = new Binder();
	private final IBinder other = new Binder();
	private Context context;

	private static final class Keyboard extends InputMethodService {
		int selections, commands, starts;
		int start, end;
		InputMethodSubtype selected;

		@Override public void onStartInput(EditorInfo info, boolean restarting) { starts++; }
		@Override public void onUpdateSelection(int oldStart, int oldEnd, int newStart, int newEnd, int a, int b) {
			selections++;
			start = oldStart;
			end = newEnd;
		}
		@Override public void onAppPrivateCommand(String action, android.os.Bundle data) {
			if ("test.insert".equals(action)) commands++;
		}
		@Override protected void onCurrentInputMethodSubtypeChanged(InputMethodSubtype subtype) {
			selected = subtype;
		}
	}

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		context = ATLLoadedApp.getPrimaryApplication().getApplication();
	}

	@Override protected void tearDown() {
		if (manager.isActive()) manager.hideSoftInputFromWindow(null, 0);
		manager.detachLocalInputMethod(token);
		manager.detachLocalInputMethod(other);
	}

	private Keyboard attach(IBinder id, String name, InputMethodSubtype... subtypes) {
		Keyboard keyboard = new Keyboard();
		IBinder binder = keyboard.onBind(null);
		InputMethod method = (InputMethod) binder.queryLocalInterface("com.android.internal.inputmethod.IInputMethod");
		InputMethodInfo info = new InputMethodInfo("test", name, name, null, subtypes, false);
		manager.attachLocalInputMethod(id, info, method, keyboard);
		return keyboard;
	}

	public void testSessionRevocationIsFinal() {
		Keyboard keyboard = new Keyboard();
		InputMethod method = keyboard.onCreateInputMethodInterface();
		InputMethodSession[] client = new InputMethodSession[1];
		method.createSession(session -> client[0] = session);
		InputMethodSession session = client[0];
		session.appPrivateCommand("test.insert", null);
		method.setSessionEnabled(session, false);
		session.appPrivateCommand("test.insert", null);
		method.setSessionEnabled(session, true);
		session.appPrivateCommand("test.insert", null);
		method.revokeSession(session);
		method.setSessionEnabled(session, true);
		session.appPrivateCommand("test.insert", null);
		assertEquals(2, keyboard.commands);
	}

	public void testTokenAndSubtypeSwitching() {
		InputMethodSubtype letters = new InputMethodSubtype.InputMethodSubtypeBuilder().setSubtypeMode("keyboard").build();
		InputMethodSubtype voice = new InputMethodSubtype.InputMethodSubtypeBuilder().setSubtypeMode("voice").build();
		Keyboard keyboard = attach(token, "Keyboard", letters, voice);
		attach(other, "Other");
		assertEquals(2, manager.getEnabledInputMethodList().size());
		assertEquals(1, manager.getShortcutInputMethodsAndSubtypes().size());
		assertTrue(manager.shouldOfferSwitchingToNextInputMethod(token));
		assertFalse(manager.switchToNextInputMethod(other, false));
		assertTrue(manager.switchToNextInputMethod(token, true));
		assertSame(voice, keyboard.selected);
		assertSame(letters, manager.getLastInputMethodSubtype());
		assertTrue(manager.switchToNextInputMethod(token, false));
		assertFalse(manager.switchToLastInputMethod(token));
		assertTrue(manager.switchToLastInputMethod(other));
		assertSame(voice, manager.getCurrentInputMethodSubtype());
	}

	public void testServedViewUpdatesAndRestart() {
		Keyboard keyboard = attach(token, "Keyboard");
		View field = new View(context) {
			@Override public InputConnection onCreateInputConnection(EditorInfo out) {
				out.initialSelStart = out.initialSelEnd = 3;
				return new BaseInputConnection(this, true);
			}
		};
		assertTrue(manager.showSoftInput(field, 0));
		assertNotNull(keyboard.getCurrentInputConnection());
		manager.sendAppPrivateCommand(field, "test.insert", null);
		manager.updateSelection(field, 5, 7, -1, -1);
		manager.updateSelection(field, 5, 7, -1, -1);
		manager.updateSelection(new View(context), 13, 19, -1, -1);
		assertEquals(1, keyboard.commands);
		assertEquals(1, keyboard.selections);
		assertEquals(3, keyboard.start);
		assertEquals(7, keyboard.end);
		manager.restartInput(field);
		assertEquals(2, keyboard.starts);
		assertTrue(manager.hideSoftInputFromWindow(null, 0));
		assertNull(keyboard.getCurrentInputConnection());
		assertFalse(manager.isActive());
	}
}
