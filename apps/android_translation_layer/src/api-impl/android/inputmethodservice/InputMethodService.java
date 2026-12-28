package android.inputmethodservice;

import android.app.Dialog;
import android.atl.ATLKeyboardDialog;
import android.content.ComponentName;
import android.content.Intent;
import android.content.res.Configuration;
import android.content.res.Resources;
import android.graphics.Region;
import android.os.IBinder;
import android.view.KeyEvent;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup.LayoutParams;
import android.view.ViewTreeObserver;
import android.view.Window;
import android.view.inputmethod.BaseInputConnection;
import android.view.inputmethod.CompletionInfo;
import android.view.inputmethod.CorrectionInfo;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputBinding;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputMethodInfo;
import android.view.inputmethod.InputMethodManager;
import android.view.inputmethod.InputMethodSubtype;
import android.view.inputmethod.ExtractedText;
import android.widget.EditText;
import android.widget.LinearLayout;

public class InputMethodService extends AbstractInputMethodService {
	private LinearLayout kb_box;
	private View kb_view;
	private View candidates_view;
	private Dialog kb_dialog;

	class ATLInputConnection extends BaseInputConnection {
		protected long nativePtr;

		private native long nativeInit();
		private native boolean nativeSetCompositingText(long ptr, String text, int newCursorPosition);
		private native boolean nativeSetCompositingRegion(long ptr, int start, int end);
		private native boolean nativeFinishComposingText(long ptr);
		private native boolean nativeCommitText(long ptr, String text, int newCursorPosition);
		private native boolean nativeDeleteSurroundingText(long ptr, int beforeLength, int afterLength);
		private native boolean nativeSetSelection(long ptr, int start, int end);
		private native boolean nativeSendKeyEvent(long ptr, long time, long key, long state);

		ATLInputConnection() {
			super(mManager, false);
			nativePtr = nativeInit();
		}

		@Override
		public boolean setComposingText(CharSequence text, int newCursorPosition) {
			return nativeSetCompositingText(nativePtr, text.toString(), newCursorPosition);
		}

		@Override
		public boolean setComposingRegion(int start, int end) {
			return nativeSetCompositingRegion(nativePtr, start, end);
		}

		@Override
		public boolean finishComposingText() {
			return nativeFinishComposingText(nativePtr);
		}

		@Override
		public boolean commitText(CharSequence text, int newCursorPosition) {
			return nativeCommitText(nativePtr, text.toString(), newCursorPosition);
		}

		@Override
		public boolean deleteSurroundingText(int beforeLength, int afterLength) {
			return nativeDeleteSurroundingText(nativePtr, beforeLength, afterLength);
		}

		@Override
		public boolean setSelection(int start, int end) {
			return nativeSetSelection(nativePtr, start, end);
		}

		@Override
		public boolean sendKeyEvent(KeyEvent event) {
			return nativeSendKeyEvent(nativePtr, event.getEventTime(), event.getKeyCode(), event.getAction());
		}

		/* these functions are noop on AOSP by default, so we just add a print for debugging purposes and still return false */
		@Override
		public boolean commitCompletion(CompletionInfo completionInfo) {
			System.out.println("softkeyboard preview: commitCompletion(\"" + completionInfo + "\")");
			return false;
		}

		@Override
		public boolean commitCorrection(CorrectionInfo correctionInfo) {
			System.out.println("softkeyboard preview: commitCorrection(\"" + correctionInfo + "\")");
			return false;
		}
	}

	private final InputMethodManager mManager = new InputMethodManager();
	private AbstractInputMethodImpl mMethod;
	private IBinder mToken;
	private InputBinding mBinding;
	private InputConnection input_connection;
	private EditorInfo mEditor;
	private boolean mRequested, mFullscreen, mCandidatesShown, mVisible, mStarted;
	private int mStatusIcon;
	private View mExtractView;
	private EditText mExtractEditor;
	private ExtractedText mExtracted;
	private final int[] mLocation = new int[2];

	public InputMethodService() {}

