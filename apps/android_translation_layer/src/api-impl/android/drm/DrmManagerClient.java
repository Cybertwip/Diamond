package android.drm;

import android.annotation.NonNull;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.Message;
import android.util.Log;

import java.io.IOException;
import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Collection;
import java.util.HashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/* The retired DRM framework has no registered engines on this host. Validate
 * requests and deliver the corresponding failure callbacks on the client's
 * event looper. Never grant rights or create a conversion session locally. */
@Deprecated
public class DrmManagerClient implements AutoCloseable {
	/** Indicates that a request was successful or that no error occurred. */
	public static final int ERROR_NONE = 0;
	/** Indicates that an error occurred and the reason is not known. */
	public static final int ERROR_UNKNOWN = -2000;

	/** @hide */
	public static final int INVALID_SESSION = -1;

	HandlerThread mInfoThread;
	HandlerThread mEventThread;
	private static final String TAG = "DrmManagerClient";

	private final AtomicBoolean mClosed = new AtomicBoolean();

	/** Interface definition for a callback that receives status messages and warnings during registration and
	 * rights acquisition. */
	public interface OnInfoListener {
		public void onInfo(DrmManagerClient client, DrmInfoEvent event);
	}

	/** Interface definition for a callback that receives information about DRM processing events. */
	public interface OnEventListener {
		public void onEvent(DrmManagerClient client, DrmEvent event);
	}

	/** Interface definition for a callback that receives information about DRM framework errors. */
	public interface OnErrorListener {
		public void onError(DrmManagerClient client, DrmErrorEvent event);
	}

	private static final int ACTION_REMOVE_ALL_RIGHTS = 1001;
	private static final int ACTION_PROCESS_DRM_INFO = 1002;

	private static final AtomicInteger nextId = new AtomicInteger();
	private final int mUniqueId = nextId.incrementAndGet();

	private void checkOpen() {
		if (mClosed.get()) throw new IllegalStateException();
	}
	private volatile InfoHandler mInfoHandler;
	private volatile EventHandler mEventHandler;
	private volatile OnInfoListener mOnInfoListener;
	private volatile OnEventListener mOnEventListener;
	private volatile OnErrorListener mOnErrorListener;

	private class EventHandler extends Handler {

		public EventHandler(Looper looper) {
			super(looper);
		}

		public void handleMessage(Message msg) {
			if (mClosed.get()) return;
			DrmErrorEvent error;
			switch (msg.what) {
			case ACTION_PROCESS_DRM_INFO:
				DrmInfo info = (DrmInfo)msg.obj;
				HashMap<String, Object> attributes = new HashMap<>();
				attributes.put(DrmEvent.DRM_INFO_STATUS_OBJECT, null);
				attributes.put(DrmEvent.DRM_INFO_OBJECT, info);
				error = new DrmErrorEvent(mUniqueId, DrmErrorEvent.TYPE_PROCESS_DRM_INFO_FAILED, null, attributes);
				break;
			case ACTION_REMOVE_ALL_RIGHTS:
				error = new DrmErrorEvent(mUniqueId, DrmErrorEvent.TYPE_REMOVE_ALL_RIGHTS_FAILED, null);
				break;
			default:
				return;
			}
			OnErrorListener listener = mOnErrorListener;
			if (listener != null && !mClosed.get()) listener.onError(DrmManagerClient.this, error);
		}
	}

	/** @hide */
	public static void notify(Object thisReference, int uniqueId, int infoType, String message) {
		DrmManagerClient instance = (DrmManagerClient) ((WeakReference) thisReference).get();

		if (instance == null || instance.mUniqueId != uniqueId || instance.mClosed.get()) return;
		InfoHandler handler = instance.mInfoHandler;
		if (handler != null)
			handler.obtainMessage(InfoHandler.INFO_EVENT_TYPE, uniqueId, infoType, message).sendToTarget();
	}

