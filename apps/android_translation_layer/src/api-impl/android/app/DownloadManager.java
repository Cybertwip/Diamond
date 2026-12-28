package android.app;

import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.util.Slog;
import java.io.File;
import java.io.FileNotFoundException;
import android.net.ConnectivityManager;
import android.net.NetworkInfo;
import android.os.BatteryManager;
import android.os.PowerManager;
import java.nio.file.Files;
import java.nio.file.StandardOpenOption;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/* AOSP DownloadManager. AOSP hands the request to DownloadProvider (a system service with its own database and
 * notifications); ATL has no such service, so the downloads are made here: a bounded worker pool, the rows kept in
 * memory for this run, HTTP(S) with the request's headers. Left out: resuming, the retry/backoff of
 * DownloadThread, the Downloads UI and the download notification (setNotificationVisibility is kept only). */
public class DownloadManager {
	private static final String TAG = "DownloadManager";

	public static final String COLUMN_ID = "_id";
	public static final String COLUMN_TITLE = "title";
	public static final String COLUMN_DESCRIPTION = "description";
	public static final String COLUMN_URI = "uri";
	public static final String COLUMN_MEDIA_TYPE = "media_type";
	public static final String COLUMN_TOTAL_SIZE_BYTES = "total_size";
	public static final String COLUMN_LOCAL_URI = "local_uri";
	public static final String COLUMN_LOCAL_FILENAME = "local_filename";
	public static final String COLUMN_STATUS = "status";
	public static final String COLUMN_REASON = "reason";
	public static final String COLUMN_BYTES_DOWNLOADED_SO_FAR = "bytes_so_far";
	public static final String COLUMN_LAST_MODIFIED_TIMESTAMP = "last_modified_timestamp";
	public static final String COLUMN_MEDIAPROVIDER_URI = "mediaprovider_uri";

	public static final int STATUS_PENDING = 1 << 0;
	public static final int STATUS_RUNNING = 1 << 1;
	public static final int STATUS_PAUSED = 1 << 2;
	public static final int STATUS_SUCCESSFUL = 1 << 3;
	public static final int STATUS_FAILED = 1 << 4;

	public static final int ERROR_UNKNOWN = 1000;
	public static final int ERROR_FILE_ERROR = 1001;
	public static final int ERROR_UNHANDLED_HTTP_CODE = 1002;
	public static final int ERROR_HTTP_DATA_ERROR = 1004;
	public static final int ERROR_TOO_MANY_REDIRECTS = 1005;
	public static final int ERROR_INSUFFICIENT_SPACE = 1006;
	public static final int ERROR_DEVICE_NOT_FOUND = 1007;
	public static final int ERROR_CANNOT_RESUME = 1008;
	public static final int ERROR_FILE_ALREADY_EXISTS = 1009;

	public static final int PAUSED_WAITING_TO_RETRY = 1;
	public static final int PAUSED_WAITING_FOR_NETWORK = 2;
	public static final int PAUSED_QUEUED_FOR_WIFI = 3;
	public static final int PAUSED_UNKNOWN = 4;

	public static final String ACTION_DOWNLOAD_COMPLETE = "android.intent.action.DOWNLOAD_COMPLETE";
	public static final String ACTION_NOTIFICATION_CLICKED = "android.intent.action.DOWNLOAD_NOTIFICATION_CLICKED";
	public static final String ACTION_VIEW_DOWNLOADS = "android.intent.action.VIEW_DOWNLOADS";
	public static final String EXTRA_DOWNLOAD_ID = "extra_download_id";
	public static final String EXTRA_NOTIFICATION_CLICK_DOWNLOAD_IDS = "extra_click_download_ids";
	public static final String INTENT_EXTRAS_SORT_BY_SIZE = "android.app.DownloadManager.extra_sortBySize";

	public static final int NETWORK_MOBILE = 1 << 0;
	public static final int NETWORK_WIFI = 1 << 1;
	public static final int NETWORK_BLUETOOTH = 1 << 2;

	public static final int VISIBILITY_VISIBLE = 0;
	public static final int VISIBILITY_VISIBLE_NOTIFY_COMPLETED = 1;
	public static final int VISIBILITY_HIDDEN = 2;
	public static final int VISIBILITY_VISIBLE_NOTIFY_ONLY_COMPLETION = 3;

