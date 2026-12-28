package android.view.inputmethod;

public interface InputMethod {
	String SERVICE_INTERFACE = "android.view.InputMethod";
	String SERVICE_META_DATA = "android.view.im";

	void attachToken(android.os.IBinder token);
	void bindInput(InputBinding binding);
	void unbindInput();
	void startInput(InputConnection inputConnection, EditorInfo info);
	void restartInput(InputConnection inputConnection, EditorInfo info);
	void createSession(SessionCallback callback);
	void setSessionEnabled(InputMethodSession session, boolean enabled);
	void revokeSession(InputMethodSession session);
	void changeInputMethodSubtype(InputMethodSubtype subtype);

	public static final int SHOW_EXPLICIT = 0x00001;
	public static final int SHOW_FORCED = 0x00002;

	public interface SessionCallback {
		public void sessionCreated(InputMethodSession session);
	}
}