	private class InfoHandler extends Handler {
		public static final int INFO_EVENT_TYPE = 1;

		public InfoHandler(Looper looper) {
			super(looper);
		}

		public void handleMessage(Message msg) {
			if (mClosed.get()) return;
			DrmInfoEvent info = null;
			DrmErrorEvent error = null;

			switch (msg.what) {
				case InfoHandler.INFO_EVENT_TYPE:
					int uniqueId = msg.arg1;
					int infoType = msg.arg2;
					String message = msg.obj.toString();

					switch (infoType) {
						case DrmInfoEvent.TYPE_REMOVE_RIGHTS: {
							try {
								DrmUtils.removeFile(message);
							} catch (IOException e) {
								e.printStackTrace();
							}
							info = new DrmInfoEvent(uniqueId, infoType, message);
							break;
						}
						case DrmInfoEvent.TYPE_ALREADY_REGISTERED_BY_ANOTHER_ACCOUNT:
						case DrmInfoEvent.TYPE_RIGHTS_INSTALLED:
						case DrmInfoEvent.TYPE_WAIT_FOR_RIGHTS:
						case DrmInfoEvent.TYPE_ACCOUNT_ALREADY_REGISTERED:
						case DrmInfoEvent.TYPE_RIGHTS_REMOVED: {
							info = new DrmInfoEvent(uniqueId, infoType, message);
							break;
						}
						default:
							error = new DrmErrorEvent(uniqueId, infoType, message);
							break;
					}

					OnInfoListener infoListener = mOnInfoListener;
					OnErrorListener errorListener = mOnErrorListener;
					if (null != infoListener && null != info) {
						infoListener.onInfo(DrmManagerClient.this, info);
					}
					if (null != errorListener && null != error) {
						errorListener.onError(DrmManagerClient.this, error);
					}
					return;
				default:
					Log.e(TAG, "Unknown message type " + msg.what);
					return;
			}
		}
	}

	/** Creates a <code>DrmManagerClient</code>. */
	public DrmManagerClient(Context context) {
		createEventThreads();
	}

	@Override
	protected void finalize() throws Throwable {
		try {
			close();
		} finally {
			super.finalize();
		}
	}

	@Override
	public synchronized void close() {
		if (mClosed.compareAndSet(false, true)) {
			if (mEventHandler != null) {
				mEventThread.quit();
				mEventThread = null;
			}
			if (mInfoHandler != null) {
				mInfoThread.quit();
				mInfoThread = null;
			}
			mEventHandler = null;
			mInfoHandler = null;
			mOnEventListener = null;
			mOnInfoListener = null;
			mOnErrorListener = null;
		}
	}

	@Deprecated
	public void release() {
		close();
	}

	public synchronized void setOnInfoListener(OnInfoListener infoListener) {
		checkOpen();
		mOnInfoListener = infoListener;
	}

	public synchronized void setOnEventListener(OnEventListener eventListener) {
		checkOpen();
		mOnEventListener = eventListener;
	}

	public synchronized void setOnErrorListener(OnErrorListener errorListener) {
		checkOpen();
		mOnErrorListener = errorListener;
	}

	public String[] getAvailableDrmEngines() {
		ArrayList<String> descriptions = new ArrayList<>();
		for (DrmSupportInfo info : getAvailableDrmSupportInfo())
			descriptions.add(info.getDescription());
		return descriptions.toArray(new String[descriptions.size()]);
	}

	public @NonNull Collection<DrmSupportInfo> getAvailableDrmSupportInfo() {
		checkOpen();
		return Collections.emptyList();
	}

	public ContentValues getConstraints(String path, int action) {
		if (null == path || path.equals("") || !DrmStore.Action.isValid(action)) {
			throw new IllegalArgumentException("Given usage or path is invalid/null");
		}
		checkOpen();
		return null;
	}

