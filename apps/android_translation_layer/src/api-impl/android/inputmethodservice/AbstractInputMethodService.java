package android.inputmethodservice;

import android.app.Service;
import android.os.Binder;
import android.os.IBinder;
import android.os.IInterface;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.inputmethod.InputMethod;
import android.view.inputmethod.InputMethodSession;

public abstract class AbstractInputMethodService extends Service implements KeyEvent.Callback {
	private final KeyEvent.DispatcherState mDispatcherState = new KeyEvent.DispatcherState();

	public AbstractInputMethodService() {}

	public abstract AbstractInputMethodImpl onCreateInputMethodInterface();
	public abstract AbstractInputMethodSessionImpl onCreateInputMethodSessionInterface();

	public KeyEvent.DispatcherState getKeyDispatcherState() {
		return mDispatcherState;
	}

	public boolean onTrackballEvent(MotionEvent event) { return false; }
	public boolean onGenericMotionEvent(MotionEvent event) { return false; }

	public abstract class AbstractInputMethodImpl implements InputMethod, IInterface {
		private final Binder mBinder = new Binder();

		protected AbstractInputMethodImpl() {
			mBinder.attachInterface(this, "com.android.internal.inputmethod.IInputMethod");
		}

		public final IBinder asBinder() { return mBinder; }

		@Override public void createSession(SessionCallback callback) {
			callback.sessionCreated(onCreateInputMethodSessionInterface());
		}

		@Override public void setSessionEnabled(InputMethodSession session, boolean enabled) {
			((AbstractInputMethodSessionImpl) session).setEnabled(enabled);
		}

		@Override public void revokeSession(InputMethodSession session) {
			((AbstractInputMethodSessionImpl) session).revokeSelf();
		}
	}

	public abstract class AbstractInputMethodSessionImpl implements InputMethodSession {
		private boolean mEnabled = true;
		private boolean mRevoked;

		public boolean isEnabled() { return mEnabled; }
		public boolean isRevoked() { return mRevoked; }

		public void setEnabled(boolean enabled) {
			if (!mRevoked) mEnabled = enabled;
		}

		public void revokeSelf() {
			mRevoked = true;
			mEnabled = false;
		}

		@Override public void dispatchKeyEvent(int seq, KeyEvent event, EventCallback callback) {
			boolean handled = isEnabled() && event.dispatch(AbstractInputMethodService.this, mDispatcherState, this);
			if (callback != null) callback.finishedEvent(seq, handled);
		}

		@Override public void dispatchTrackballEvent(int seq, MotionEvent event, EventCallback callback) {
			boolean handled = isEnabled() && onTrackballEvent(event);
			if (callback != null) callback.finishedEvent(seq, handled);
		}

		@Override public void dispatchGenericMotionEvent(int seq, MotionEvent event, EventCallback callback) {
			boolean handled = isEnabled() && onGenericMotionEvent(event);
			if (callback != null) callback.finishedEvent(seq, handled);
		}
	}
}
