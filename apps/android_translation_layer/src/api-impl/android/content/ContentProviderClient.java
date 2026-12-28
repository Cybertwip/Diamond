package android.content;

import android.content.res.AssetFileDescriptor;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.ParcelFileDescriptor;
import android.os.RemoteException;
import java.io.FileNotFoundException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.Objects;
import java.util.concurrent.atomic.AtomicReference;

public class ContentProviderClient implements AutoCloseable {
	private final AtomicReference<ContentProvider> contentProvider;
	private final String mAuthority;

	ContentProviderClient(ContentProvider contentProvider, String authority) {
		this.contentProvider = new AtomicReference<>(Objects.requireNonNull(contentProvider));
		this.mAuthority = authority;
	}

	public ContentProvider getLocalContentProvider() {
		ContentProvider local = contentProvider.get();
		return local != null && local.ownedByCaller() ? local : null;
	}

	ContentProvider provider() {
		ContentProvider provider = contentProvider.get();
		if (provider == null)
			throw new IllegalStateException("ContentProviderClient is closed");
		return provider;
	}

	public Cursor query(Uri url, String[] projection, String selection, String[] selectionArgs, String sortOrder) throws RemoteException {
		return query(url, projection, selection, selectionArgs, sortOrder, null);
	}

	public Cursor query(Uri url, String[] projection, String selection, String[] selectionArgs, String sortOrder, CancellationSignal cancellationSignal) throws RemoteException {
		return query(url, projection, ContentResolver.createSqlQueryBundle(selection, selectionArgs, sortOrder), cancellationSignal);
	}

	public Cursor query(Uri uri, String[] projection, Bundle queryArgs, CancellationSignal cancellationSignal) throws RemoteException {
		Objects.requireNonNull(uri, "url");
		if (cancellationSignal != null)
			cancellationSignal.throwIfCanceled();
		ContentProvider provider = provider();
		return provider.query(provider.checkedUri(uri, false), projection, queryArgs, cancellationSignal);
	}

	public Bundle call(String method, String arg, Bundle extras) throws RemoteException {
		return call(mAuthority, method, arg, extras);
	}

	public Bundle call(String authority, String method, String arg, Bundle extras) throws RemoteException {
		ContentProvider provider = provider();
		return provider.call(provider.checkedAuthority(authority), method, arg, extras);
	}

	public String getType(Uri url) throws RemoteException {
		ContentProvider provider = provider();
		return provider.getType(provider.checkedUri(Objects.requireNonNull(url, "url"), false));
	}

	public String[] getStreamTypes(Uri url, String mimeTypeFilter) throws RemoteException {
		ContentProvider provider = provider();
		return provider.getStreamTypes(provider.checkedUri(Objects.requireNonNull(url, "url"), false), Objects.requireNonNull(mimeTypeFilter, "mimeTypeFilter"));
	}

	public Uri canonicalize(Uri url) throws RemoteException {
		ContentProvider provider = provider();
		return provider.canonicalize(provider.checkedUri(Objects.requireNonNull(url, "url"), false));
	}

	public Uri uncanonicalize(Uri url) throws RemoteException {
		ContentProvider provider = provider();
		return provider.uncanonicalize(provider.checkedUri(Objects.requireNonNull(url, "url"), false));
	}

	public boolean refresh(Uri url, Bundle extras, CancellationSignal signal) throws RemoteException {
		Objects.requireNonNull(url, "url");
		if (signal != null)
			signal.throwIfCanceled();
		ContentProvider provider = provider();
		return provider.refresh(provider.checkedUri(url, false), extras, signal);
	}

	/* AOSP ContentProviderClient: insert/update/delete use the provider's Bundle forms (as
	 * ContentResolver does), bulkInsert and applyBatch go straight to the provider */
	public Uri insert(Uri url, ContentValues initialValues) throws RemoteException {
		return insert(url, initialValues, null);
	}

	public Uri insert(Uri url, ContentValues initialValues, Bundle extras) throws RemoteException {
		Objects.requireNonNull(url, "url");
		ContentProvider provider = provider();
		return provider.insert(provider.checkedUri(url, true), initialValues, extras);
	}