	public static class Request {
		public static final int NETWORK_MOBILE = DownloadManager.NETWORK_MOBILE;
		public static final int NETWORK_WIFI = DownloadManager.NETWORK_WIFI;
		public static final int NETWORK_BLUETOOTH = DownloadManager.NETWORK_BLUETOOTH;
		private int networks = ~0;
		private boolean roaming = true, metered = true, charging, idle;
		private final Uri mUri;
		private Uri mDestinationUri;
		private final List<Map.Entry<String, String>> mRequestHeaders = new ArrayList<>();
		private CharSequence mTitle;
		private CharSequence mDescription;
		private String mMimeType;
		private int mNotificationVisibility = VISIBILITY_VISIBLE;
		private boolean mIsVisibleInDownloadsUi = true;
		private boolean mScannable = false;

		public Request(Uri uri) {
			if (uri == null)
				throw new NullPointerException();
			String scheme = uri.getScheme();
			if (scheme == null || !(scheme.equals("http") || scheme.equals("https")))
				throw new IllegalArgumentException("Can only download HTTP/HTTPS URIs: " + uri);
			mUri = uri;
		}

		public Request setDestinationUri(Uri uri) {
			mDestinationUri = uri;
			return this;
		}

		public Request setDestinationInExternalFilesDir(Context context, String dirType, String subPath) {
			final File file = context.getExternalFilesDir(dirType);
			if (file == null)
				throw new IllegalStateException("Failed to get external storage files directory");
			else if (file.exists()) {
				if (!file.isDirectory())
					throw new IllegalStateException(file.getAbsolutePath() + " already exists and is not a directory");
			} else if (!file.mkdirs()) {
				throw new IllegalStateException("Unable to create directory: " + file.getAbsolutePath());
			}
			setDestinationFromBase(file, subPath);
			return this;
		}

		/* AOSP (target SDK Q and later) has the DownloadProvider create the directory; here it is made directly */
		public Request setDestinationInExternalPublicDir(String dirType, String subPath) {
			File file = Environment.getExternalStoragePublicDirectory(dirType);
			if (file == null)
				throw new IllegalStateException("Failed to get external storage public directory");
			if (file.exists()) {
				if (!file.isDirectory())
					throw new IllegalStateException(file.getAbsolutePath() + " already exists and is not a directory");
			} else if (!file.mkdirs()) {
				throw new IllegalStateException("Unable to create directory: " + file.getAbsolutePath());
			}
			setDestinationFromBase(file, subPath);
			return this;
		}

		private void setDestinationFromBase(File base, String subPath) {
			if (subPath == null)
				throw new NullPointerException("subPath cannot be null");
			mDestinationUri = Uri.withAppendedPath(Uri.fromFile(base), subPath);
		}

		/* AOSP: deprecated, ignored from Q on; only kept */
		@Deprecated
		public void allowScanningByMediaScanner() {
			mScannable = true;
		}

		public Request addRequestHeader(String header, String value) {
			if (header == null)
				throw new NullPointerException("header cannot be null");
			if (header.contains(":"))
				throw new IllegalArgumentException("header may not contain ':'");
			if (value == null)
				value = "";
			mRequestHeaders.add(new java.util.AbstractMap.SimpleImmutableEntry<String, String>(header, value));
			return this;
		}

		public Request setTitle(CharSequence title) {
			mTitle = title;
			return this;
		}

		public Request setDescription(CharSequence description) {
			mDescription = description;
			return this;
		}

		public Request setMimeType(String mimeType) {
			mMimeType = mimeType;
			return this;
		}

		public Request setAllowedNetworkTypes(int flags) { networks = flags; return this; }

		public Request setAllowedOverRoaming(boolean allowed) { roaming = allowed; return this; }

		public Request setAllowedOverMetered(boolean allow) { metered = allow; return this; }

		public Request setRequiresCharging(boolean requiresCharging) { charging = requiresCharging; return this; }

		public Request setRequiresDeviceIdle(boolean requiresDeviceIdle) { idle = requiresDeviceIdle; return this; }

		public Request setVisibleInDownloadsUi(boolean isVisible) {
			mIsVisibleInDownloadsUi = isVisible;
			return this;
		}

