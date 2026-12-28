// SPDX-License-Identifier: GPL-3.0-only
package android.net.http;

import android.net.Network;
import java.io.File;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.CacheRequest;
import java.net.CacheResponse;
import java.net.HttpURLConnection;
import java.net.NoRouteToHostException;
import java.net.ResponseCache;
import java.net.URI;
import java.net.URL;
import java.net.URLConnection;
import java.net.URLStreamHandlerFactory;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import junit.framework.TestCase;

/** No network access. Exercise ART's real disk cache and URL handlers. */
public class HttpResponseCacheTest extends TestCase {
	private File root;
	private ResponseCache previous;
	private static final URI URI_ONE = URI.create("http://example.invalid/document");

	@Override protected void setUp() throws Exception {
		previous = ResponseCache.getDefault();
		ResponseCache.setDefault(null);
		root = File.createTempFile("atl-http", ".test");
		assertTrue(root.delete());
		assertTrue(root.mkdir());
	}

	@Override protected void tearDown() throws Exception {
		try {
			HttpResponseCache cache = HttpResponseCache.getInstalled();
			if (cache != null) cache.delete();
			new File(root, "android-http-cache").delete();
			root.delete();
		} finally {
			ResponseCache.setDefault(previous);
		}
	}

	private HttpURLConnection response() throws Exception {
		return new HttpURLConnection(URI_ONE.toURL()) {
			@Override public void connect() {}
			@Override public void disconnect() {}
			@Override public boolean usingProxy() { return false; }
			@Override public Map<String,List<String>> getHeaderFields() {
				return Collections.singletonMap("Cache-Control", Collections.singletonList("max-age=3600"));
			}
			@Override public String getHeaderField(String key) {
				return key == null ? "HTTP/1.1 200 OK" : super.getHeaderField(key);
			}
		};
	}

	private void checkBody(HttpResponseCache cache) throws Exception {
		CacheResponse result = cache.get(URI_ONE, "GET", Collections.emptyMap());
		assertNotNull(result);
		try (InputStream input = result.getBody()) {
			assertEquals(21, input.read());
			assertEquals(22, input.read());
			assertEquals(-1, input.read());
		}
	}

	public void testPersistenceCountersAndDelete() throws Exception {
		HttpResponseCache cache = HttpResponseCache.install(root, 65536);
		assertSame(cache, HttpResponseCache.install(root, 65536));
		assertSame(cache, ResponseCache.getDefault());
		assertNull(cache.get(URI_ONE, "GET", Collections.emptyMap()));
		CacheRequest write = cache.put(URI_ONE, response());
		assertNotNull(write);
		try (OutputStream output = write.getBody()) {
			output.write(new byte[] {21, 22});
		}
		cache.flush();
		assertTrue(cache.size() > 0);
		checkBody(cache);
		assertEquals(1, cache.getHitCount());
		assertEquals(1, cache.getNetworkCount());
		assertEquals(2, cache.getRequestCount());
		cache.close();
		assertNull(HttpResponseCache.getInstalled());
		cache = HttpResponseCache.install(root, 65536);
		checkBody(cache);
		cache.delete();
		assertNull(HttpResponseCache.getInstalled());
		assertNull(HttpResponseCache.install(root, 65536).get(URI_ONE, "GET", Collections.emptyMap()));
	}

	public void testAbortedWriteAndResize() throws Exception {
		HttpResponseCache cache = HttpResponseCache.install(root, 65536);
		CacheRequest request = cache.put(URI_ONE, response());
		assertNotNull(request);
		request.getBody().write(10);
		request.abort();
		assertNull(cache.get(URI_ONE, "GET", Collections.emptyMap()));
		HttpResponseCache replacement = HttpResponseCache.install(root, 32768);
		assertNotSame(cache, replacement);
		assertEquals(32768L, replacement.maxSize());
		cache.close();
		assertSame(replacement, HttpResponseCache.getInstalled());
		try {
			HttpResponseCache.install(root, 0);
			fail();
		} catch (IllegalArgumentException expected) {}
		assertSame(replacement, HttpResponseCache.getInstalled());
	}

	public void testEngineNetworkBindingAndPlatformHandlers() throws Exception {
		HttpEngine engine = new HttpUrlConnectionEngine("ATL-test", false);
		try {
			URLStreamHandlerFactory factory = engine.createUrlStreamHandlerFactory();
			assertNull(factory.createURLStreamHandler("file"));
			assertNotNull(factory.createURLStreamHandler("https"));
			URL url = new URL(null, URI_ONE.toString(), factory.createURLStreamHandler("http"));
			assertEquals(80, url.getDefaultPort());
			URLConnection c = url.openConnection();
			assertFalse(c.getUseCaches());
			assertEquals("ATL-test", c.getRequestProperty("User-Agent"));
			engine.bindToNetwork(new Network(207));
			try { url.openConnection(); fail(); } catch (NoRouteToHostException expected) {}
			try { engine.openConnection(URI_ONE.toURL()); fail(); } catch (NoRouteToHostException expected) {}
			engine.bindToNetwork(null);
			assertNotNull(engine.openConnection(URI_ONE.toURL()));
		} finally {
			engine.shutdown();
		}
	}
}
