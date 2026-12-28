package android.webkit;

import java.util.Map;

/** A single client and settings object belong to the app's WebKit session. */
public class ServiceWorkerController {
	private static final class Holder {
		static final ServiceWorkerController INSTANCE = new ServiceWorkerController();
	}

	private final ServiceWorkerWebSettings settings = new ServiceWorkerWebSettings();
	private volatile ServiceWorkerClient client;

	public ServiceWorkerController() {}

	public static ServiceWorkerController getInstance() { return Holder.INSTANCE; }

	public ServiceWorkerWebSettings getServiceWorkerWebSettings() { return settings; }

	public void setServiceWorkerClient(ServiceWorkerClient client) { this.client = client; }

	// Only intercept requests WebKit positively identifies as worker loads.
	// An ordinary subresource must continue through WebViewClient.
	static boolean isWorkerRequest(Map<String, String> headers) {
		for (Map.Entry<String, String> entry : headers.entrySet()) {
			if (("Sec-Fetch-Dest".equalsIgnoreCase(entry.getKey()) && "serviceworker".equalsIgnoreCase(entry.getValue()))
					|| ("Service-Worker".equalsIgnoreCase(entry.getKey()) && "script".equalsIgnoreCase(entry.getValue())))
				return true;
		}
		return false;
	}

	WebResourceResponse intercept(WebResourceRequest request) {
		String scheme = request.getUrl().getScheme();
		if (("file".equalsIgnoreCase(scheme) && !settings.getAllowFileAccess())
				|| ("content".equalsIgnoreCase(scheme) && !settings.getAllowContentAccess())) {
			return denied();
		}
		ServiceWorkerClient current = client;
		WebResourceResponse response = current == null ? null : current.shouldInterceptRequest(request);
		if (response != null) return response;
		if (("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme)) && settings.getBlockNetworkLoads())
			return denied();
		return null;
	}

	private static WebResourceResponse denied() {
		return new WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden", null, null);
	}
}