		public Request setNotificationVisibility(int visibility) {
			mNotificationVisibility = visibility;
			return this;
		}
	}

	// Snapshot the constraints before returning from enqueue. Callers can reuse a Request.
	static final class Constraints {
		final int networks;
		final boolean roaming, metered, charging, idle;

		Constraints(Request request) {
			networks = request.networks;
			roaming = request.roaming;
			metered = request.metered;
			charging = request.charging;
			idle = request.idle;
		}

		int reason(NetworkInfo link, boolean isMetered, boolean onCharger, boolean deviceIdle) {
			if ((charging && !onCharger) || (idle && !deviceIdle)) return PAUSED_UNKNOWN;
			if (link == null || !link.isConnected()) return PAUSED_WAITING_FOR_NETWORK;
			if (link.isRoaming() && !roaming) return PAUSED_WAITING_FOR_NETWORK;
			if (!metered && isMetered) return PAUSED_QUEUED_FOR_WIFI;
			if (networks == ~0) return 0;
			if (networks == NETWORK_WIFI && isMetered) return PAUSED_QUEUED_FOR_WIFI;
			int type;
			switch (link.getType()) {
			case ConnectivityManager.TYPE_MOBILE: type = NETWORK_MOBILE; break;
			case ConnectivityManager.TYPE_WIFI: type = NETWORK_WIFI; break;
			case ConnectivityManager.TYPE_BLUETOOTH: type = NETWORK_BLUETOOTH; break;
			default: type = 0;
			}
			if ((type & networks) != 0) return 0;
			return networks == NETWORK_WIFI ? PAUSED_QUEUED_FOR_WIFI : PAUSED_WAITING_FOR_NETWORK;
		}

		int currentReason(ConnectivityManager connectivity) {
			boolean onCharger = !charging || new BatteryManager().isCharging();
			// The dashboard leaves background tasks running while its display is off.
			boolean inactive = !idle || !new PowerManager().isInteractive();
			NetworkInfo info = connectivity.getActiveNetworkInfo();
			return reason(info, info != null && (!metered || networks == NETWORK_WIFI)
			    && connectivity.isActiveNetworkMetered(), onCharger, inactive);
		}
	}

	private static final class Workers {
		static final ScheduledThreadPoolExecutor pool = new ScheduledThreadPoolExecutor(3, task -> {
			Thread thread = new Thread(task, "DownloadManager");
			thread.setDaemon(true);
			return thread;
		});
		static {
			pool.setRemoveOnCancelPolicy(true);
			pool.setKeepAliveTime(30, TimeUnit.SECONDS);
			pool.allowCoreThreadTimeOut(true);
		}
	}

	public static class Query {
		public static final int ORDER_ASCENDING = 1;
		public static final int ORDER_DESCENDING = 2;

		private long[] mIds = null;
		private Integer mStatusFlags = null;
		private String mOrderByColumn = COLUMN_LAST_MODIFIED_TIMESTAMP;
		private int mOrderDirection = ORDER_DESCENDING;
		private boolean mOnlyIncludeVisibleInDownloadsUi = false;

		public Query setFilterById(long... ids) {
			mIds = ids;
			return this;
		}

		public Query setFilterByStatus(int flags) {
			mStatusFlags = flags;
			return this;
		}

		public Query setOnlyIncludeVisibleInDownloadsUi(boolean value) {
			mOnlyIncludeVisibleInDownloadsUi = value;
			return this;
		}

		public Query orderBy(String column, int direction) {
			if (direction != ORDER_ASCENDING && direction != ORDER_DESCENDING)
				throw new IllegalArgumentException("Invalid direction: " + direction);
			if (column.equals(COLUMN_LAST_MODIFIED_TIMESTAMP) || column.equals(COLUMN_TOTAL_SIZE_BYTES)) {
				mOrderByColumn = column;
				mOrderDirection = direction;
			} else {
				throw new IllegalArgumentException("Cannot order by " + column);
			}
			return this;
		}
	}

	/* a download of this run (AOSP: a row of the DownloadProvider's database) */
	private static final class Row {
		long id;
		Uri uri;
		String title;
		String description;
		String mimeType;
		int status = STATUS_PENDING;
		int reason;
		long totalBytes = -1;
		long bytesSoFar;
		long lastModified = System.currentTimeMillis();
		File file;
		boolean visibleInUi;
		volatile boolean canceled;
		ScheduledFuture<?> task;
	}