	public ContentValues getMetadata(String path) {
		if (null == path || path.equals("")) {
			throw new IllegalArgumentException("Given path is invalid/null");
		}
		checkOpen();
		return null;
	}

	public ContentValues getConstraints(Uri uri, int action) {
		if (null == uri || Uri.EMPTY == uri) {
			throw new IllegalArgumentException("Uri should be non null");
		}
		return getConstraints(convertUriToPath(uri), action);
	}

	public ContentValues getMetadata(Uri uri) {
		if (null == uri || Uri.EMPTY == uri) {
			throw new IllegalArgumentException("Uri should be non null");
		}
		return getMetadata(convertUriToPath(uri));
	}

	public int saveRights(DrmRights drmRights, String rightsPath, String contentPath) throws IOException {
		if (null == drmRights || !drmRights.isValid()) {
			throw new IllegalArgumentException("Given drmRights or contentPath is not valid");
		}
		checkOpen();
		if (null != rightsPath && !rightsPath.equals("")) {
			DrmUtils.writeToFile(rightsPath, drmRights.getData());
		}
		return ERROR_UNKNOWN;
	}

	public boolean canHandle(String path, String mimeType) {
		if ((null == path || path.equals("")) && (null == mimeType || mimeType.equals(""))) {
			throw new IllegalArgumentException("Path or the mimetype should be non null");
		}
		int dot = path == null ? -1 : path.lastIndexOf('.');
		String suffix = dot < 0 || dot < path.lastIndexOf('/') ? null : path.substring(dot);
		for (DrmSupportInfo info : getAvailableDrmSupportInfo())
			if (info.isSupportedMimeType(mimeType) || info.isSupportedFileSuffix(suffix))
				return true;
		return false;
	}

	public boolean canHandle(Uri uri, String mimeType) {
		if ((null == uri || Uri.EMPTY == uri) && (null == mimeType || mimeType.equals(""))) {
			throw new IllegalArgumentException("Uri or the mimetype should be non null");
		}
		return canHandle(convertUriToPath(uri), mimeType);
	}

	public synchronized int processDrmInfo(DrmInfo drmInfo) {
		if (null == drmInfo || !drmInfo.isValid()) {
			throw new IllegalArgumentException("Given drmInfo is invalid/null");
		}
		int result = ERROR_UNKNOWN;
		if (null != mEventHandler) {
			Message msg = mEventHandler.obtainMessage(ACTION_PROCESS_DRM_INFO, drmInfo);
			result = (mEventHandler.sendMessage(msg)) ? ERROR_NONE : result;
		}
		return result;
	}

	public DrmInfo acquireDrmInfo(DrmInfoRequest drmInfoRequest) {
		if (null == drmInfoRequest || !drmInfoRequest.isValid()) {
			throw new IllegalArgumentException("Given drmInfoRequest is invalid/null");
		}
		checkOpen();
		return null;
	}

	public int acquireRights(DrmInfoRequest drmInfoRequest) {
		DrmInfo drmInfo = acquireDrmInfo(drmInfoRequest);
		if (null == drmInfo) {
			return ERROR_UNKNOWN;
		}
		return processDrmInfo(drmInfo);
	}

	public int getDrmObjectType(String path, String mimeType) {
		if ((null == path || path.equals("")) && (null == mimeType || mimeType.equals(""))) {
			throw new IllegalArgumentException("Path or the mimetype should be non null");
		}
		checkOpen();
		return DrmStore.DrmObjectType.UNKNOWN;
	}

	public int getDrmObjectType(Uri uri, String mimeType) {
		if ((null == uri || Uri.EMPTY == uri) && (null == mimeType || mimeType.equals(""))) {
			throw new IllegalArgumentException("Uri or the mimetype should be non null");
		}
		String path = "";
		try {
			path = convertUriToPath(uri);
		} catch (Exception e) {
			// Even uri is invalid the mimetype shall be valid, so allow to proceed further.
			Log.w(TAG, "Given Uri could not be found in media store");
		}
		return getDrmObjectType(path, mimeType);
	}