	public int bulkInsert(Uri url, ContentValues[] initialValues) throws RemoteException {
		Objects.requireNonNull(url, "url");
		Objects.requireNonNull(initialValues, "initialValues");
		ContentProvider provider = provider();
		return provider.bulkInsert(provider.checkedUri(url, true), initialValues);
	}

	public int delete(Uri url, String selection, String[] selectionArgs) throws RemoteException {
		return delete(url, ContentResolver.createSqlQueryBundle(selection, selectionArgs));
	}

	public int delete(Uri url, Bundle extras) throws RemoteException {
		Objects.requireNonNull(url, "url");
		ContentProvider provider = provider();
		return provider.delete(provider.checkedUri(url, true), extras);
	}

	public int update(Uri url, ContentValues values, String selection, String[] selectionArgs) throws RemoteException {
		return update(url, values, ContentResolver.createSqlQueryBundle(selection, selectionArgs));
	}

	public int update(Uri url, ContentValues values, Bundle extras) throws RemoteException {
		Objects.requireNonNull(url, "url");
		ContentProvider provider = provider();
		return provider.update(provider.checkedUri(url, true), values, extras);
	}

	public ContentProviderResult[] applyBatch(ArrayList<ContentProviderOperation> operations) throws RemoteException, OperationApplicationException {
		return applyBatch(mAuthority, operations);
	}

	public ContentProviderResult[] applyBatch(String authority, ArrayList<ContentProviderOperation> operations) throws RemoteException, OperationApplicationException {
		Objects.requireNonNull(operations, "operations");
		ContentProvider provider = provider();
		return provider.applyBatch(provider.checkedAuthority(authority), provider.checkedOperations(operations));
	}

	public ParcelFileDescriptor openFile(Uri url, String mode) throws RemoteException, FileNotFoundException {
		return openFile(url, mode, null);
	}

	public AssetFileDescriptor openAssetFile(Uri url, String mode) throws RemoteException, FileNotFoundException {
		return openAssetFile(url, mode, null);
	}

	public ParcelFileDescriptor openFile(Uri url, String mode, CancellationSignal signal) throws RemoteException, FileNotFoundException {
		Objects.requireNonNull(url, "url");
		Objects.requireNonNull(mode, "mode");
		if (signal != null)
			signal.throwIfCanceled();
		ContentProvider provider = provider();
		return provider.openFile(provider.checkedUri(url, mode.indexOf('w') >= 0), mode, signal);
	}

	public AssetFileDescriptor openAssetFile(Uri url, String mode, CancellationSignal signal) throws RemoteException, FileNotFoundException {
		Objects.requireNonNull(url, "url");
		Objects.requireNonNull(mode, "mode");
		if (signal != null)
			signal.throwIfCanceled();
		ContentProvider provider = provider();
		return provider.openAssetFile(provider.checkedUri(url, mode.indexOf('w') >= 0), mode, signal);
	}

	public AssetFileDescriptor openTypedAssetFileDescriptor(Uri uri, String mimeType, Bundle opts) throws RemoteException, FileNotFoundException {
		return openTypedAssetFileDescriptor(uri, mimeType, opts, null);
	}

	public AssetFileDescriptor openTypedAssetFileDescriptor(Uri uri, String mimeType, Bundle opts, CancellationSignal signal) throws RemoteException, FileNotFoundException {
		Objects.requireNonNull(uri, "uri");
		Objects.requireNonNull(mimeType, "mimeType");
		if (signal != null)
			signal.throwIfCanceled();
		ContentProvider provider = provider();
		return provider.openTypedAssetFile(provider.checkedUri(uri, false), mimeType, opts, signal);
	}

	public InputStream openInputStream(Uri url) throws FileNotFoundException, RemoteException {
		ParcelFileDescriptor fd = openFile(url, "r");
		return fd != null ? new ParcelFileDescriptor.AutoCloseInputStream(fd) : null;
	}

	public OutputStream openOutputStream(Uri url) throws FileNotFoundException, RemoteException {
		ParcelFileDescriptor fd = openFile(url, "w");
		return fd != null ? new ParcelFileDescriptor.AutoCloseOutputStream(fd) : null;
	}

	public boolean release() {
		// The registry owns the provider. Releasing this handle leaves other clients intact.
		return contentProvider.getAndSet(null) != null;
	}

	@Override
	public void close() {
		release();
	}
}