	private static final Map<Long, Row> sRows = new LinkedHashMap<>();
	private static long sNextId = 1;

	private final Context mContext;

	public DownloadManager() {
		this(null);
	}

	/** @hide */
	public DownloadManager(Context context) {
		mContext = context;
	}

	/* AOSP enqueue(): the id of the new download, whose result is announced with ACTION_DOWNLOAD_COMPLETE */
	public long enqueue(Request request) {
		final Row row = new Row();
		row.uri = request.mUri;
		row.title = request.mTitle != null ? request.mTitle.toString() : "";
		row.description = request.mDescription != null ? request.mDescription.toString() : "";
		row.mimeType = request.mMimeType;
		row.visibleInUi = request.mIsVisibleInDownloadsUi;
		final Uri destination = request.mDestinationUri;
		if (destination != null && "file".equals(destination.getScheme()))
			row.file = new File(destination.getPath());
		final List<Map.Entry<String, String>> headers = new ArrayList<>(request.mRequestHeaders);
		final Constraints conditions = new Constraints(request);
		Runnable start = new Runnable() {
			private int retrySeconds = 1;

			public void run() {
				if (row.canceled) return;
				int reason;
				try {
					ConnectivityManager link = mContext == null ? new ConnectivityManager()
					    : (ConnectivityManager)mContext.getSystemService(Context.CONNECTIVITY_SERVICE);
					reason = conditions.currentReason(link);
				} catch (RuntimeException e) {
					fail(row, ERROR_UNKNOWN);
					return;
				}
				synchronized (sRows) {
					if (row.canceled) return;
					row.reason = reason;
					row.lastModified = System.currentTimeMillis();
					if (reason != 0) {
						row.status = STATUS_PAUSED;
						row.task = Workers.pool.schedule(this, retrySeconds, TimeUnit.SECONDS);
						retrySeconds = Math.min(30, retrySeconds * 2);
						return;
					}
					row.status = STATUS_RUNNING;
				}
				download(row, headers);
			}
		};
		synchronized (sRows) {
			row.id = sNextId++;
			sRows.put(row.id, row);
			row.task = Workers.pool.schedule(start, 0, TimeUnit.MILLISECONDS);
		}
		return row.id;
	}

	private void download(Row row, List<Map.Entry<String, String>> headers) {
		File partial = null;
		HttpURLConnection conn = null;
		try {
			conn = (HttpURLConnection)new URL(row.uri.toString()).openConnection();
			conn.setConnectTimeout(30000);
			conn.setReadTimeout(60000);
			conn.setInstanceFollowRedirects(true);
			for (Map.Entry<String, String> h : headers)
				conn.addRequestProperty(h.getKey(), h.getValue());
			int code = conn.getResponseCode();
			if (code != 200) {
				fail(row, code >= 400 && code < 600 ? code : ERROR_UNHANDLED_HTTP_CODE);
				return;
			}
			if (row.mimeType == null) {
				String type = conn.getContentType();
				if (type != null)
					row.mimeType = type.split(";")[0].trim();
			}
			long length = conn.getContentLengthLong();
			synchronized (sRows) {
				row.totalBytes = length;
			}
			File dest = row.file;
			if (dest == null) {
				/* AOSP: no destination = the DownloadProvider's cache, named after the URL */
				File dir = new File(mContext != null ? mContext.getCacheDir() : new File(System.getProperty("java.io.tmpdir")), "DownloadManager");
				dir.mkdirs();
				String name = row.uri.getLastPathSegment();
				if (name != null) name = new File(name).getName();
				dest = new File(dir, (name != null && !name.isEmpty() ? name : "downloadfile") + "-" + row.id);
			} else if (dest.exists()) {
				fail(row, ERROR_FILE_ALREADY_EXISTS);
				return;
			} else if (dest.getParentFile() != null) {
				dest.getParentFile().mkdirs();
			}
			try (InputStream in = conn.getInputStream();
			     OutputStream out = Files.newOutputStream(dest.toPath(), StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE)) {
				partial = dest;
				byte[] buf = new byte[65536];
				int n;
				while ((n = in.read(buf)) != -1) {
					if (row.canceled)
						return;
					out.write(buf, 0, n);
					synchronized (sRows) {
						row.bytesSoFar += n;
						row.lastModified = System.currentTimeMillis();
					}
				}
			}
			synchronized (sRows) {
				if (row.canceled) return;
				if (row.totalBytes >= 0 && row.totalBytes != row.bytesSoFar)
					throw new IOException("Incomplete download");
				row.file = dest;
				if (row.totalBytes < 0)
					row.totalBytes = row.bytesSoFar;
				row.status = STATUS_SUCCESSFUL;
				row.lastModified = System.currentTimeMillis();
			}
			partial = null;
			complete(row);
		} catch (java.nio.file.FileAlreadyExistsException e) {
			fail(row, ERROR_FILE_ALREADY_EXISTS);
		} catch (java.io.FileNotFoundException e) {
			Slog.w(TAG, "download " + row.id + " failed", e);
			fail(row, ERROR_FILE_ERROR);
		} catch (IOException e) {
			Slog.w(TAG, "download " + row.id + " failed", e);
			fail(row, ERROR_HTTP_DATA_ERROR);
		} catch (RuntimeException e) {
			Slog.w(TAG, "download " + row.id + " failed", e);
			fail(row, ERROR_UNKNOWN);
		} finally {
			if (conn != null) conn.disconnect();
			if (partial != null)
				partial.delete();
		}
	}

