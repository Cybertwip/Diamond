package android.speech;

import android.app.Service;
import android.content.AttributionSource;
import android.content.Intent;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Binder;
import java.lang.ref.WeakReference;
import java.util.IdentityHashMap;
import java.util.function.Consumer;
import android.os.Bundle;
import android.os.IBinder;
import android.os.RemoteException;

/** Base class for an app's recognition service. ATL supports local service bindings. */
public abstract class RecognitionService extends Service {
	public static final String SERVICE_INTERFACE = "android.speech.RecognitionService";
	public static final String SERVICE_META_DATA = "android.speech";

	private static final int DEFAULT_MAX_CONCURRENT_SESSIONS_COUNT = 1;

	public RecognitionService() {
	}

	protected abstract void onStartListening(Intent recognizerIntent, Callback listener);

	protected abstract void onCancel(Callback listener);

	protected abstract void onStopListening(Callback listener);

	public void onCheckRecognitionSupport(Intent recognizerIntent, SupportCallback supportCallback) {
		supportCallback.onError(SpeechRecognizer.ERROR_CANNOT_CHECK_SUPPORT);
	}

	public void onCheckRecognitionSupport(Intent recognizerIntent, AttributionSource attributionSource,
	                                      SupportCallback supportCallback) {
		onCheckRecognitionSupport(recognizerIntent, supportCallback);
	}

	public void onTriggerModelDownload(Intent recognizerIntent) {
	}

	public void onTriggerModelDownload(Intent recognizerIntent, AttributionSource attributionSource) {
		onTriggerModelDownload(recognizerIntent);
	}

	public void onTriggerModelDownload(Intent recognizerIntent, AttributionSource attributionSource,
	                                   ModelDownloadListener listener) {
		listener.onError(SpeechRecognizer.ERROR_CANNOT_LISTEN_TO_DOWNLOAD_EVENTS);
	}

	// A local binder cannot be used as a remote IRecognitionService proxy.
	static final class LocalBinder extends Binder {
		final WeakReference<RecognitionService> service;

		LocalBinder(RecognitionService owner) {
			super("android.speech.IRecognitionService");
			service = new WeakReference<>(owner);
		}
	}

	private final LocalBinder mBinder = new LocalBinder(this);
	private final IdentityHashMap<SpeechRecognizer, Callback> mSessions = new IdentityHashMap<>();

	@Override public final IBinder onBind(Intent intent) {
		return mBinder;
	}

	@Override public void onDestroy() {
		mBinder.service.clear();
		mSessions.clear();
		super.onDestroy();
	}

	final void start(SpeechRecognizer client, Context caller, Intent intent) {
		if (mSessions.containsKey(client)) {
			client.error(SpeechRecognizer.ERROR_CLIENT);
		} else if (mSessions.size() >= getMaxConcurrentSessionsCount()) {
			client.error(SpeechRecognizer.ERROR_RECOGNIZER_BUSY);
		} else if (caller.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)
				!= PackageManager.PERMISSION_GRANTED) {
			client.error(SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS);
		} else {
			Callback callback = new Callback(client, caller.getAttributionSource());
			mSessions.put(client, callback);
			try {
				onStartListening(intent, callback);
			} catch (RuntimeException e) {
				mSessions.remove(client);
				throw e;
			}
		}
	}

	final void stop(SpeechRecognizer client) {
		Callback callback = mSessions.get(client);
		if (callback == null) client.error(SpeechRecognizer.ERROR_CLIENT);
		else onStopListening(callback);
	}

	final void cancel(SpeechRecognizer client) {
		Callback callback = mSessions.remove(client);
		if (callback != null) onCancel(callback);
	}

	public int getMaxConcurrentSessionsCount() {
		return DEFAULT_MAX_CONCURRENT_SESSIONS_COUNT;
	}

	public class Callback {
		private final SpeechRecognizer mClient;
		private final AttributionSource mCallingAttributionSource;

		private Callback(SpeechRecognizer client, AttributionSource attributionSource) {
			mClient = client;
			mCallingAttributionSource = attributionSource;
		}

		private void send(boolean terminal, Consumer<RecognitionListener> event) {
			mClient.runOnMain(() -> {
				// Ignore callbacks from cancelled, completed, or superseded sessions.
				if (mSessions.get(mClient) != this) return;
				if (terminal) mSessions.remove(mClient);
				mClient.deliver(event);
			});
		}

		public void beginningOfSpeech() throws RemoteException {
			send(false, listener -> listener.onBeginningOfSpeech());
		}

		public void bufferReceived(byte[] buffer) throws RemoteException {
			send(false, listener -> listener.onBufferReceived(buffer));
		}

		public void endOfSpeech() throws RemoteException {
			send(false, listener -> listener.onEndOfSpeech());
		}

		public void error(int error) throws RemoteException {
			send(true, listener -> listener.onError(error));
		}

		public void partialResults(Bundle partialResults) throws RemoteException {
			send(false, listener -> listener.onPartialResults(partialResults));
		}

		public void readyForSpeech(Bundle params) throws RemoteException {
			send(false, listener -> listener.onReadyForSpeech(params));
		}

		public void results(Bundle results) throws RemoteException {
			send(true, listener -> listener.onResults(results));
		}

		public void rmsChanged(float rmsdB) throws RemoteException {
			send(false, listener -> listener.onRmsChanged(rmsdB));
		}

		public void segmentResults(Bundle results) throws RemoteException {
			send(false, listener -> listener.onSegmentResults(results));
		}

		public void endOfSegmentedSession() throws RemoteException {
			send(true, listener -> listener.onEndOfSegmentedSession());
		}

		public void languageDetection(Bundle results) {
			send(false, listener -> listener.onLanguageDetection(results));
		}

		public int getCallingUid() {
			return mCallingAttributionSource.getUid();
		}

		public AttributionSource getCallingAttributionSource() {
			return mCallingAttributionSource;
		}
	}

	public static class SupportCallback {
		private final RecognitionSupportCallback mCallback;

		SupportCallback(RecognitionSupportCallback callback) {
			this.mCallback = callback;
		}

		public void onSupportResult(RecognitionSupport recognitionSupport) {
			mCallback.onSupportResult(recognitionSupport);
		}

		public void onError(int errorCode) {
			mCallback.onError(errorCode);
		}
	}
}
