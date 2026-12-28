// SPDX-License-Identifier: GPL-3.0-only
package android.net.http;

import java.io.Closeable;
import java.io.File;
import java.io.IOException;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.net.CacheRequest;
import java.net.CacheResponse;
import java.net.ResponseCache;
import java.net.URI;
import java.net.URLConnection;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.atomic.AtomicInteger;

/** Use the disk LRU, cache validation and HTTPS metadata of the same
 * Android OkHttp library that backs the runtime's HttpURLConnection. */
public final class HttpResponseCache extends ResponseCache implements Closeable {
	private final File directory;
	private final long maxSize;
	private final ResponseCache delegate;
	private final AtomicInteger requests = new AtomicInteger();
	private final AtomicInteger hits = new AtomicInteger();
	private volatile boolean closed;

	private HttpResponseCache(File directory, long maxSize) throws IOException {
		this.directory = directory;
		this.maxSize = maxSize;
		// ART installs okhttp-hostdex.jar at runtime. It is separate from
		// core-all_classes.jar, the boot class path used to compile ATL.
		try {
			// JavaApiConverter expects the client's Internal bridge before
			// the first direct get/put, even before a URL has been opened.
			Class.forName("com.android.okhttp.OkHttpClient", true, null);
			Class<?> type = Class.forName("com.android.okhttp.AndroidShimResponseCache", true, null);
			Method create = type.getMethod("create", File.class, long.class);
			delegate = (ResponseCache)invoke(create, null, directory, maxSize);
		} catch (ReflectiveOperationException e) {
			throw new IOException(e);
		}
	}

	private static Object invoke(Method method, Object receiver, Object... args) throws IOException {
		try {
			return method.invoke(receiver, args);
		} catch (InvocationTargetException e) {
			Throwable cause = e.getCause();
			if (cause instanceof IOException) throw (IOException)cause;
			if (cause instanceof RuntimeException) throw (RuntimeException)cause;
			if (cause instanceof Error) throw (Error)cause;
			throw new IOException(cause);
		} catch (IllegalAccessException e) {
			throw new IOException(e);
		}
	}

	private Object call(String method) throws IOException {
		try {
			return invoke(delegate.getClass().getMethod(method), delegate);
		} catch (NoSuchMethodException e) {
			throw new IOException(e);
		}
	}

	public static HttpResponseCache getInstalled() {
		ResponseCache cache = ResponseCache.getDefault();
		return cache instanceof HttpResponseCache ? (HttpResponseCache)cache : null;
	}

	public static synchronized HttpResponseCache install(File directory, long maxSize) throws IOException {
		if (maxSize <= 0) throw new IllegalArgumentException(Long.toString(maxSize));
		File path = Objects.requireNonNull(directory).getCanonicalFile();
		if (!path.isDirectory() && !path.mkdirs() && !path.isDirectory())
			throw new IOException(path.toString());
		HttpResponseCache current = getInstalled();
		if (current != null) {
			if (!current.closed && current.directory.getParentFile().equals(path) && current.maxSize == maxSize)
				return current;
			current.close();
		}
		// Keep the delegate's delete operation confined to files it owns.
		File storage = new File(path, "android-http-cache");
		if (java.nio.file.Files.isSymbolicLink(storage.toPath()))
			throw new IOException(storage.toString());
		HttpResponseCache cache = new HttpResponseCache(storage, maxSize);
		ResponseCache.setDefault(cache);
		return cache;
	}

	@Override
	public CacheResponse get(URI uri, String requestMethod, Map<String, List<String>> requestHeaders) throws IOException {
		if (closed) return null;
		requests.incrementAndGet();
		CacheResponse result = delegate.get(uri, requestMethod, requestHeaders);
		if (result != null) hits.incrementAndGet();
		return result;
	}

	@Override
	public CacheRequest put(URI uri, URLConnection connection) throws IOException {
		if (closed) return null;
		return delegate.put(uri, connection);
	}

	public long size() {
		try {
			return (Long)call("size");
		} catch (IOException e) {
			return -1;
		}
	}

	public long maxSize() {
		return maxSize;
	}

	public void flush() {
		if (closed) return;
		try {
			call("flush");
		} catch (IOException ignored) {
			// The API exposes best effort flushing without checked exceptions.
		}
	}

	// The generic ResponseCache adapter does not call OkHttp's internal
	// statistics hooks. Count local responses and misses at our boundary.
	public int getNetworkCount() {
		int local = hits.get();
		return requests.get() - local;
	}

	public int getHitCount() {
		return hits.get();
	}

	public int getRequestCount() {
		return requests.get();
	}

	@Override
	public void close() throws IOException {
		synchronized (HttpResponseCache.class) {
			if (getInstalled() == this) ResponseCache.setDefault(null);
			if (closed) return;
			closed = true;
			call("close");
		}
	}

	public void delete() throws IOException {
		synchronized (HttpResponseCache.class) {
			HttpResponseCache current = getInstalled();
			if (current != null && current != this && current.directory.equals(directory))
				throw new IOException(directory.toString());
			if (current == this) ResponseCache.setDefault(null);
			closed = true;
			call("delete");
		}
	}
}
