package android.view.inputmethod;

import android.inputmethodservice.InputMethodService;
import android.os.IBinder;
import java.util.Collections;
import java.util.Objects;
import android.os.ResultReceiver;
import android.view.KeyEvent;
import android.view.View;
import java.util.ArrayList;
import java.util.List;

public class InputMethodManager {

	/* the GtkIMContext, made on first use: the class may be loaded on any thread (Chromium's thread pool did), GTK
	 * objects are made on the main thread, which the View-bound calls below run on (doc/threading.md) */
	private static long im_context;

	private static long imContext() {
		if (im_context == 0)
			im_context = nativeInit();
		return im_context;
	}

	/* the on-screen keyboard of the shell is shown (sm.puri.OSK0 of Phosh's keyboards, see nativeInit()) */
	private static boolean sOskVisible;

	@android.atl.annotation.Export
	static void oskVisibleChanged(boolean visible) {
		if (visible == sOskVisible)
			return;
		sOskVisible = visible;
		android.view.Window.imeVisibilityChanged();
	}

	/** @hide */
	public static boolean isOskVisible() {
		return sOskVisible;
	}
	private static View activeView = null;
	private static InputConnection activeConnection = null;

	// The normal desktop IME is a GtkIMContext. Only explicitly attached in-process
	// input methods have a token and a session to which Android callbacks can go.
	private static final class LocalMethod {
		final IBinder token;
		final InputMethodInfo info;
		final InputMethod method;
		final InputMethodService service;
		InputMethodSession session;
		int subtypeIndex;

		LocalMethod(IBinder token, InputMethodInfo info, InputMethod method, InputMethodService service) {
			this.token = token;
			this.info = info;
			this.method = method;
			this.service = service;
		}

		InputMethodSubtype subtype() {
			return info.getSubtypeCount() == 0 ? null : info.getSubtypeAt(subtypeIndex);
		}
	}

	// Bound on the view thread just like the GtkIMContext and served editor.
	private static final ArrayList<LocalMethod> methods = new ArrayList<>();
	private static LocalMethod current, previous;
	private static InputMethodSubtype previousSubtype;
	private static EditorInfo editor;
	private static int selectionStart, selectionEnd, composingStart, composingEnd;
	private static CursorAnchorInfo lastAnchor;

	/** @hide Local counterpart of attaching an IME to the window token from the framework. */
	public void attachLocalInputMethod(IBinder token, InputMethodInfo info, InputMethod method, InputMethodService service) {
		Objects.requireNonNull(token);
		Objects.requireNonNull(info);
		for (LocalMethod item : methods)
			if (item.token == token || item.info.equals(info)) return;
		LocalMethod item = new LocalMethod(token, info, method, service);
		method.createSession(session -> {
			item.session = session;
			methods.add(item);
			if (current == null && activeView == null) current = item;
			else method.setSessionEnabled(session, false);
		});
	}

	/** @hide */
	public void detachLocalInputMethod(IBinder token) {
		if (token == null) return;
		for (int i = 0; i < methods.size(); i++) {
			LocalMethod item = methods.get(i);
			if (item.token != token) continue;
			methods.remove(i);
			if (previous == item) {
				previous = null;
				previousSubtype = null;
			}
			if (current == item) {
				current = null;
				if (activeView != null) finishEditor();
				if (!methods.isEmpty()) {
					current = methods.get(0);
					current.method.setSessionEnabled(current.session, true);
				}
			}
			item.method.revokeSession(item.session);
			return;
		}
	}

	private static void finishEditor() {
		InputConnection connection = activeConnection;
		activeView = null;
		activeConnection = null;
		editor = null;
		lastAnchor = null;
		if (connection != null) connection.closeConnection();
	}

	private static InputMethodSession sessionFor(View view) {
		return current != null && view != null && activeView == view ? current.session : null;
	}

	/* AOSP InputMethodManager.RESULT_*: what the ResultReceiver of show/hide hears */
	public static final int RESULT_UNCHANGED_SHOWN = 0;
	public static final int RESULT_UNCHANGED_HIDDEN = 1;
	public static final int RESULT_SHOWN = 2;
	public static final int RESULT_HIDDEN = 3;

	public boolean hideSoftInputFromWindow(IBinder windowToken, int flags) {
		return hideSoftInputFromWindow(windowToken, flags, null);
	}