	public String getOriginalMimeType(String path) {
		if (null == path || path.equals("")) {
			throw new IllegalArgumentException("Given path should be non null");
		}

		checkOpen();
		return "";
	}

	public String getOriginalMimeType(Uri uri) {
		if (null == uri || Uri.EMPTY == uri) {
			throw new IllegalArgumentException("Given uri is not valid");
		}
		return getOriginalMimeType(convertUriToPath(uri));
	}

	public int checkRightsStatus(String path) {
		return checkRightsStatus(path, DrmStore.Action.DEFAULT);
	}

	public int checkRightsStatus(Uri uri) {
		if (null == uri || Uri.EMPTY == uri) {
			throw new IllegalArgumentException("Given uri is not valid");
		}
		return checkRightsStatus(convertUriToPath(uri));
	}

	public int checkRightsStatus(String path, int action) {
		if (null == path || path.equals("") || !DrmStore.Action.isValid(action)) {
			throw new IllegalArgumentException("Given path or action is not valid");
		}
		checkOpen();
		return DrmStore.RightsStatus.RIGHTS_INVALID;
	}

	public int checkRightsStatus(Uri uri, int action) {
		if (null == uri || Uri.EMPTY == uri) {
			throw new IllegalArgumentException("Given uri is not valid");
		}
		return checkRightsStatus(convertUriToPath(uri), action);
	}

	public int removeRights(String path) {
		if (null == path || path.equals("")) {
			throw new IllegalArgumentException("Given path should be non null");
		}
		checkOpen();
		return ERROR_UNKNOWN;
	}

	public int removeRights(Uri uri) {
		if (null == uri || Uri.EMPTY == uri) {
			throw new IllegalArgumentException("Given uri is not valid");
		}
		return removeRights(convertUriToPath(uri));
	}

	public synchronized int removeAllRights() {
		int result = ERROR_UNKNOWN;
		if (null != mEventHandler) {
			Message msg = mEventHandler.obtainMessage(ACTION_REMOVE_ALL_RIGHTS);
			result = (mEventHandler.sendMessage(msg)) ? ERROR_NONE : result;
		}
		return result;
	}

	public int openConvertSession(String mimeType) {
		if (null == mimeType || mimeType.equals("")) {
			throw new IllegalArgumentException("Path or the mimeType should be non null");
		}
		checkOpen();
		return INVALID_SESSION;
	}

	public DrmConvertedStatus convertData(int convertId, byte[] inputData) {
		if (null == inputData || 0 >= inputData.length) {
			throw new IllegalArgumentException("Given inputData should be non null");
		}
		checkOpen();
		return null;
	}

	public DrmConvertedStatus closeConvertSession(int convertId) {
		checkOpen();
		return null;
	}

	/* AOSP convertUriToPath(), except that a content: Uri is not resolved through MediaStore */
	private String convertUriToPath(Uri uri) {
		String path = null;
		if (null != uri) {
			String scheme = uri.getScheme();
			if (null == scheme || scheme.equals("") || scheme.equals("file")) {
				path = uri.getPath();
			} else if (scheme.equals("http") || scheme.equals("https") || scheme.equals("content")) {
				path = uri.toString();
			} else {
				throw new IllegalArgumentException("Given Uri scheme is not supported");
			}
		}
		return path;
	}

	private void createEventThreads() {
		if (mEventHandler == null && mInfoHandler == null) {
			mInfoThread = new HandlerThread("DrmManagerClient.InfoHandler");
			mInfoThread.start();
			mInfoHandler = new InfoHandler(mInfoThread.getLooper());

			mEventThread = new HandlerThread("DrmManagerClient.EventHandler");
			mEventThread.start();
			mEventHandler = new EventHandler(mEventThread.getLooper());
		}
	}
}
