// SPDX-License-Identifier: GPL-3.0-only
package android.webkit;

import android.atl.ATLLoadedApp;
import android.graphics.Bitmap;
import android.os.Looper;
import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

@SuppressWarnings("deprecation")
public class WebProviderTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testPromptCompletionAndFallbackOwnership() {
		ArrayList<String> answers = new ArrayList<>();
		JsPromptResult prompt = new JsPromptResult(result -> {
			assertTrue(result.getResult());
			answers.add(((JsPromptResult)result).getStringResult());
		});
		prompt.confirm("input");
		prompt.cancel();
		prompt.confirm("duplicate");
		assertEquals(Arrays.asList("input"), answers);
		assertEquals("input", prompt.getStringResult());
		assertFalse(prompt.releaseToWebKit());
		JsResult unhandled = new JsResult(result -> fail());
		assertTrue(unhandled.releaseToWebKit());
		unhandled.confirm();
		assertFalse(unhandled.getResult());
		JsResult rejected = new JsResult(result -> answers.add(Boolean.toString(result.getResult())));
		rejected.cancel();
		rejected.confirm();
		assertEquals(Arrays.asList("input", "false"), answers);
	}

	public void testServiceWorkerPolicyAndSeparateDispatch() throws Exception {
		ServiceWorkerWebSettings offline = new ServiceWorkerWebSettings(null);
		assertEquals(WebSettings.LOAD_DEFAULT, offline.getCacheMode());
		assertTrue(offline.getBlockNetworkLoads());
		try { offline.setBlockNetworkLoads(false); fail(); } catch (SecurityException expected) {}
		offline.setAllowContentAccess(false);
		offline.setAllowFileAccess(true);
		offline.setCacheMode(WebSettings.LOAD_CACHE_ONLY);
		assertTrue(offline.getAllowFileAccess());
		assertFalse(offline.getAllowContentAccess());
		assertEquals(WebSettings.LOAD_CACHE_ONLY, offline.getCacheMode());

		WebView view = new WebView(ATLLoadedApp.getPrimaryApplication().getApplication());
		ServiceWorkerController controller = ServiceWorkerController.getInstance();
		ServiceWorkerWebSettings settings = controller.getServiceWorkerWebSettings();
		assertSame(settings, ServiceWorkerController.getInstance().getServiceWorkerWebSettings());
		boolean originallyBlocked = settings.getBlockNetworkLoads();
		try {
			settings.setBlockNetworkLoads(true);
			final ArrayList<String> calls = new ArrayList<>();
			controller.setServiceWorkerClient(new ServiceWorkerClient() {
				@Override public WebResourceResponse shouldInterceptRequest(WebResourceRequest request) {
					calls.add(request.getUrl().getPath());
					return new WebResourceResponse("application/javascript", "UTF-8",
							new ByteArrayInputStream(new byte[] { 'o', 'k' }));
				}
			});
			String url = "https://example.invalid/worker.js";
			byte[] bytes = view.internalShouldInterceptRequest(url, "GET", "Sec-Fetch-Dest: serviceworker", false);
			assertTrue(new String(bytes, StandardCharsets.UTF_8).endsWith("\n\nok"));
			assertEquals(Arrays.asList("/worker.js"), calls);
			assertNull(view.internalShouldInterceptRequest(url, "GET", "Sec-Fetch-Dest: script", false));
			controller.setServiceWorkerClient(null);
			bytes = view.internalShouldInterceptRequest(url, "GET", "service-worker: script", false);
			assertTrue(new String(bytes, StandardCharsets.UTF_8).startsWith("403\n"));
			assertEquals(Arrays.asList("/worker.js"), calls);
		} finally {
			controller.setServiceWorkerClient(null);
			settings.setBlockNetworkLoads(originallyBlocked);
			view.destroy();
		}
	}

	public void testFaviconSurvivesHistoryCopyAndClear() {
		WebIconDatabase database = WebIconDatabase.getInstance();
		Bitmap bitmap = Bitmap.createBitmap(2, 2, Bitmap.Config.ARGB_8888);
		String url = "https://example.invalid/icon";
		try {
			database.open("unused");
			database.retainIconForPageUrl(url);
			WebIconDatabase.received(url, bitmap);
			ArrayList<Bitmap> got = new ArrayList<>();
			database.requestIconForPageUrl(url, (page, icon) -> { assertEquals(url, page); got.add(icon); });
			assertEquals(Arrays.asList(bitmap), got);
			WebBackForwardList history = WebView.historySnapshot(new String[]{url, url, "Title"}, 0);
			database.releaseIconForPageUrl(url);
			database.removeAllIcons();
			assertNull(WebIconDatabase.lookup(url));
			assertSame(bitmap, history.getCurrentItem().getFavicon());
			assertSame(bitmap, history.clone().getCurrentItem().getFavicon());
		} finally {
			database.removeAllIcons();
			bitmap.recycle();
		}
	}

	public void testRendererRecoveryAndCallbackOwnership() {
		WebView view = new WebView(ATLLoadedApp.getPrimaryApplication().getApplication());
		try {
			ArrayList<String> changes = new ArrayList<>();
			ArrayList<Runnable> queue = new ArrayList<>();
			assertNull(view.getWebViewRenderProcess());
			view.setWebViewRenderProcessClient(queue::add, new WebViewRenderProcessClient() {
				@Override public void onRenderProcessResponsive(WebView v, WebViewRenderProcess p) {
					assertSame(v.getWebViewRenderProcess(), p);
					changes.add("up");
				}
				@Override public void onRenderProcessUnresponsive(WebView v, WebViewRenderProcess p) {
					assertSame(v.getWebViewRenderProcess(), p);
					changes.add("down");
				}
			});
			view.setWebViewClient(new WebViewClient() {
				@Override public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail detail) {
					assertTrue(detail.didCrash());
					changes.add("gone");
					return true;
				}
			});
			view.internalRendererEvent(0);
			WebViewRenderProcess first = view.getWebViewRenderProcess();
			assertNotNull(first);
			view.internalRendererEvent(2);
			view.internalRendererEvent(2);
			view.internalRendererEvent(1);
			assertTrue(changes.isEmpty());
			assertEquals(2, queue.size());
			queue.remove(0).run();
			queue.remove(0).run();
			view.internalRendererEvent(2);
			view.internalRendererEvent(4);
			view.internalRendererEvent(0);
			queue.remove(0).run();
			assertNotSame(first, view.getWebViewRenderProcess());
			assertFalse(first.terminate());
			assertEquals(Arrays.asList("down", "up", "gone"), changes);
		} finally {
			view.destroy();
		}
	}
}
