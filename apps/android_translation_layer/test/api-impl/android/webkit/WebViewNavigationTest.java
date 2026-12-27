// SPDX-License-Identifier: GPL-3.0-only
package android.webkit;

import android.atl.ATLLoadedApp;
import android.os.Bundle;
import android.os.Looper;
import android.view.View;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

/** ARM runtime tests. Deliver WebKit events directly to keep navigation deterministic and offline. */
public class WebViewNavigationTest extends TestCase {
	private static final String ASSET = "android-asset:///assets/start.html";
	private static final String PUBLIC = "file:///android_asset/start.html";

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
	}

	private WebView view;

	private WebView createView() {
		view = new WebView(ATLLoadedApp.getPrimaryApplication().getApplication());
		return view;
	}

	@Override protected void tearDown() {
		if (view != null)
			view.destroy();
	}

	public void testSnapshotIsIndependentAndPreservesRedirects() {
		String query = "https://example.invalid/?next=" + ASSET;
		String[] rows = {ASSET, null, "Start", "https://example.invalid/final", "https://example.invalid/start", "Title",
		                 query, query, "Next"};
		WebBackForwardList list = WebView.historySnapshot(rows, 1);
		rows[3] = "replaced";
		assertEquals(3, list.getSize());
		assertEquals(1, list.getCurrentIndex());
		assertEquals(PUBLIC, list.getItemAtIndex(0).getUrl());
		assertEquals(PUBLIC, list.getItemAtIndex(0).getOriginalUrl());
		assertEquals("https://example.invalid/final", list.getCurrentItem().getUrl());
		assertEquals("https://example.invalid/start", list.getCurrentItem().getOriginalUrl());
		assertEquals("Title", list.getCurrentItem().getTitle());
		assertEquals(query, list.getItemAtIndex(2).getUrl());
		assertNull(list.getItemAtIndex(-1));
		assertNull(list.getItemAtIndex(3));
		WebBackForwardList clone = list.clone();
		assertNotSame(list.getCurrentItem(), clone.getCurrentItem());
		assertEquals(list.getCurrentItem().getUrl(), clone.getCurrentItem().getUrl());
	}

	public void testInvalidSnapshotsHaveNoCurrentItem() {
		String[] row = {ASSET, ASSET, "Page"};
		for (WebBackForwardList list : Arrays.asList(WebView.historySnapshot(null, 0),
		    WebView.historySnapshot(new String[0], -1), WebView.historySnapshot(new String[]{ASSET}, 0),
		    WebView.historySnapshot(row, -1), WebView.historySnapshot(row, 1))) {
			assertEquals(-1, list.getCurrentIndex());
			assertEquals(0, list.getSize());
			assertNull(list.getCurrentItem());
		}
	}

	public void testCommittedVisitsTitlesAndSameDocumentNavigation() {
		ArrayList<String> events = new ArrayList<>();
		createView().setWebViewClient(new WebViewClient() {
			@Override public void onPageStarted(WebView v, String url, android.graphics.Bitmap icon) {
				events.add("start:" + v.getProgress() + ":" + url);
			}
			@Override public void doUpdateVisitedHistory(WebView v, String url, boolean reload) {
				events.add((reload ? "reload:" : "visit:") + url);
			}
			@Override public void onPageFinished(WebView v, String url) {
				events.add("end:" + v.getProgress() + ":" + url);
			}
		});
		view.setWebChromeClient(new WebChromeClient() {
			@Override public void onReceivedTitle(WebView v, String title) { events.add("title:" + title); }
		});
		view.internalLoadChanged(0, ASSET);
		view.internalLoadChanged(1, ASSET);
		view.internalUpdateVisitedHistory(ASSET, false);
		view.internalTitleChanged("Start");
		view.internalLoadChanged(3, ASSET);
		view.internalUpdateVisitedHistory(ASSET + "#part", false);
		view.internalLoadChanged(3, ASSET + "#part");
		view.internalUpdateVisitedHistory(ASSET + "#part", true);
		view.destroy();
		view.internalTitleChanged("stale");
		view.internalUpdateVisitedHistory(ASSET, false);
		view.internalLoadChanged(3, ASSET);
		assertEquals(Arrays.asList("start:10:" + PUBLIC, "visit:" + PUBLIC, "title:Start", "end:100:" + PUBLIC,
		    "visit:" + PUBLIC + "#part", "end:100:" + PUBLIC + "#part", "reload:" + PUBLIC + "#part"), events);
	}

	public void testNavigationRequestKeepsGestureAndRedirectSeparate() {
		ArrayList<WebResourceRequest> requests = new ArrayList<>();
		createView().setWebViewClient(new WebViewClient() {
			@Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest request) {
				requests.add(request);
				return request.hasGesture();
			}
		});
		assertTrue(view.internalShouldOverrideUrlLoading(ASSET, false, true));
		assertFalse(view.internalShouldOverrideUrlLoading(ASSET, true, false));
		assertEquals(PUBLIC, requests.get(0).getUrl().toString());
		assertFalse(requests.get(0).isRedirect());
		assertTrue(requests.get(1).isRedirect());
		assertFalse(requests.get(1).hasGesture());
		assertTrue(requests.get(1).isForMainFrame());
	}

	public void testEmptyHistoryCannotRestoreOldBundleData() {
		createView();
		assertFalse(view.canGoBack());
		assertFalse(view.canGoForward());
		assertFalse(view.canGoBackOrForward(Integer.MIN_VALUE));
		view.clearHistory();
		assertEquals(-1, view.copyBackForwardList().getCurrentIndex());
		Bundle state = new Bundle();
		String key = "android.webkit.WebView.ATL.session.v1";
		state.putByteArray(key, new byte[]{1});
		state.putFloat(key + ".scale", 2.f);
		state.putString("app", "keep");
		assertNull(view.saveState(state));
		assertFalse(state.containsKey(key));
		assertFalse(state.containsKey(key + ".scale"));
		assertEquals("keep", state.getString("app"));
		assertNull(view.restoreState(state));
	}

	public void testPauseResumeAndScrollBarState() {
		createView();
		assertFalse(view.isPaused());
		view.onPause();
		view.onPause();
		view.setVerticalScrollBarEnabled(false);
		view.setScrollBarStyle(View.SCROLLBARS_OUTSIDE_INSET);
		assertEquals(View.SCROLLBARS_OUTSIDE_INSET, view.getScrollBarStyle());
		assertTrue(view.isPaused());
		view.onResume();
		view.onResume();
		assertFalse(view.isPaused());
		assertFalse(view.isVerticalScrollBarEnabled());
		view.destroy();
		view.onPause();
		assertFalse(view.isPaused());
	}
}