	public void launch_keyboard(boolean is_layershell) {
		// The standalone keyboard viewer creates the service directly.
		if (getBaseContext() == null)
			attachBaseContext(android.app.ActivityThread.currentApplication());
		kb_dialog = is_layershell ? new ATLKeyboardDialog(this) : new Dialog(this);
		kb_dialog.getWindow().getDecorView().setLayoutParams(
				new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT));
		onCreate();
		onBind(new Intent(android.view.inputmethod.InputMethod.SERVICE_INTERFACE));
		onInitializeInterface();
		ATLInputConnection connection = new ATLInputConnection();
		mMethod.bindInput(new InputBinding(connection, null, android.os.Process.myUid(), android.os.Process.myPid()));
		mMethod.startInput(connection, new EditorInfo());

		kb_box = new LinearLayout(this);
		kb_box.setLayoutParams(new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT));
		kb_box.setOrientation(LinearLayout.VERTICAL);
		setCandidatesView(onCreateCandidatesView());
		setInputView(onCreateInputView());
		kb_dialog.setContentView(kb_box);
		showWindow(true);
		onComputeInsets(new Insets());
	}

	public void sendKeyChar(char c) {
		InputConnection ic = getCurrentInputConnection();
		if (ic == null) return;
		if (c == '\n') {
			if (!sendDefaultEditorAction(true)) sendDownUpKeyEvents(KeyEvent.KEYCODE_ENTER);
		} else if (c >= '0' && c <= '9') {
			sendDownUpKeyEvents(KeyEvent.KEYCODE_0 + c - '0');
		} else {
			ic.commitText(String.valueOf(c), 1);
		}
	}

	public boolean sendDefaultEditorAction(boolean fromEnterKey) {
		EditorInfo info = getCurrentInputEditorInfo();
		if (info == null || (fromEnterKey && (info.imeOptions & EditorInfo.IME_FLAG_NO_ENTER_ACTION) != 0))
			return false;
		int action = info.imeOptions & EditorInfo.IME_MASK_ACTION;
		if (action == EditorInfo.IME_ACTION_NONE) return false;
		InputConnection ic = getCurrentInputConnection();
		if (ic != null) ic.performEditorAction(action);
		return true;
	}

	public void sendDownUpKeyEvents(int keyCode) {
		InputConnection ic = getCurrentInputConnection();
		if (ic == null) return;
		long now = android.os.SystemClock.uptimeMillis();
		int flags = KeyEvent.FLAG_SOFT_KEYBOARD | KeyEvent.FLAG_KEEP_TOUCH_MODE;
		ic.sendKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_DOWN, keyCode, 0, 0, -1, 0, flags));
		ic.sendKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_UP, keyCode, 0, 0, -1, 0, flags));
	}

	public void setInputView(View view) {
		if (kb_box != null && kb_view != null) kb_box.removeView(kb_view);
		kb_view = view;
		if (kb_box != null && view != null) kb_box.addView(view);
	}

	public void setCandidatesView(View view) {
		if (kb_box != null && candidates_view != null) kb_box.removeView(candidates_view);
		candidates_view = view;
		if (view != null) {
			if (kb_box != null) kb_box.addView(view, mExtractView == null ? 0 : 1);
			updateCandidatesVisibility();
		}
	}

	public void setExtractView(View view) {
		if (kb_box != null && mExtractView != null) kb_box.removeView(mExtractView);
		mExtractView = view;
		mExtractEditor = view == null ? null : view.findViewById(android.R.id.inputExtractEditText);
		if (view != null) {
			if (kb_box != null) kb_box.addView(view, 0);
			view.setVisibility(mFullscreen ? View.VISIBLE : View.GONE);
		}
	}

	public InputBinding getCurrentInputBinding() {
		return mBinding;
	}

	@Override public IBinder onBind(Intent intent) {
		if (mMethod == null) mMethod = onCreateInputMethodInterface();
		return mMethod.asBinder();
	}

	@Override public boolean onUnbind(Intent intent) {
		if (mMethod != null && mBinding != null) mMethod.unbindInput();
		mManager.detachLocalInputMethod(mToken);
		mToken = null;
		return super.onUnbind(intent);
	}

	public LayoutInflater getLayoutInflater() {
		return (LayoutInflater)getSystemService("layout_inflater");
	}

	public boolean onEvaluateInputViewShown() {
		if (android.provider.Settings.Secure.getInt(null,
				android.provider.Settings.Secure.SHOW_IME_WITH_HARD_KEYBOARD, 0) != 0) return true;
		if (getBaseContext() == null) return false;
		Configuration config = getResources().getConfiguration();
		return config.keyboard == Configuration.KEYBOARD_NOKEYS
				|| config.hardKeyboardHidden == Configuration.HARDKEYBOARDHIDDEN_YES;
	}

	private void updateCandidatesVisibility() {
		if (candidates_view != null)
			candidates_view.setVisibility(mCandidatesShown ? View.VISIBLE : mFullscreen ? View.GONE : View.INVISIBLE);
	}

	public void setCandidatesViewShown(boolean shown) {
		mCandidatesShown = shown;
		updateCandidatesVisibility();
		if (!mRequested && mVisible != shown) {
			if (shown) showWindow(false);
			else hideWindow();
		}
	}

	public void showStatusIcon(int resId) {
		mStatusIcon = resId;
		if (kb_dialog != null) kb_dialog.getWindow().setIcon(resId);
	}

	public void hideStatusIcon() {
		showStatusIcon(0);
	}

	public void updateInputViewShown() {
		if (!mVisible) return;
		boolean show = mRequested && onEvaluateInputViewShown();
		if (show && kb_view == null) setInputView(onCreateInputView());
		if (kb_view != null) kb_view.setVisibility(show ? View.VISIBLE : View.GONE);
	}

	public void updateFullscreenMode() {
		boolean fullscreen = mRequested && onEvaluateFullscreenMode();
		if (fullscreen != mFullscreen) {
			mFullscreen = fullscreen;
			InputConnection ic = getCurrentInputConnection();
			if (ic != null) ic.reportFullscreenMode(fullscreen);
			if (mExtractView != null) mExtractView.setVisibility(fullscreen ? View.VISIBLE : View.GONE);
			updateCandidatesVisibility();
		}
		if (kb_dialog != null) onConfigureWindow(kb_dialog.getWindow(), mFullscreen, !mRequested);
	}

	public boolean isFullscreenMode() {
		return mFullscreen;
	}

	public int getMaxWidth() {
		return (kb_view != null && kb_view.getWidth() > 0) ? kb_view.getWidth() : Resources.getSystem().getDisplayMetrics().widthPixels;
	}

	public EditorInfo getCurrentInputEditorInfo() {
		return mEditor;
	}

	public void requestHideSelf(int flags) {
		if (mVisible || mRequested) hideWindow();
	}

	public Dialog getWindow() {
		return kb_dialog;
	}

	public InputConnection getCurrentInputConnection() {
		return input_connection;
	}

	public void onInitializeInterface() {}

	public void onUnbindInput() {}

	public void onWindowShown() {}

	public void onWindowHidden() {}

	public void onUpdateCursorAnchorInfo(android.view.inputmethod.CursorAnchorInfo cursorAnchorInfo) {}

	public void onExtractedCursorMovement(int dx, int dy) {
		if (dy != 0) hideCandidatesForScrollableText();
	}

	private void hideCandidatesForScrollableText() {
		if (mExtractEditor != null && (mExtractEditor.canScrollVertically(-1) || mExtractEditor.canScrollVertically(1)))
			setCandidatesViewShown(false);
	}

	public void onExtractedTextClicked() {
		hideCandidatesForScrollableText();
	}

	public void onUpdateSelection(int oldSelStart, int oldSelEnd, int newSelStart, int newSelEnd, int candidatesStart, int candidatesEnd) {
		if (mExtractEditor == null || mExtracted == null || !mFullscreen) return;
		int length = mExtractEditor.getText().length();
		mExtractEditor.setSelection(Math.min(length, Math.max(0, newSelStart - mExtracted.startOffset)),
				Math.min(length, Math.max(0, newSelEnd - mExtracted.startOffset)));
	}

	public void onUpdateExtractedText(int token, ExtractedText text) {
		mExtracted = text;
		if (text != null && mExtractEditor != null && mFullscreen) {
			if (text.text != null) mExtractEditor.setText(text.text);
			onUpdateSelection(0, 0, text.selectionStart + text.startOffset, text.selectionEnd + text.startOffset, -1, -1);
		}
	}

	public void onDisplayCompletions(CompletionInfo[] completions) {}
	public void onViewClicked(boolean focusChanged) {}
	public void onAppPrivateCommand(String action, android.os.Bundle data) {}
	public void onUpdateCursor(android.graphics.Rect cursor) {}
	protected void onCurrentInputMethodSubtypeChanged(InputMethodSubtype subtype) {}
	public boolean onStartStylusHandwriting() { return false; }

	public void onFinishInputView(boolean finishingInput) {
		if (!finishingInput) {
			InputConnection ic = getCurrentInputConnection();
			if (ic != null)
				ic.finishComposingText();
		}
	}

	public boolean onEvaluateFullscreenMode() {
		if (getBaseContext() == null) return false;
		Configuration config = getResources().getConfiguration();
		if (config.orientation != Configuration.ORIENTATION_LANDSCAPE)
			return false;
		EditorInfo info = getCurrentInputEditorInfo();
		return info == null || (info.imeOptions & EditorInfo.IME_FLAG_NO_FULLSCREEN) == 0;
	}

	public boolean isInputViewShown() {
		return mVisible && kb_view != null && kb_view.getVisibility() == View.VISIBLE;
	}

	public void showWindow(boolean showInput) {
		if (kb_dialog == null) return;
		boolean wasVisible = mVisible;
		mVisible = true;
		mRequested = showInput;
		updateFullscreenMode();
		updateInputViewShown();
		if (!wasVisible) {
			if (mStatusIcon != 0) kb_dialog.getWindow().setIcon(mStatusIcon);
			kb_dialog.show();
			onWindowShown();
		}
		if (showInput && !mStarted && mEditor != null) {
			mStarted = true;
			onStartInputView(mEditor, false);
		}
	}

	public void hideWindow() {
		if (mStarted) {
			mStarted = false;
			onFinishInputView(false);
		}
		mRequested = false;
		updateFullscreenMode();
		if (mVisible) {
			mVisible = false;
			if (kb_dialog != null) kb_dialog.hide();
			onWindowHidden();
		}
	}

	/* AOSP without the settings observer's hard-keyboard preference: not shown when the view is not wanted, or
	 * when only implicit and the IME would be fullscreen and is not up yet. */
	public boolean onShowInputRequested(int flags, boolean configChange) {
		if (!onEvaluateInputViewShown())
			return false;
		if ((flags & android.view.inputmethod.InputMethod.SHOW_EXPLICIT) == 0) {
			if (!configChange && onEvaluateFullscreenMode() && !isInputViewShown())
				return false;
			if (getResources().getConfiguration().keyboard != Configuration.KEYBOARD_NOKEYS)
				return false;
		}
		return true;
	}

	public final boolean shouldOfferSwitchingToNextInputMethod() {
		return mManager.shouldOfferSwitchingToNextInputMethod(mToken);
	}

	public final boolean switchToNextInputMethod(boolean onlyCurrentIme) {
		return mManager.switchToNextInputMethod(mToken, onlyCurrentIme);
	}

	public final boolean switchToPreviousInputMethod() {
		return mManager.switchToLastInputMethod(mToken);
	}

	public void switchInputMethod(String id) {
		switchInputMethod(id, null);
	}

	public final void switchInputMethod(String id, InputMethodSubtype subtype) {
		mManager.setInputMethodAndSubtype(mToken, id, subtype);
	}

	/* AOSP: ISE after onCreate(); isHighEndGfx() is true on a desktop (not a low-RAM device) */
	@Deprecated
	public boolean enableHardwareAcceleration() {
		if (kb_dialog != null)
			throw new IllegalStateException("Must be called before onCreate()");
		return true;
	}

	private boolean dispatchMovement(int keyCode, KeyEvent event) {
		if (!mFullscreen || mExtractEditor == null) return false;
		switch (keyCode) {
			case KeyEvent.KEYCODE_DPAD_UP:
			case KeyEvent.KEYCODE_DPAD_DOWN:
			case KeyEvent.KEYCODE_DPAD_LEFT:
			case KeyEvent.KEYCODE_DPAD_RIGHT:
				return mExtractEditor.dispatchKeyEvent(event);
			default:
				return false;
		}
	}

	public boolean onKeyDown(int keyCode, KeyEvent event) {
		if (keyCode == KeyEvent.KEYCODE_BACK && (mVisible || mRequested)) {
			event.startTracking();
			return true;
		}
		return dispatchMovement(keyCode, event);
	}

	public boolean onKeyUp(int keyCode, KeyEvent event) {
		if (keyCode == KeyEvent.KEYCODE_BACK && event.isTracking() && !event.isCanceled()) {
			requestHideSelf(0);
			return true;
		}
		return dispatchMovement(keyCode, event);
	}

	/* AOSP onKeyLongPress(): false */
	public boolean onKeyLongPress(int keyCode, KeyEvent event) {
		return false;
	}

	public boolean onKeyMultiple(int keyCode, int count, KeyEvent event) {
		return dispatchMovement(keyCode, event);
	}

	/* --- */

	public AbstractInputMethodImpl onCreateInputMethodInterface() {
		return new InputMethodImpl();
	}

	@Override public AbstractInputMethodSessionImpl onCreateInputMethodSessionInterface() {
		return new InputMethodSessionImpl();
	}

	public View onCreateCandidatesView() {
		return null;
	}

	public View onCreateInputView() {
		return null;
	}

	public void onConfigurationChanged(Configuration configuration) {
		super.onConfigurationChanged(configuration);
		onInitializeInterface();
		if (kb_box != null) {
			setCandidatesView(onCreateCandidatesView());
			setInputView(onCreateInputView());
		}
		updateFullscreenMode();
		updateInputViewShown();
		if (mEditor != null) onStartInput(mEditor, true);
		if (mStarted) onStartInputView(mEditor, true);
	}

	public void onConfigureWindow(Window win, boolean isFullscreen, boolean isCandidatesOnly) {
		win.setLayout(LayoutParams.MATCH_PARENT, isFullscreen ? LayoutParams.MATCH_PARENT : LayoutParams.WRAP_CONTENT);
	}

	public void onComputeInsets(Insets insets) {
		int height = kb_dialog == null ? 0 : kb_dialog.getWindow().getDecorView().getHeight();
		int top = height;
		if (kb_view != null && kb_view.getVisibility() == View.VISIBLE) {
			kb_view.getLocationInWindow(mLocation);
			top = mLocation[1];
		}
		insets.contentTopInsets = mFullscreen ? height : top;
		if (candidates_view != null && candidates_view.getVisibility() == View.VISIBLE) {
			candidates_view.getLocationInWindow(mLocation);
			top = mLocation[1];
		}
		insets.visibleTopInsets = top;
		insets.touchableInsets = Insets.TOUCHABLE_INSETS_VISIBLE;
		insets.touchableRegion.setEmpty();
	}

	public void onStartInput(EditorInfo info, boolean restarting) {
	}

	public void onFinishInput() {
		InputConnection ic = getCurrentInputConnection();
		if (ic != null) ic.finishComposingText();
	}

	public void onStartInputView(EditorInfo info, boolean restarting) {
	}

	public void onBindInput() {
	}

	/* --- */

	public static final class Insets {
		public int contentTopInsets;
		public int visibleTopInsets;
		public final Region touchableRegion = new Region();
		public static final int TOUCHABLE_INSETS_FRAME = ViewTreeObserver.InternalInsetsInfo.TOUCHABLE_INSETS_FRAME;
		public static final int TOUCHABLE_INSETS_CONTENT = ViewTreeObserver.InternalInsetsInfo.TOUCHABLE_INSETS_CONTENT;
		public static final int TOUCHABLE_INSETS_VISIBLE = ViewTreeObserver.InternalInsetsInfo.TOUCHABLE_INSETS_VISIBLE;
		public static final int TOUCHABLE_INSETS_REGION = ViewTreeObserver.InternalInsetsInfo.TOUCHABLE_INSETS_REGION;
		public int touchableInsets;
	}

	private void finishInput() {
		if (mStarted) {
			mStarted = false;
			onFinishInputView(true);
		}
		if (mEditor != null) onFinishInput();
		mEditor = null;
		mExtracted = null;
		input_connection = mBinding == null ? null : mBinding.getConnection();
	}

	public class InputMethodImpl extends AbstractInputMethodImpl {
		@Override public void attachToken(IBinder token) {
			if (mToken != null || token == null) return;
			mToken = token;
			if (getBaseContext() == null) return;
			ComponentName name = new ComponentName(InputMethodService.this, InputMethodService.this.getClass());
			InputMethodInfo info;
			try {
				android.content.pm.ResolveInfo resolve = new android.content.pm.ResolveInfo();
				resolve.serviceInfo = getPackageManager().getServiceInfo(name, android.content.pm.PackageManager.GET_META_DATA);
				info = new InputMethodInfo(InputMethodService.this, resolve);
			} catch (android.content.pm.PackageManager.NameNotFoundException | java.io.IOException
					| org.xmlpull.v1.XmlPullParserException e) {
				return;
			}
			mManager.attachLocalInputMethod(token, info, this, InputMethodService.this);
		}

		@Override public void bindInput(InputBinding binding) {
			mBinding = binding;
			input_connection = binding.getConnection();
			onBindInput();
		}

		@Override public void unbindInput() {
			finishInput();
			onUnbindInput();
			mBinding = null;
			input_connection = null;
		}

		@Override public void startInput(InputConnection connection, EditorInfo info) {
			if (mEditor != null) finishInput();
			start(connection, info, false);
		}

		@Override public void restartInput(InputConnection connection, EditorInfo info) {
			start(connection, info, true);
		}

		private void start(InputConnection connection, EditorInfo info, boolean restarting) {
			input_connection = connection != null ? connection : mBinding == null ? null : mBinding.getConnection();
			mEditor = info;
			onStartInput(info, restarting);
			if (mRequested) {
				mStarted = true;
				onStartInputView(info, restarting);
			}
		}

		@Override public void changeInputMethodSubtype(InputMethodSubtype subtype) {
			onCurrentInputMethodSubtypeChanged(subtype);
		}
	}

	public class InputMethodSessionImpl extends AbstractInputMethodSessionImpl {
		@Override public void finishInput() {
			if (isEnabled()) InputMethodService.this.finishInput();
		}
		@Override public void updateSelection(int oldStart, int oldEnd, int newStart, int newEnd, int start, int end) {
			if (isEnabled()) onUpdateSelection(oldStart, oldEnd, newStart, newEnd, start, end);
		}
		@Override public void viewClicked(boolean focusChanged) {
			if (isEnabled()) onViewClicked(focusChanged);
		}
		@Override public void updateCursor(android.graphics.Rect cursor) {
			if (isEnabled()) onUpdateCursor(cursor);
		}
		@Override public void displayCompletions(CompletionInfo[] completions) {
			if (isEnabled()) onDisplayCompletions(completions);
		}
		@Override public void updateExtractedText(int token, ExtractedText text) {
			if (isEnabled()) onUpdateExtractedText(token, text);
		}
		@Override public void appPrivateCommand(String action, android.os.Bundle data) {
			if (isEnabled()) onAppPrivateCommand(action, data);
		}
		@Override public void toggleSoftInput(int showFlags, int hideFlags) {
			if (!isEnabled()) return;
			if (mVisible) requestHideSelf(hideFlags);
			else showWindow(true);
		}
		@Override public void updateCursorAnchorInfo(android.view.inputmethod.CursorAnchorInfo info) {
			if (isEnabled()) onUpdateCursorAnchorInfo(info);
		}
		@Override public void removeImeSurface() {
			if (isEnabled() && !mVisible && kb_dialog != null) kb_dialog.dismiss();
		}
	}
}
