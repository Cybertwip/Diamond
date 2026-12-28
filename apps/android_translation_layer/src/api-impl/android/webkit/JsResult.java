package android.webkit;

/** The app may complete a WebChromeClient dialog from a later UI callback. */
public class JsResult {
	/** @hide */
	public interface ResultReceiver {
		void onJsResultComplete(JsResult result);
	}

	private ResultReceiver receiver;
	private boolean completed;
	private boolean confirmed;

	/** @hide */
	public JsResult(ResultReceiver receiver) {
		this.receiver = receiver;
	}

	/** @hide */
	public JsResult() { this(null); }

	public final void cancel() { finish(false, null); }

	public final void confirm() { finish(true, null); }

	final void finish(boolean answer, String value) {
		ResultReceiver callback;
		synchronized (this) {
			if (completed) return;
			completed = true;
			confirmed = answer;
			if (this instanceof JsPromptResult) ((JsPromptResult)this).value = value;
			callback = receiver;
			receiver = null;
		}
		if (callback != null) callback.onJsResultComplete(this);
	}

	// A WebChromeClient returning false leaves the dialog to WebKit, unless
	// it has already answered synchronously. Ignore any late app callback.
	synchronized boolean releaseToWebKit() {
		if (completed) return false;
		completed = true;
		receiver = null;
		return true;
	}

	/** @hide */
	public final synchronized boolean getResult() { return confirmed; }
}
