// SPDX-License-Identifier: GPL-3.0-only
package android.webkit;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.location.Criteria;
import android.location.LocationListener;
import android.location.LocationManager;
import android.os.Looper;
import android.view.InputDevice;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.widget.ZoomControls;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.concurrent.atomic.AtomicReference;
import junit.framework.TestCase;

@SuppressWarnings("deprecation")
public class WebFallbackTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testUploadChooserDefaults() {
		AtlFileChooserParams params = new AtlFileChooserParams(WebChromeClient.FileChooserParams.MODE_OPEN_MULTIPLE,
				".PNG,image/png, application/vnd.demo+json,invalid");
		assertFalse(params.isCaptureEnabled());
		assertNull(params.getTitle());
		assertNull(params.getFilenameHint());
		assertEquals(WebChromeClient.FileChooserParams.PERMISSION_MODE_READ, params.getPermissionMode());
		Intent open = params.createIntent();
		assertEquals(Intent.ACTION_GET_CONTENT, open.getAction());
		assertTrue(open.getBooleanExtra(Intent.EXTRA_ALLOW_MULTIPLE, false));
		assertEquals("*/*", open.getType());
		assertEquals(Arrays.asList("image/png", "application/vnd.demo+json"),
				Arrays.asList(open.getStringArrayExtra(Intent.EXTRA_MIME_TYPES)));
		AtlFileChooserParams save = new AtlFileChooserParams(WebChromeClient.FileChooserParams.MODE_SAVE, ".pdf");
		assertEquals(WebChromeClient.FileChooserParams.PERMISSION_MODE_READ_WRITE, save.getPermissionMode());
		assertEquals(Intent.ACTION_CREATE_DOCUMENT, save.createIntent().getAction());
		assertEquals("application/pdf", save.createIntent().getType());
		AtlFileChooserParams folder = new AtlFileChooserParams(WebChromeClient.FileChooserParams.MODE_OPEN_FOLDER, "");
		assertEquals(0, folder.getAcceptTypes().length);
		assertEquals(Intent.ACTION_OPEN_DOCUMENT_TREE, folder.createIntent().getAction());
	}

	public void testProviderSingletonsAndLegacySettings() {
		assertSame(WebIconDatabase.getInstance(), WebIconDatabase.getInstance());
		assertSame(ServiceWorkerController.getInstance(), ServiceWorkerController.getInstance());
		WebSettings settings = new WebSettings();
		settings.setRenderPriority(WebSettings.RenderPriority.HIGH);
		settings.setDatabasePath("site");
		settings.setGeolocationEnabled(false);
		settings.setGeolocationDatabasePath("geo");
		assertEquals("site", settings.getDatabasePath());
		assertFalse(settings.getGeolocationEnabled());
		assertEquals(WebSettings.LOAD_DEFAULT, settings.getCacheMode());
	}

	public void testNoWebFormStore() {
		WebViewDatabase database = WebViewDatabase.getInstance(null);
		assertFalse(database.hasFormData());
		assertFalse(database.hasUsernamePassword());
		database.clearFormData();
		database.clearUsernamePassword();
		assertFalse(database.hasFormData());
		assertFalse(database.hasUsernamePassword());
	}

	public void testHistoryCopyKeepsEntryIdentity() {
		String url = "https://example.invalid/";
		WebBackForwardList history = WebView.historySnapshot(new String[]{url, url, "A", url, url, "B"}, 1);
		assertFalse(history.getCurrentItem().getId() == history.getItemAtIndex(0).getId());
		WebBackForwardList copy = history.clone();
		assertNotSame(history.getCurrentItem(), copy.getCurrentItem());
		assertEquals(history.getCurrentItem().getId(), copy.getCurrentItem().getId());
	}

	public void testGeolocationStatusDoesNotPublishAFix() {
		AtomicReference<LocationListener> listener = new AtomicReference<>();
		LocationManager manager = new LocationManager(null) {
			@Override public void requestLocationUpdates(long time, float distance, Criteria criteria,
					LocationListener callback, Looper looper) {
				listener.set(callback);
			}
			@Override public void removeUpdates(LocationListener callback) {
				assertTrue(listener.compareAndSet(callback, null));
			}
		};
		Context context = new ContextWrapper(null) {
			@Override public Object getSystemService(String name) {
				assertEquals(Context.LOCATION_SERVICE, name);
				return manager;
			}
		};
		AtlGeolocationProvider provider = new AtlGeolocationProvider(context);
		provider.start(0, false);
		listener.get().onProviderEnabled("gps");
		listener.get().onStatusChanged("gps", 0, null);
		listener.get().onProviderDisabled("gps");
		provider.stop();
		assertNull(listener.get());
	}

	public void testNavigationAndRequestMetadata() throws Exception {
		WebView view = new WebView(ATLLoadedApp.getPrimaryApplication().getApplication());
		try {
			ArrayList<WebResourceRequest> requests = new ArrayList<>();
			view.setWebViewClient(new WebViewClient() {
				@Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest request) {
					requests.add(request);
					return false;
				}
				@Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest request) {
					requests.add(request);
					return null;
				}
			});
			String url = "android-asset:///assets/index.html";
			view.internalShouldOverrideUrlLoading(url, true, false);
			view.internalShouldInterceptRequest(url, "POST", "SEC-FETCH-USER:?1\u001fX-Value: a:b", false);
			assertTrue(requests.get(0).isRedirect());
			assertTrue(requests.get(0).isForMainFrame());
			assertEquals("GET", requests.get(0).getMethod());
			assertFalse(requests.get(1).isRedirect());
			assertFalse(requests.get(1).isForMainFrame());
			assertTrue(requests.get(1).hasGesture());
			assertEquals("POST", requests.get(1).getMethod());
			assertEquals("a:b", requests.get(1).getRequestHeaders().get("x-value"));
			assertEquals("file:///android_asset/index.html", requests.get(1).getUrl().toString());
		} finally {
			view.destroy();
		}
	}

	public void testUnhandledKeyboardFallback() {
		KeyEvent original = new KeyEvent(14, 27, KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_BUTTON_A,
				2, 0, KeyCharacterMap.VIRTUAL_KEYBOARD, 45, KeyEvent.FLAG_FROM_SYSTEM, InputDevice.SOURCE_GAMEPAD);
		KeyEvent replacement = WebViewClient.fallbackKeyEvent(original);
		assertNotNull(replacement);
		try {
			assertEquals(KeyEvent.KEYCODE_DPAD_CENTER, replacement.getKeyCode());
			assertEquals(KeyEvent.KEYCODE_BUTTON_A, original.getKeyCode());
			assertEquals(original.getFlags() | KeyEvent.FLAG_FALLBACK, replacement.getFlags());
			assertEquals(original.getAction(), replacement.getAction());
			assertEquals(original.getRepeatCount(), replacement.getRepeatCount());
			assertEquals(original.getDownTime(), replacement.getDownTime());
			assertEquals(original.getEventTime(), replacement.getEventTime());
			assertEquals(original.getSource(), replacement.getSource());
			assertEquals(original.getScanCode(), replacement.getScanCode());
			assertEquals(original.getDeviceId(), replacement.getDeviceId());
			assertNull(WebViewClient.fallbackKeyEvent(replacement));
			assertNull(WebViewClient.fallbackKeyEvent(KeyEvent.changeFlags(original, KeyEvent.FLAG_FALLBACK)));
			assertNull(WebViewClient.fallbackKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_A)));
		} finally {
			replacement.recycle();
		}
	}

	public void testProcessTimersAreSeparateFromViewPause() {
		Context context = ATLLoadedApp.getPrimaryApplication().getApplication();
		WebView first = new WebView(context);
		WebView second = new WebView(context);
		WebView later = null;
		try {
			assertTrue(Arrays.asList(first.internalFrameScripts("https://example.invalid", true))
					.contains(WebView.timerScript(false)));
			second.onPause();
			first.pauseTimers();
			first.pauseTimers();
			assertFalse(first.isPaused());
			assertTrue(second.isPaused());
			later = new WebView(context);
			for (WebView view : new WebView[] { first, second, later })
				assertTrue(Arrays.asList(view.internalFrameScripts("https://example.invalid", true))
						.contains(WebView.timerScript(true)));
			later.resumeTimers();
			assertTrue(second.isPaused());
			assertTrue(Arrays.asList(first.internalFrameScripts("https://example.invalid", true))
					.contains(WebView.timerScript(false)));
			second.onResume();
			assertFalse(second.isPaused());
		} finally {
			first.resumeTimers();
			if (later != null) later.destroy();
			second.destroy();
			first.destroy();
		}
	}

	public void testFileSchemeCookiesRemainIsolated() {
		CookieManager.setAcceptFileSchemeCookies(true);
		assertFalse(CookieManager.allowFileSchemeCookies());
		CookieManager cookies = CookieManager.getInstance();
		AtomicReference<Boolean> accepted = new AtomicReference<>();
		cookies.setCookie("file:///one", "a=1");
		cookies.setCookie("FILE:///two", "a=2", accepted::set);
		assertEquals(Boolean.FALSE, accepted.get());
		assertNull(cookies.getCookie("file:///one"));
		assertNull(cookies.getCookie("file:///two"));
		CookieManager.setAcceptFileSchemeCookies(false);
		assertFalse(CookieManager.allowFileSchemeCookies());
	}

	public void testLegacyMethodsPreserveThreadAndStorageBoundaries() throws Exception {
		Context context = ATLLoadedApp.getPrimaryApplication().getApplication();
		WebViewDatabase database = WebViewDatabase.getInstance(context);
		WebView view = new WebView(context);
		try {
			Runnable[] methods = {
					view::clearSslPreferences,
					() -> view.setCertificate(null),
					() -> view.setMapTrackballToArrowKeys(false),
					() -> view.savePassword("example.invalid", "user", "sample"),
					view::clearFormData
			};
			for (Runnable method : methods) method.run();
			ArrayList<RuntimeException> failures = new ArrayList<>();
			Thread other = new Thread(() -> {
				for (Runnable method : methods) {
					try { method.run(); }
					catch (RuntimeException failure) { failures.add(failure); }
				}
			});
			other.start();
			other.join();
			assertEquals(context.getApplicationInfo().targetSdkVersion >= 18 ? methods.length : 0, failures.size());
			assertFalse(database.hasUsernamePassword());
			assertNull(database.getHttpAuthUsernamePassword("example.invalid", ""));
		} finally {
			view.destroy();
		}
	}

	public void testZoomControlsAndViewThread() throws Exception {
		ArrayList<Boolean> directions = new ArrayList<>();
		WebView view = new WebView(ATLLoadedApp.getPrimaryApplication().getApplication()) {
			@Override public boolean zoomIn() { directions.add(true); return super.zoomIn(); }
			@Override public boolean zoomOut() { directions.add(false); return super.zoomOut(); }
		};
		try {
			assertFalse(view.isPrivateBrowsingEnabled());
			assertTrue(view.shouldDelayChildPressedState());
			view.invokeZoomPicker();
			ZoomControls controls = (ZoomControls) view.getZoomControls();
			assertSame(controls, view.getZoomControls());
			float initial = view.getScale();
			assertTrue(controls.getChildAt(0).callOnClick());
			assertEquals(Arrays.asList(true), directions);
			// The native constructor creates a plain View when WebKit is disabled.
			if (System.getenv("ATL_UGLY_ENABLE_WEBVIEW") == null)
				assertEquals(initial, view.getScale(), 0.001f);
			else
				assertEquals(initial * 1.25f, view.getScale(), 0.001f);
			assertTrue(controls.getChildAt(1).callOnClick());
			assertEquals(Arrays.asList(true, false), directions);
			assertEquals(initial, view.getScale(), 0.001f);
			AtomicReference<RuntimeException> error = new AtomicReference<>();
			Thread worker = new Thread(() -> {
				try { view.isPrivateBrowsingEnabled(); }
				catch (RuntimeException expected) { error.set(expected); }
			});
			worker.start();
			worker.join();
			assertEquals(view.getContext().getApplicationInfo().targetSdkVersion >= 18, error.get() != null);
		} finally {
			view.destroy();
		}
	}
}
