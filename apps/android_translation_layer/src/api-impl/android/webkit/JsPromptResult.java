package android.webkit;

public class JsPromptResult extends JsResult {
	String value;

	/** @hide */
	public JsPromptResult(ResultReceiver receiver) { super(receiver); }

	/** @hide */
	public JsPromptResult() { this(null); }

	public void confirm(String result) { finish(true, result); }

	/** @hide */
	public synchronized String getStringResult() { return value; }
}
