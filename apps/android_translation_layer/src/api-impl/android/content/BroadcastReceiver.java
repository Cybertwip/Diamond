package android.content;

import android.os.Bundle;
import android.os.Handler;
import android.os.UserHandle;
import java.util.function.Consumer;

public abstract class BroadcastReceiver {
	// A registration may use its own Handler. A second delivery on another
	// thread must never inherit this invocation's result or sender.
	private final ThreadLocal<PendingResult> current = new ThreadLocal<>();

	public static class PendingResult {
		private int resultCode;
		private String resultData;
		private Bundle resultExtras;
		private boolean abort;
		private boolean finished;
		private final boolean ordered;
		private final boolean initialSticky;
		private final String senderPackage;
		private final int senderUid;
		private Consumer<PendingResult> completion;
		private Handler timeoutHandler;
		private final Runnable timeout = () -> complete(false);

		public PendingResult() {
			this(-1, null, null, false, false, null, -1, null);
		}

		PendingResult(int code, String data, Bundle extras, boolean ordered, boolean initialSticky,
				String senderPackage, int senderUid, Consumer<PendingResult> completion) {
			setResult(code, data, extras);
			this.ordered = ordered;
			this.initialSticky = initialSticky;
			this.senderPackage = senderPackage;
			this.senderUid = senderUid;
			this.completion = completion;
		}

		public final void setResultCode(int code) { resultCode = code; }
		public final int getResultCode() { return resultCode; }
		public final void setResultData(String data) { resultData = data; }
		public final String getResultData() { return resultData; }
		public final void setResultExtras(Bundle extras) { resultExtras = extras; }

		public final Bundle getResultExtras(boolean makeMap) {
			if (makeMap && resultExtras == null)
				resultExtras = new Bundle();
			return resultExtras;
		}

		public final void setResult(int code, String data, Bundle extras) {
			resultCode = code;
			resultData = data;
			resultExtras = extras;
		}

		public final boolean getAbortBroadcast() { return abort; }
		public final void abortBroadcast() { abort = true; }
		public final void clearAbortBroadcast() { abort = false; }
		public int getSentFromUid() { return senderUid; }
		public String getSentFromPackage() { return senderPackage; }

		public final void finish() {
			complete(true);
		}

		private synchronized void scheduleTimeout(Handler handler, long millis) {
			if (!finished && completion != null) {
				timeoutHandler = handler;
				handler.postDelayed(timeout, millis);
			}
		}

		// goAsync() transfers responsibility for continuing an ordered
		// broadcast to the application. Advance once, even on a timeout.
		private void complete(boolean explicit) {
			Consumer<PendingResult> next;
			synchronized (this) {
				if (finished) {
					if (explicit)
						throw new IllegalStateException("Broadcast already finished");
					return;
				}
				finished = true;
				if (timeoutHandler != null) {
					timeoutHandler.removeCallbacks(timeout);
					timeoutHandler = null;
				}
				next = completion;
				completion = null;
			}
			if (next != null)
				next.accept(this);
		}
	}

	public abstract void onReceive(Context context, Intent intent);

	final void deliver(Context context, Intent intent, PendingResult result, Handler main) {
		PendingResult previous = current.get();
		current.set(result);
		try {
			onReceive(context, intent);
		} finally {
			boolean async = current.get() == null;
			if (previous == null)
				current.remove();
			else
				current.set(previous);
			if (async)
				result.scheduleTimeout(main, (intent.getFlags() & Intent.FLAG_RECEIVER_FOREGROUND) != 0 ? 10000 : 60000);
			else
				result.complete(false);
		}
	}

	private PendingResult requireResult() {
		PendingResult result = current.get();
		if (result == null)
			throw new IllegalStateException("BroadcastReceiver has no pending result");
		return result;
	}

	public PendingResult goAsync() {
		PendingResult result = current.get();
		current.remove();
		return result;
	}

	public boolean isOrderedBroadcast() {
		PendingResult result = current.get();
		return result != null && result.ordered;
	}

	public final boolean isInitialStickyBroadcast() {
		PendingResult result = current.get();
		return result != null && result.initialSticky;
	}

	public final String getSentFromPackage() {
		PendingResult result = current.get();
		return result == null ? null : result.getSentFromPackage();
	}

	public final int getSentFromUid() {
		PendingResult result = current.get();
		return result == null ? -1 : result.getSentFromUid();
	}

	/** @hide */
	public final UserHandle getSendingUser() {
		return android.os.Process.myUserHandle();
	}

	/** @hide */
	public int getSendingUserId() {
		return UserHandle.myUserId();
	}

	public final void setResultCode(int code) { requireResult().setResultCode(code); }

	public final int getResultCode() {
		PendingResult result = current.get();
		return result == null ? 0 : result.getResultCode();
	}

	public final void setResultData(String data) { requireResult().setResultData(data); }

	public final String getResultData() {
		PendingResult result = current.get();
		return result == null ? null : result.getResultData();
	}

	public final void setResultExtras(Bundle extras) { requireResult().setResultExtras(extras); }

	public final Bundle getResultExtras(boolean makeMap) {
		PendingResult result = current.get();
		return result == null ? null : result.getResultExtras(makeMap);
	}

	public final void setResult(int code, String data, Bundle extras) {
		requireResult().setResult(code, data, extras);
	}

	public final void abortBroadcast() { requireResult().abortBroadcast(); }

	public final void clearAbortBroadcast() {
		PendingResult result = current.get();
		if (result != null)
			result.clearAbortBroadcast();
	}

	public final boolean getAbortBroadcast() {
		PendingResult result = current.get();
		return result != null && result.getAbortBroadcast();
	}
}
