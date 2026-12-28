package android.speech;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ResolveInfo;
import android.content.ServiceConnection;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import java.util.ArrayDeque;
import java.util.concurrent.Executor;
import java.util.function.Consumer;
import java.util.List;

/** Uses an explicit in-process RecognitionService where available. ATL has no system recognizer. */
public class SpeechRecognizer {
	public static final String RESULTS_RECOGNITION = "results_recognition";
	public static final String CONFIDENCE_SCORES = "confidence_scores";
	public static final String RESULTS_ALTERNATIVES = "results_alternatives";
	public static final String RECOGNITION_PARTS = "recognition_parts";
	public static final String DETECTED_LANGUAGE = "detected_language";
	public static final String LANGUAGE_DETECTION_CONFIDENCE_LEVEL = "language_detection_confidence_level";
	public static final int LANGUAGE_DETECTION_CONFIDENCE_LEVEL_UNKNOWN = 0;
	public static final int LANGUAGE_DETECTION_CONFIDENCE_LEVEL_NOT_CONFIDENT = 1;
	public static final int LANGUAGE_DETECTION_CONFIDENCE_LEVEL_CONFIDENT = 2;
	public static final int LANGUAGE_DETECTION_CONFIDENCE_LEVEL_HIGHLY_CONFIDENT = 3;
	public static final String TOP_LOCALE_ALTERNATIVES = "top_locale_alternatives";
	public static final String LANGUAGE_SWITCH_RESULT = "language_switch_result";
	public static final int LANGUAGE_SWITCH_RESULT_NOT_ATTEMPTED = 0;
	public static final int LANGUAGE_SWITCH_RESULT_SUCCEEDED = 1;
	public static final int LANGUAGE_SWITCH_RESULT_FAILED = 2;
	public static final int LANGUAGE_SWITCH_RESULT_SKIPPED_NO_MODEL = 3;

	public static final int ERROR_NETWORK_TIMEOUT = 1;
	public static final int ERROR_NETWORK = 2;
	public static final int ERROR_AUDIO = 3;
	public static final int ERROR_SERVER = 4;
	public static final int ERROR_CLIENT = 5;
	public static final int ERROR_SPEECH_TIMEOUT = 6;
	public static final int ERROR_NO_MATCH = 7;
	public static final int ERROR_RECOGNIZER_BUSY = 8;
	public static final int ERROR_INSUFFICIENT_PERMISSIONS = 9;
	public static final int ERROR_TOO_MANY_REQUESTS = 10;
	public static final int ERROR_SERVER_DISCONNECTED = 11;
	public static final int ERROR_LANGUAGE_NOT_SUPPORTED = 12;
	public static final int ERROR_LANGUAGE_UNAVAILABLE = 13;
	public static final int ERROR_CANNOT_CHECK_SUPPORT = 14;
	public static final int ERROR_CANNOT_LISTEN_TO_DOWNLOAD_EVENTS = 15;

	private final Context mContext;
	private final ComponentName mServiceComponent;

	private SpeechRecognizer(Context context, ComponentName serviceComponent) {
		mContext = context;
		mServiceComponent = serviceComponent;
	}

	/* AOSP: a service for RecognitionService.SERVICE_INTERFACE must be installed */
	public static boolean isRecognitionAvailable(Context context) {
		List<ResolveInfo> list = context.getPackageManager().queryIntentServices(
		    new Intent("android.speech.RecognitionService"), 0);
		return list != null && list.size() != 0;
	}

	public static SpeechRecognizer createSpeechRecognizer(final Context context) {
		return createSpeechRecognizer(context, null);
	}

	public static SpeechRecognizer createSpeechRecognizer(final Context context, final ComponentName serviceComponent) {
		if (context == null)
			throw new IllegalArgumentException("Context cannot be null");
		checkIsCalledFromMainThread();
		return new SpeechRecognizer(context, serviceComponent);
	}

	private static void checkIsCalledFromMainThread() {
		if (Looper.myLooper() != Looper.getMainLooper())
			throw new RuntimeException("SpeechRecognizer should be used only from the application's main thread");
	}

	private final Handler mMain = new Handler(Looper.getMainLooper());
	private final ArrayDeque<Consumer<RecognitionService>> mPending = new ArrayDeque<>();
	private RecognitionListener mListener;
	private RecognitionService mService;
	private boolean mBound;
	private boolean mDestroyed;

	void runOnMain(Runnable action) {
		if (Looper.myLooper() == mMain.getLooper()) action.run();
		else mMain.post(action);
	}

	void deliver(Consumer<RecognitionListener> event) {
		if (!mDestroyed && mListener != null) event.accept(mListener);
	}

	void error(int code) {
		deliver(listener -> listener.onError(code));
	}

