// SPDX-License-Identifier: GPL-3.0-only
package android.view.inputmethod;

import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.Editable;
import android.text.Selection;
import java.lang.reflect.Modifier;
import junit.framework.TestCase;

public class InputConnectionContractTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testRequiredEditorMethods() throws Exception {
		Class<InputConnection> api = InputConnection.class;
		assertTrue(Modifier.isAbstract(api.getMethod("commitContent", InputContentInfo.class, int.class, Bundle.class).getModifiers()));
		assertTrue(Modifier.isAbstract(api.getMethod("deleteSurroundingTextInCodePoints", int.class, int.class).getModifiers()));
		assertTrue(Modifier.isAbstract(api.getMethod("getHandler").getModifiers()));
		assertTrue(Modifier.isAbstract(api.getMethod("requestCursorUpdates", int.class).getModifiers()));
	}

	public void testWrapperPreservesCodePointBoundaries() {
		BaseInputConnection editor = new BaseInputConnection(new InputMethodManager(), true);
		Editable content = editor.getEditable();
		content.append("a\ud83d\ude00x\ud83d\ude03z");
		Selection.setSelection(content, 3, 4);
		InputConnection wrapped = new InputConnectionWrapper(editor, false);
		assertTrue(wrapped.deleteSurroundingTextInCodePoints(1, 1));
		assertEquals("axz", content.toString());
		assertNull(wrapped.getHandler());
		assertFalse(wrapped.requestCursorUpdates(InputConnection.CURSOR_UPDATE_IMMEDIATE));
		assertFalse(wrapped.commitContent(null, 0, null));
	}

	public void testCustomEditorDispatch() {
		Handler handler = new Handler(Looper.getMainLooper());
		InputConnection editor = new BaseInputConnection(new InputMethodManager(), true) {
			@Override public Handler getHandler() { return handler; }
			@Override public boolean commitContent(InputContentInfo info, int flags, Bundle options) {
				return options != null && options.getBoolean("accepted");
			}
			@Override public boolean requestCursorUpdates(int mode) { return mode == CURSOR_UPDATE_MONITOR; }
		};
		InputConnection wrapped = new InputConnectionWrapper(editor, false);
		Bundle options = new Bundle();
		options.putBoolean("accepted", true);
		assertTrue(wrapped.commitContent(null, 0, options));
		assertSame(handler, wrapped.getHandler());
		assertTrue(wrapped.requestCursorUpdates(InputConnection.CURSOR_UPDATE_MONITOR));
	}
}
