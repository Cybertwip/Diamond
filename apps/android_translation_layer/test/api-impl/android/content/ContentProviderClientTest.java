// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.atl.ATLProvider;
import android.content.res.AssetFileDescriptor;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.OperationCanceledException;
import android.os.ParcelFileDescriptor;
import java.io.FileNotFoundException;
import junit.framework.TestCase;

public class ContentProviderClientTest extends TestCase {
	private static final Uri ITEM = Uri.parse("content://tests.client/item/2");
	private static final Uri STABLE = Uri.parse("content://tests.client/id/abc");
	private final ContentResolver resolver = new ContentResolver(null);
	private final CancellationSignal signal = new CancellationSignal();
	private final Bundle options = new Bundle();
	private final Provider provider = new Provider();
	private ATLProvider previous;
	private ContentProviderClient client;

	private static final class Provider extends ContentProvider {
		Bundle arguments;
		CancellationSignal cancellation;
		String type, authority;
		int calls;
		@Override public boolean onCreate() { return true; }
		@Override public Cursor query(Uri u, String[] p, String s, String[] args, String order) {
			throw new UnsupportedOperationException("Bundle queries only");
		}
		@Override public Cursor query(Uri u, String[] p, Bundle args, CancellationSignal signal) {
			calls++;
			arguments = args;
			cancellation = signal;
			return null;
		}
		@Override public Uri insert(Uri u, ContentValues v) { throw new UnsupportedOperationException(); }
		@Override public int update(Uri u, ContentValues v, String s, String[] args) { throw new UnsupportedOperationException(); }
		@Override public int delete(Uri u, String s, String[] args) { throw new UnsupportedOperationException(); }
		@Override public String getType(Uri u) { return "text/plain"; }
		@Override public Uri canonicalize(Uri uri) { return ITEM.equals(uri) ? STABLE : null; }
		@Override public Uri uncanonicalize(Uri uri) { return STABLE.equals(uri) ? ITEM : null; }
		@Override public String[] getStreamTypes(Uri u, String filter) {
			return ITEM.equals(u) && "image/*".equals(filter) ? new String[]{"image/png"} : null;
		}
		@Override public Bundle call(String authority, String method, String arg, Bundle extras) {
			this.authority = authority;
			return extras;
		}
		@Override public boolean refresh(Uri uri, Bundle extras, CancellationSignal signal) {
			calls++;
			cancellation = signal;
			return ITEM.equals(uri) && extras != null;
		}
		@Override public AssetFileDescriptor openTypedAssetFile(Uri u, String mime, Bundle opts, CancellationSignal signal)
				throws FileNotFoundException {
			calls++;
			type = mime;
			arguments = opts;
			cancellation = signal;
			if ("image/*".equals(mime) && ITEM.equals(u)) return null;
			return super.openTypedAssetFile(u, mime, opts, signal);
		}
		@Override public ParcelFileDescriptor openFile(Uri u, String mode, CancellationSignal signal) {
			calls++;
			cancellation = signal;
			return null;
		}
		@Override public AssetFileDescriptor openAssetFile(Uri u, String mode, CancellationSignal signal) {
			calls++;
			cancellation = signal;
			return null;
		}
	}

	@Override protected void setUp() {
		synchronized (ContentProvider.atl_providers) {
			previous = ContentProvider.atl_providers.put(ITEM.getAuthority(), new ATLProvider(provider));
		}
		client = resolver.acquireContentProviderClient(ITEM);
	}

	@Override protected void tearDown() {
		client.close();
		synchronized (ContentProvider.atl_providers) {
			if (previous == null) ContentProvider.atl_providers.remove(ITEM.getAuthority());
			else ContentProvider.atl_providers.put(ITEM.getAuthority(), previous);
		}
	}

	public void testProviderMetadataAndRefresh() throws Exception {
		assertEquals(STABLE, client.canonicalize(ITEM));
		assertEquals(ITEM, client.uncanonicalize(STABLE));
		assertNull(client.canonicalize(STABLE));
		assertEquals("image/png", client.getStreamTypes(ITEM, "image/*")[0]);
		assertNull(client.getStreamTypes(ITEM, "audio/*"));
		assertTrue(client.refresh(ITEM, options, signal));
		assertSame(signal, provider.cancellation);
		assertFalse(client.refresh(ITEM, null, null));
		assertSame(options, client.call("echo", null, options));
		assertEquals(ITEM.getAuthority(), provider.authority);
	}

	public void testLegacyQueryReachesBundleProvider() throws Exception {
		client.query(ITEM, null, "id=?", new String[]{"2"}, "name DESC", signal);
		assertSame(signal, provider.cancellation);
		assertEquals("id=?", provider.arguments.getString(ContentResolver.QUERY_ARG_SQL_SELECTION));
		assertEquals("2", provider.arguments.getStringArray(ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS)[0]);
		assertEquals("name DESC", provider.arguments.getString(ContentResolver.QUERY_ARG_SQL_SORT_ORDER));
		client.query(ITEM, null, null, null, null);
		assertNull(provider.arguments);
	}

	public void testTypedAssets() throws Exception {
		resolver.openTypedAssetFileDescriptor(ITEM, "image/*", options, signal);
		assertEquals("image/*", provider.type);
		assertSame(options, provider.arguments);
		assertSame(signal, provider.cancellation);
		client.openTypedAssetFileDescriptor(ITEM, "image/*", null);
		assertNull(provider.arguments);
		assertNull(provider.cancellation);
		assertEquals(2, provider.calls);
		try {
			resolver.openTypedAssetFileDescriptor(ITEM, "audio/*", null);
			fail("Unsupported MIME type accepted");
		} catch (FileNotFoundException expected) {}
	}

	private interface Request { void run() throws Exception; }
	private void canceled(Request request) throws Exception {
		try {
			request.run();
			fail("Canceled request dispatched");
		} catch (OperationCanceledException expected) {}
	}

	public void testCancellationBeforeDispatch() throws Exception {
		signal.cancel();
		canceled(() -> client.refresh(ITEM, options, signal));
		canceled(() -> client.query(ITEM, null, options, signal));
		canceled(() -> client.openFile(ITEM, "r", signal));
		canceled(() -> client.openAssetFile(ITEM, "r", signal));
		canceled(() -> client.openTypedAssetFileDescriptor(ITEM, "image/*", options, signal));
		canceled(() -> resolver.openTypedAssetFileDescriptor(ITEM, "image/*", options, signal));
		canceled(() -> resolver.openFileDescriptor(ITEM, "r", signal));
		canceled(() -> resolver.openAssetFileDescriptor(ITEM, "r", signal));
		canceled(() -> resolver.query(ITEM, null, options, signal));
		assertEquals(0, provider.calls);
	}

	public void testFileSignalsAndIndependentRelease() throws Exception {
		resolver.openFileDescriptor(ITEM, "r", signal);
		assertSame(signal, provider.cancellation);
		client.openAssetFile(ITEM, "r");
		assertNull(provider.cancellation);
		resolver.openAssetFileDescriptor(ITEM, "r", signal);
		assertSame(signal, provider.cancellation);
		try (ContentProviderClient other = resolver.acquireUnstableContentProviderClient(ITEM)) {
			assertTrue(client.release());
			assertFalse(client.release());
			assertNull(client.getLocalContentProvider());
			try {
				client.getType(ITEM);
				fail("Closed client still usable");
			} catch (IllegalStateException expected) {}
			assertEquals("text/plain", other.getType(ITEM));
		}
	}
}