	private void fail(Row row, int reason) {
		synchronized (sRows) {
			row.status = STATUS_FAILED;
			row.reason = reason;
			row.lastModified = System.currentTimeMillis();
		}
		complete(row);
	}

	/* AOSP DownloadNotifier/DownloadReceiver: a finished download, successful or not, is announced to the
	 * app that enqueued it */
	private void complete(Row row) {
		if (mContext == null || row.canceled)
			return;
		Intent intent = new Intent(ACTION_DOWNLOAD_COMPLETE);
		intent.putExtra(EXTRA_DOWNLOAD_ID, row.id);
		intent.setPackage(mContext.getPackageName());
		mContext.sendBroadcast(intent);
	}

	public Cursor query(Query query) {
		final String[] columns = {COLUMN_ID, COLUMN_LOCAL_FILENAME, COLUMN_MEDIAPROVIDER_URI, COLUMN_TITLE, COLUMN_DESCRIPTION, COLUMN_URI, COLUMN_STATUS, COLUMN_MEDIA_TYPE, COLUMN_TOTAL_SIZE_BYTES, COLUMN_LAST_MODIFIED_TIMESTAMP, COLUMN_BYTES_DOWNLOADED_SO_FAR, COLUMN_LOCAL_URI, COLUMN_REASON};
		List<Row> matches = new ArrayList<>();
		synchronized (sRows) {
			for (Row r : sRows.values()) {
				if (query.mIds != null) {
					boolean found = false;
					for (long id : query.mIds)
						found |= id == r.id;
					if (!found)
						continue;
				}
				if (query.mStatusFlags != null && (query.mStatusFlags & r.status) == 0)
					continue;
				if (query.mOnlyIncludeVisibleInDownloadsUi && !r.visibleInUi)
					continue;
				matches.add(r);
			}
			final boolean bySize = query.mOrderByColumn.equals(COLUMN_TOTAL_SIZE_BYTES);
			final int dir = query.mOrderDirection == Query.ORDER_ASCENDING ? 1 : -1;
			Collections.sort(matches, new Comparator<Row>() {
				@Override
				public int compare(Row a, Row b) {
					return dir * Long.compare(bySize ? a.totalBytes : a.lastModified, bySize ? b.totalBytes : b.lastModified);
				}
			});
			MatrixCursor cursor = new MatrixCursor(columns);
			for (Row r : matches) {
				boolean done = r.status == STATUS_SUCCESSFUL;
				cursor.addRow(new Object[] {r.id, done && r.file != null ? r.file.getAbsolutePath() : null, null, r.title, r.description, r.uri.toString(), r.status, r.mimeType, r.totalBytes, r.lastModified, r.bytesSoFar, done && r.file != null ? Uri.fromFile(r.file).toString() : null, r.reason});
			}
			return cursor;
		}
	}