	public boolean hideSoftInputFromWindow(IBinder windowToken, int flags, ResultReceiver resultReceiver) {
		boolean wasShown = activeView != null;
		if (wasShown && windowToken != null && windowToken != activeView.getWindowToken()) return false;
		if (current != null) {
			if (wasShown) {
				current.service.requestHideSelf(flags);
				current.method.unbindInput();
			}
		} else if (wasShown || im_context != 0 || sOskVisible) {
			nativeHideSoftInput(imContext());
		}
		finishEditor();
		if (resultReceiver != null)
			resultReceiver.send(wasShown ? RESULT_HIDDEN : RESULT_UNCHANGED_HIDDEN, null);
		return wasShown;
	}

	public boolean showSoftInput(View view, int flags) {
		return showSoftInput(view, flags, null);
	}

	public boolean showSoftInput(View view, int flags, ResultReceiver resultReceiver) {
		Objects.requireNonNull(view);
		boolean alreadyShown = view == activeView;
		boolean shown;
		if (!alreadyShown) shown = startInput(view);
		else if (current != null) {
			current.service.showWindow(true);
			shown = current.session != null;
		} else shown = nativeShowSoftInput(imContext(), view.gtkWidget(), null, 0);
		if (resultReceiver != null)
			resultReceiver.send(shown ? (alreadyShown ? RESULT_UNCHANGED_SHOWN : RESULT_SHOWN) : RESULT_UNCHANGED_HIDDEN, null);
		return shown;
	}

	/* AOSP InputMethodManager.toggleSoftInput(): hides the keyboard if it is shown (with hideFlags); showing it needs
	 * a view that is served, which the call does not name - with none active nothing is shown */
	@Deprecated
	public void toggleSoftInput(int showFlags, int hideFlags) {
		if (activeView != null)
			hideSoftInputFromWindow(null, hideFlags);
	}

	/* AOSP InputMethodManager.toggleSoftInputFromWindow(): only for the window of the served view */
	@Deprecated
	public void toggleSoftInputFromWindow(IBinder windowToken, int showFlags, int hideFlags) {
		if (activeView == null || activeView.getWindowToken() != windowToken)
			return;
		toggleSoftInput(showFlags, hideFlags);
	}

	private static boolean ownsToken(IBinder token) {
		return current != null && current.token == token;
	}

	private static boolean select(LocalMethod next, int subtype) {
		if (current == next && current.subtypeIndex == subtype) return false;
		LocalMethod old = current;
		previous = old;
		previousSubtype = old == null ? null : old.subtype();
		if (old != null && old != next) {
			if (activeView != null) {
				old.service.hideWindow();
				old.method.unbindInput();
			}
			old.method.setSessionEnabled(old.session, false);
		}
		current = next;
		next.subtypeIndex = subtype;
		next.method.setSessionEnabled(next.session, true);
		next.method.changeInputMethodSubtype(next.subtype());
		if (activeView != null && old != next) bindEditor(false);
		return true;
	}

	public boolean switchToLastInputMethod(IBinder imeToken) {
		if (!ownsToken(imeToken) || previous == null) return false;
		return select(previous, indexOf(previous.info, previousSubtype));
	}

	public boolean switchToNextInputMethod(IBinder imeToken, boolean onlyCurrentIme) {
		if (!ownsToken(imeToken)) return false;
		if (current.subtypeIndex + 1 < current.info.getSubtypeCount())
			return select(current, current.subtypeIndex + 1);
		if (onlyCurrentIme || methods.size() == 1) return select(current, 0);
		return select(methods.get((methods.indexOf(current) + 1) % methods.size()), 0);
	}

	public boolean shouldOfferSwitchingToNextInputMethod(IBinder imeToken) {
		return ownsToken(imeToken) && (methods.size() > 1 || current.info.getSubtypeCount() > 1);
	}

	private static int indexOf(InputMethodInfo info, InputMethodSubtype subtype) {
		if (subtype == null) return 0;
		for (int i = 0; i < info.getSubtypeCount(); i++)
			if (subtype.equals(info.getSubtypeAt(i))) return i;
		return -1;
	}

	public void setInputMethodAndSubtype(IBinder token, String id, InputMethodSubtype subtype) {
		if (!ownsToken(token)) return;
		for (LocalMethod item : methods) {
			if (!item.info.getId().equals(id)) continue;
			int index = indexOf(item.info, subtype);
			if (index >= 0) select(item, index);
			return;
		}
	}

	public InputMethodSubtype getLastInputMethodSubtype() {
		return previousSubtype;
	}