	private final ServiceConnection mConnection = new ServiceConnection() {
		@Override public void onServiceConnected(ComponentName name, IBinder binder) {
			if (!mBound || mDestroyed) return;
			if (binder instanceof RecognitionService.LocalBinder)
				mService = ((RecognitionService.LocalBinder) binder).service.get();
			if (mService == null) {
				failedConnection(ERROR_CLIENT);
				return;
			}
			while (mService != null && !mPending.isEmpty())
				mPending.removeFirst().accept(mService);
		}

		@Override public void onNullBinding(ComponentName name) {
			failedConnection(ERROR_CLIENT);
		}

		@Override public void onServiceDisconnected(ComponentName name) {
			failedConnection(ERROR_SERVER_DISCONNECTED);
		}

		@Override public void onBindingDied(ComponentName name) {
			failedConnection(ERROR_SERVER_DISCONNECTED);
		}
	};

	private void failedConnection(int code) {
		if (!mBound) return;
		releaseService();
		error(code);
	}

	private void releaseService() {
		mPending.clear();
		RecognitionService service = mService;
		mService = null;
		boolean bound = mBound;
		mBound = false;
		try {
			if (service != null) service.cancel(this);
		} finally {
			if (bound) mContext.unbindService(mConnection);
		}
	}

	private void withService(Consumer<RecognitionService> action) {
		if (mDestroyed) return;
		if (mService != null) {
			action.accept(mService);
			return;
		}
		// No system recognition manager mediates cross-package requests on ATL.
		if (mServiceComponent == null || !mServiceComponent.getPackageName().equals(mContext.getPackageName())) {
			error(ERROR_CLIENT);
			return;
		}
		mPending.addLast(action);
		if (mBound) return;
		mBound = true;
		Intent bind = new Intent(RecognitionService.SERVICE_INTERFACE).setComponent(mServiceComponent);
		try {
			if (mContext.bindService(bind, mConnection, Context.BIND_AUTO_CREATE)) return;
		} catch (SecurityException denied) {
			mPending.clear();
			mBound = false;
			error(ERROR_INSUFFICIENT_PERMISSIONS);
			return;
		}
		mBound = false;
		mPending.clear();
		error(ERROR_CLIENT);
	}

	public void setRecognitionListener(RecognitionListener listener) {
		checkIsCalledFromMainThread();
		if (!mDestroyed) mListener = listener;
	}

	public void startListening(final Intent recognizerIntent) {
		if (recognizerIntent == null)
			throw new IllegalArgumentException("intent must not be null");
		checkIsCalledFromMainThread();
		withService(service -> service.start(this, mContext, recognizerIntent));
	}

	public void stopListening() {
		checkIsCalledFromMainThread();
		if (mBound) withService(service -> service.stop(this));
	}

	public void cancel() {
		checkIsCalledFromMainThread();
		if (mService != null) mService.cancel(this);
		else mPending.clear();
	}

	public void destroy() {
		runOnMain(() -> {
			mDestroyed = true;
			mListener = null;
			releaseService();
		});
	}

	/* AOSP isOnDeviceRecognitionAvailable(): config_defaultOnDeviceSpeechRecognitionService names a component;
	 * it is empty in AOSP's config.xml (and ATL's framework-res), so unflattenFromString() gives null */
	public static boolean isOnDeviceRecognitionAvailable(final Context context) {
		ComponentName componentName = ComponentName.unflattenFromString(
		    context.getString(com.android.internal.R.string.config_defaultOnDeviceSpeechRecognitionService));
		return componentName != null;
	}

	public static SpeechRecognizer createOnDeviceSpeechRecognizer(final Context context) {
		if (!isOnDeviceRecognitionAvailable(context)) {
			throw new UnsupportedOperationException("On-device recognition is not available");
		}
		return createSpeechRecognizer(context, ComponentName.unflattenFromString(
				context.getString(com.android.internal.R.string.config_defaultOnDeviceSpeechRecognitionService)));
	}

	public void triggerModelDownload(Intent intent) {
		java.util.Objects.requireNonNull(intent, "intent must not be null");
		runOnMain(() -> withService(service -> service.onTriggerModelDownload(intent, mContext.getAttributionSource())));
	}

	public void triggerModelDownload(Intent intent, Executor executor, ModelDownloadListener listener) {
		java.util.Objects.requireNonNull(intent, "intent must not be null");
		runOnMain(() -> withService(service -> service.onTriggerModelDownload(intent, mContext.getAttributionSource(),
				new ModelDownloadListener() {
					@Override public void onProgress(int percent) { executor.execute(() -> listener.onProgress(percent)); }
					@Override public void onSuccess() { executor.execute(listener::onSuccess); }
					@Override public void onScheduled() { executor.execute(listener::onScheduled); }
					@Override public void onError(int error) { executor.execute(() -> listener.onError(error)); }
				})));
	}

	public void checkRecognitionSupport(Intent intent, Executor executor, RecognitionSupportCallback listener) {
		java.util.Objects.requireNonNull(intent, "intent must not be null");
		java.util.Objects.requireNonNull(listener, "listener must not be null");
		runOnMain(() -> withService(service -> service.onCheckRecognitionSupport(intent, mContext.getAttributionSource(),
				new RecognitionService.SupportCallback(new RecognitionSupportCallback() {
					@Override public void onSupportResult(RecognitionSupport result) {
						executor.execute(() -> listener.onSupportResult(result));
					}
					@Override public void onError(int error) { executor.execute(() -> listener.onError(error)); }
				}))));
	}
}
