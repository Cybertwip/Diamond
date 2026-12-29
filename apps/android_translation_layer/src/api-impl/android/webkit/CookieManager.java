package android.webkit;

import android.util.Log;
import java.util.Objects;

public class CookieManager {
	private static final String TAG = "CookieManager";
	/* AwCookieManager / AwSettings: cookies are accepted, third-party cookies only where a WebView allows them
	 * (default off for apps since Android 5). WebKit has one policy for all views: third-party cookies are
	 * accepted while one WebView allows them. */
	private static boolean acceptCookie = true;
	private static final java.util.Map<WebView, Boolean> acceptThirdParty = new java.util.WeakHashMap<>();

	private static final CookieManager INSTANCE = new CookieManager();

	public static CookieManager getInstance() {
		WebView.getFactory();
		return INSTANCE;
	}

	public void removeAllCookies(ValueCallback<Boolean> callback) {
		boolean hadCookies = callback != null && native_hasCookies();
		native_removeAllCookies();
		if (callback != null)
			callback.onReceiveValue(hadCookies);
	}

	/* AOSP (Chromium AwCookieManager.removeSessionCookies()): removes the cookies without an expiry date; the
	 * callback gets whether any was removed */
	public void removeSessionCookies(ValueCallback<Boolean> callback) {
		boolean removed = native_removeSessionCookies();
		if (callback != null)
			callback.onReceiveValue(removed);
	}

	public void removeExpiredCookie() { native_synchronizeCookies(true); }

	public void removeAllCookie() {
		native_removeAllCookies();
	}

	/* AOSP (WebViewChromium CookieManagerAdapter): removeSessionCookies() without callback */
	public void removeSessionCookie() {
		removeSessionCookies(null);
	}

	public void flush() { native_synchronizeCookies(false); }

	public boolean hasCookies() {
		return native_hasCookies();
	}

	/* AOSP (Chromium CookieManagerAdapter.getCookie() -> AwCookieManager.getCookieWithUrlFixup()): the URL fixup
	 * matches a pattern against the URL, so a null URL throws a NullPointerException */
	public String getCookie(String url) {
		Objects.requireNonNull(url, "url");
		return isFileUrl(url) ? null : native_getCookie(url);
	}

	/* AOSP CookieManager.setCookie(): value is a Set-Cookie header, an invalid one is ignored. As Chromium's
	 * CookieManagerAdapter: a null value is only logged (the callback hears nothing), and the URL fixup
	 * (AwCookieManager.fixupUrlValue()) matches a pattern against the URL, so a null URL throws a
	 * NullPointerException */
	public void setCookie(String url, String value) {
		if (value == null) {
			Log.e(TAG, "Not setting cookie with null value for URL: " + url);
			return;
		}
		Objects.requireNonNull(url, "url");
		if (!isFileUrl(url)) native_setCookie(url, value);
	}

	public void setCookie(String url, String value, ValueCallback<Boolean> callback) {
		if (value == null) {
			Log.e(TAG, "Not setting cookie with null value for URL: " + url);
			return;
		}
		Objects.requireNonNull(url, "url");
		boolean set = !isFileUrl(url) && native_setCookie(url, value);
		if (callback != null)
			callback.onReceiveValue(set);
	}

	public void setAcceptCookie(boolean accept) {
		synchronized (CookieManager.class) {
			acceptCookie = accept;
			updateAcceptPolicy();
		}
	}

	public boolean acceptCookie() {
		synchronized (CookieManager.class) {
			return acceptCookie;
		}
	}

	public boolean acceptThirdPartyCookies(WebView webview) {
		synchronized (CookieManager.class) {
			Boolean accept = acceptThirdParty.get(webview);
			return accept != null && accept;
		}
	}

	public void setAcceptThirdPartyCookies(WebView webView, boolean accept) {
		synchronized (CookieManager.class) {
			acceptThirdParty.put(webView, accept);
			updateAcceptPolicy();
		}
	}

	private static void updateAcceptPolicy() {
		/* WebKitCookieAcceptPolicy: ALWAYS 0, NEVER 1, NO_THIRD_PARTY 2 */
		native_setAcceptPolicy(!acceptCookie ? 1 : acceptThirdParty.containsValue(Boolean.TRUE) ? 0 : 2);
	}

	// File URLs share an origin. The WebKit cookie backend does not support
	// opting in to that legacy mode. Enforce the restriction at the API too.
	private static boolean isFileUrl(String url) {
		return url.trim().regionMatches(true, 0, "file:", 0, 5);
	}

	public static void setAcceptFileSchemeCookies(boolean accept) {
		getInstance(); // Enforce WebView initialization and disableWebView().
	}

	private native String native_getCookie(String url);
	private static native boolean native_setCookie(String url, String value);
	private static native void native_removeAllCookies();
	private static native boolean native_hasCookies();
	private static native boolean native_removeSessionCookies();
	private static native void native_synchronizeCookies(boolean removeExpired);
	private static native void native_setAcceptPolicy(int policy);

	public static boolean allowFileSchemeCookies() {
		getInstance();
		return false;
	}
}