	public java.util.Map<InputMethodInfo, List<InputMethodSubtype>> getShortcutInputMethodsAndSubtypes() {
		for (LocalMethod item : methods) {
			for (int i = 0; i < item.info.getSubtypeCount(); i++) {
				InputMethodSubtype subtype = item.info.getSubtypeAt(i);
				if ("voice".equals(subtype.getMode()))
					return Collections.singletonMap(item.info, Collections.singletonList(subtype));
			}
		}
		return Collections.emptyMap();
	}

	/* AOSP InputMethodManager.isActive(): some view has an input connection with the input method */
	public boolean isActive() {
		return activeView != null;
	}

	/* AOSP InputMethodManager.isAcceptingText(): the served view has a connection that takes text */
	public boolean isAcceptingText() {
		return activeView != null && activeConnection != null;
	}

	@Deprecated
	public void displayCompletions(View view, CompletionInfo[] completions) {
		InputMethodSession session = sessionFor(view);
		if (session != null) session.displayCompletions(completions);
	}

	public void showInputMethodPicker() {
		if (current == null || activeView == null || !shouldOfferSwitchingToNextInputMethod(current.token)) return;
		android.content.Context context = activeView.getContext();
		ArrayList<CharSequence> labels = new ArrayList<>();
		ArrayList<LocalMethod> items = new ArrayList<>();
		ArrayList<Integer> indices = new ArrayList<>();
		int checked = -1;
		for (LocalMethod item : methods) {
			InputMethodInfo info = item.info;
			for (int i = 0; i < Math.max(1, info.getSubtypeCount()); i++) {
				if (item == current && i == current.subtypeIndex) checked = items.size();
				CharSequence label = info.loadLabel(context.getPackageManager());
				if (info.getSubtypeCount() > 0)
					label = android.text.TextUtils.concat(label, "  ", info.getSubtypeAt(i).getDisplayName(
							context, info.getPackageName(), info.getServiceInfo().applicationInfo));
				labels.add(label);
				items.add(item);
				indices.add(i);
			}
		}
		new android.app.AlertDialog.Builder(context)
				.setSingleChoiceItems(labels.toArray(new CharSequence[0]), checked, (dialog, which) -> {
					if (methods.contains(items.get(which))) select(items.get(which), indices.get(which));
					dialog.dismiss();
				}).show();
	}

	public List<InputMethodSubtype> getEnabledInputMethodSubtypeList(InputMethodInfo imi, boolean allowsImplicitlySelectedSubtypes) {
		if (imi == null && current != null) imi = current.info;
		List<InputMethodSubtype> enabled = new ArrayList<>();
		for (LocalMethod item : methods) {
			if (!item.info.equals(imi)) continue;
			for (int i = 0; i < item.info.getSubtypeCount(); i++)
				enabled.add(item.info.getSubtypeAt(i));
			break;
		}
		return enabled;
	}

	/* AOSP stylus handwriting delegation: handwriting is not available here, no delegation can be accepted */
	public void prepareStylusHandwritingDelegation(View delegatorView) {
		if (delegatorView == null)
			throw new NullPointerException("delegatorView");
	}

	public void prepareStylusHandwritingDelegation(View delegatorView, String delegatePackageName) {
		if (delegatePackageName == null)
			throw new NullPointerException("delegatePackageName");
		prepareStylusHandwritingDelegation(delegatorView);
	}

	public boolean acceptStylusHandwritingDelegation(View delegateView, String delegatorPackageName) {
		if (delegatorPackageName == null)
			throw new NullPointerException("delegatorPackageName");
		return acceptStylusHandwritingDelegation(delegateView);
	}

	/* AOSP: the callback is called with false when no handwriting can be started */
	public void acceptStylusHandwritingDelegation(View delegateView, String delegatorPackageName, java.util.concurrent.Executor executor, java.util.function.Consumer<Boolean> callback) {
		acceptStylusHandwritingDelegation(delegateView, delegatorPackageName, 0, executor, callback);
	}

	public void acceptStylusHandwritingDelegation(View delegateView, String delegatorPackageName, int flags, java.util.concurrent.Executor executor, java.util.function.Consumer<Boolean> callback) {
		if (delegatorPackageName == null || delegateView == null || executor == null || callback == null)
			throw new NullPointerException();
		executor.execute(() -> callback.accept(false));
	}

	public boolean acceptStylusHandwritingDelegation(View delegatorView) {
		if (delegatorView == null)
			throw new NullPointerException("delegatorView");
		return false;
	}