	/* AOSP: the download is marked deleted and its file removed */
	public int remove(long... ids) {
		if (ids == null || ids.length == 0)
			throw new IllegalArgumentException("input param 'ids' can't be null");
		int count = 0;
		synchronized (sRows) {
			for (long id : ids) {
				Row r = sRows.remove(id);
				if (r == null)
					continue;
				r.canceled = true;
				if (r.task != null) r.task.cancel(false);
				if (r.status == STATUS_SUCCESSFUL && r.file != null)
					r.file.delete();
				count++;
			}
		}
		return count;
	}

	/* AOSP returns a content://downloads URI of the DownloadProvider for a successful download; ATL has no such
	 * provider, the file's own Uri takes its place */
	public Uri getUriForDownloadedFile(long id) {
		synchronized (sRows) {
			Row r = sRows.get(id);
			if (r != null && r.status == STATUS_SUCCESSFUL && r.file != null)
				return Uri.fromFile(r.file);
		}
		return null;
	}

	public String getMimeTypeForDownloadedFile(long id) {
		synchronized (sRows) {
			Row r = sRows.get(id);
			return r != null && r.status == STATUS_SUCCESSFUL ? r.mimeType : null;
		}
	}

	public ParcelFileDescriptor openDownloadedFile(long id) throws FileNotFoundException {
		synchronized (sRows) {
			Row r = sRows.get(id);
			if (r == null || r.status != STATUS_SUCCESSFUL || r.file == null)
				throw new FileNotFoundException("Download " + id + " does not exist or is not complete");
			return ParcelFileDescriptor.open(r.file, ParcelFileDescriptor.MODE_READ_ONLY);
		}
	}

	private static void validateArgumentIsNonEmpty(String paramName, String val) {
		if (android.text.TextUtils.isEmpty(val))
			throw new IllegalArgumentException(paramName + " can't be null");
	}

	/* AOSP: a finished file is registered as a completed download of its own */
	public long addCompletedDownload(String title, String description, boolean isMediaScannerScannable, String mimeType, String path, long length, boolean showNotification) {
		return addCompletedDownload(title, description, isMediaScannerScannable, mimeType, path, length, showNotification, false, null, null);
	}

	public long addCompletedDownload(String title, String description, boolean isMediaScannerScannable, String mimeType, String path, long length, boolean showNotification, Uri uri, Uri referer) {
		return addCompletedDownload(title, description, isMediaScannerScannable, mimeType, path, length, showNotification, false, uri, referer);
	}

	@Deprecated
	public long addCompletedDownload(String title, String description, boolean isMediaScannerScannable, String mimeType, String path, long length, boolean showNotification, boolean allowWrite) {
		return addCompletedDownload(title, description, isMediaScannerScannable, mimeType, path, length, showNotification, allowWrite, null, null);
	}

	/* AOSP: the referer becomes a request header of the entry, which ATL's rows do not keep; the download has no
	 * source Uri unless one is given, and allowWrite only sets the file's permissions */
	@Deprecated
	public long addCompletedDownload(String title, String description, boolean isMediaScannerScannable, String mimeType, String path, long length, boolean showNotification, boolean allowWrite, Uri uri, Uri referer) {
		validateArgumentIsNonEmpty("title", title);
		validateArgumentIsNonEmpty("description", description);
		validateArgumentIsNonEmpty("path", path);
		validateArgumentIsNonEmpty("mimeType", mimeType);
		if (length < 0)
			throw new IllegalArgumentException(" invalid value for param: totalBytes");
		if (path == null || !new File(path).isAbsolute())
			throw new IllegalArgumentException("Not a valid path: " + path);
		Row row = new Row();
		row.uri = uri != null ? uri : Uri.fromFile(new File(path));
		row.title = title;
		row.description = description;
		row.mimeType = mimeType;
		row.file = new File(path);
		row.status = STATUS_SUCCESSFUL;
		row.totalBytes = row.bytesSoFar = length;
		row.visibleInUi = true;
		synchronized (sRows) {
			row.id = sNextId++;
			sRows.put(row.id, row);
		}
		return row.id;
	}

	public static Long getMaxBytesOverMobile(Context context) {
		long limit = android.provider.Settings.Global.getLong(context.getContentResolver(),
		    "download_manager_max_bytes_over_mobile", -1L);
		return limit < 0 ? null : limit;
	}
}