	/* like AOSP's startInputInner(): the view fills a fresh EditorInfo and hands out a new connection, the old
	 * connection is closed */
	private boolean startInput(View view) {
		EditorInfo outAttrs = new EditorInfo();
		outAttrs.packageName = view.getContext().getPackageName();
		outAttrs.fieldId = view.getId();
		InputConnection ic = view.onCreateInputConnection(outAttrs);
		if (ic != null) {
			boolean restart = activeView == view;
			if (current != null && activeView != null && !restart) current.method.unbindInput();
			if (activeConnection != null && activeConnection != ic) activeConnection.closeConnection();
			activeView = view;
			activeConnection = ic;
			editor = outAttrs;
			selectionStart = editor.initialSelStart;
			selectionEnd = editor.initialSelEnd;
			composingStart = composingEnd = -1;
			lastAnchor = null;
			if (current != null) {
				bindEditor(restart);
				return true;
			}
			return nativeShowSoftInput(imContext(), view.gtkWidget(), ic, outAttrs.inputType);
		}
		return false;
	}

	private static void bindEditor(boolean restart) {
		if (restart) current.method.restartInput(activeConnection, editor);
		else {
			current.method.bindInput(new InputBinding(activeConnection, activeView.getWindowToken(),
					android.os.Process.myUid(), android.os.Process.myPid()));
			current.method.startInput(activeConnection, editor);
		}
		current.service.showWindow(true);
	}

	public boolean isFullscreenMode() {
		return current != null && current.service.isFullscreenMode();
	}

	public boolean isActive(View view) {
		return activeView == view;
	}

	/* AOSP InputMethodManager.hasActiveInputConnection(): the input method's connection is the view's own */
	public boolean hasActiveInputConnection(View view) {
		return view != null && activeView == view && activeConnection != null;
	}

	public List<InputMethodInfo> getEnabledInputMethodList() {
		ArrayList<InputMethodInfo> enabled = new ArrayList<>(methods.size());
		for (LocalMethod item : methods) enabled.add(item.info);
		return enabled;
	}

	public List<InputMethodInfo> getInputMethodList() {
		return getEnabledInputMethodList();
	}

	public void restartInput(View view) {
		if (view == activeView)
			startInput(view);
	}

	public void updateSelection(View view, int start, int end, int candidatesStart, int candidatesEnd) {
		InputMethodSession session = sessionFor(view);
		if (session == null || (start == selectionStart && end == selectionEnd
				&& candidatesStart == composingStart && candidatesEnd == composingEnd)) return;
		int oldStart = selectionStart, oldEnd = selectionEnd;
		selectionStart = start;
		selectionEnd = end;
		composingStart = candidatesStart;
		composingEnd = candidatesEnd;
		session.updateSelection(oldStart, oldEnd, start, end, candidatesStart, candidatesEnd);
	}

	@Deprecated
	public void viewClicked(View view) {
		InputMethodSession session = sessionFor(view);
		if (session != null) session.viewClicked(false);
	}

	public InputMethodSubtype getCurrentInputMethodSubtype() {
		return current == null ? new InputMethodSubtype() : current.subtype();
	}

	public void updateCursorAnchorInfo(View view, CursorAnchorInfo info) {
		InputMethodSession session = sessionFor(view);
		if (session == null || info == null || info.equals(lastAnchor)) return;
		lastAnchor = info;
		session.updateCursorAnchorInfo(info);
	}

	public void updateExtractedText(View view, int token, ExtractedText text) {
		InputMethodSession session = sessionFor(view);
		if (session != null) session.updateExtractedText(token, text);
	}

	public void startStylusHandwriting(View view) {
		if (sessionFor(view) != null && isStylusHandwritingAvailable()) current.service.onStartStylusHandwriting();
	}

	public boolean isStylusHandwritingAvailable() {
		return current != null && current.info.supportsStylusHandwriting();
	}

	public void sendAppPrivateCommand(View view, String action, android.os.Bundle data) {
		InputMethodSession session = sessionFor(view);
		if (session != null) session.appPrivateCommand(action, data);
	}

	public void dispatchKeyEventFromInputMethod(View targetView, KeyEvent event) {
		if (targetView != null)
			targetView.dispatchKeyEvent(event);
	}

	private static native long nativeInit();
	private native boolean nativeShowSoftInput(long im_context, long widget, InputConnection ic, int inputType);
	private native void nativeHideSoftInput(long im_context);
}
