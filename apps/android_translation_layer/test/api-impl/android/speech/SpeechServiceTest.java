// SPDX-License-Identifier: GPL-3.0-only
package android.speech;

import android.Manifest;
import android.content.ComponentName;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Looper;
import android.os.Process;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

/** The service exchanges session events only. No audio source is opened. */
public class SpeechServiceTest extends TestCase {
	private static final ComponentName COMPONENT = new ComponentName("example.test", "Recognition");
	private static final class AppService extends RecognitionService {
		int starts, stops, cancels;
		Callback callback;

		@Override protected void onStartListening(Intent intent, Callback listener) {
			starts++;
			callback = listener;
		}
		@Override protected void onCancel(Callback listener) {
			assertSame(callback, listener);
			cancels++;
		}
		@Override protected void onStopListening(Callback listener) {
			assertSame(callback, listener);
			stops++;
		}
	}

	private static final class LocalApp extends ContextWrapper {
		final AppService service = new AppService();
		boolean allowed;
		int bindings;
		LocalApp() { super(null); }

		@Override public String getPackageName() { return COMPONENT.getPackageName(); }
		@Override public int checkSelfPermission(String permission) {
			assertEquals(Manifest.permission.RECORD_AUDIO, permission);
			return allowed ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
		}
		@Override public boolean bindService(Intent intent, ServiceConnection connection, int flags) {
			assertEquals(COMPONENT, intent.getComponent());
			assertEquals(RecognitionService.SERVICE_INTERFACE, intent.getAction());
			bindings++;
			connection.onServiceConnected(COMPONENT, service.onBind(intent));
			return true;
		}
		@Override public void unbindService(ServiceConnection connection) { bindings--; }
	}

	private static final class Events implements RecognitionListener {
		final ArrayList<Integer> errors = new ArrayList<>();
		int results;
		@Override public void onReadyForSpeech(Bundle params) { fail(); }
		@Override public void onBeginningOfSpeech() { fail(); }
		@Override public void onRmsChanged(float rmsdB) { fail(); }
		@Override public void onBufferReceived(byte[] buffer) { fail(); }
		@Override public void onEndOfSpeech() { fail(); }
		@Override public void onError(int error) { errors.add(error); }
		@Override public void onResults(Bundle data) { results++; }
		@Override public void onPartialResults(Bundle data) { fail(); }
		@Override public void onEvent(int eventType, Bundle data) { fail(); }
	}

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testMissingServiceAndDestroyedListener() {
		LocalApp app = new LocalApp();
		Events events = new Events();
		SpeechRecognizer client = SpeechRecognizer.createSpeechRecognizer(app);
		client.setRecognitionListener(events);
		client.startListening(new Intent());
		assertEquals(Arrays.asList(SpeechRecognizer.ERROR_CLIENT), events.errors);
		client.destroy();
		client.startListening(new Intent());
		assertEquals(1, events.errors.size());
		assertEquals(0, app.bindings);
	}

	public void testLocalRecognitionLifecycle() throws Exception {
		LocalApp app = new LocalApp();
		SpeechRecognizer first = SpeechRecognizer.createSpeechRecognizer(app, COMPONENT);
		SpeechRecognizer second = SpeechRecognizer.createSpeechRecognizer(app, COMPONENT);
		Events events = new Events();
		first.setRecognitionListener(events);
		second.setRecognitionListener(events);
		first.startListening(new Intent());
		assertEquals(Arrays.asList(SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS), events.errors);
		assertEquals(0, app.service.starts);
		app.allowed = true;
		first.startListening(new Intent());
		assertEquals(Process.myUid(), app.service.callback.getCallingUid());
		assertEquals("example.test", app.service.callback.getCallingAttributionSource().getPackageName());
		first.startListening(new Intent());
		second.startListening(new Intent());
		assertEquals(Arrays.asList(SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS,
				SpeechRecognizer.ERROR_CLIENT, SpeechRecognizer.ERROR_RECOGNIZER_BUSY), events.errors);
		assertEquals(1, app.service.starts);
		first.stopListening();
		assertEquals(1, app.service.stops);
		app.service.callback.results(new Bundle());
		assertEquals(1, events.results);
		second.startListening(new Intent());
		RecognitionService.Callback stale = app.service.callback;
		second.cancel();
		second.startListening(new Intent());
		stale.results(new Bundle());
		assertEquals(1, events.results);
		second.destroy();
		second.destroy();
		assertEquals(2, app.service.cancels);
		app.service.callback.results(new Bundle());
		assertEquals(1, events.results);
		first.destroy();
		assertEquals(0, app.bindings);
	}

	public void testServiceSupportCallbackExecutor() {
		LocalApp app = new LocalApp();
		SpeechRecognizer client = SpeechRecognizer.createSpeechRecognizer(app, COMPONENT);
		ArrayList<Runnable> tasks = new ArrayList<>();
		ArrayList<Integer> errors = new ArrayList<>();
		client.checkRecognitionSupport(new Intent(), tasks::add, new RecognitionSupportCallback() {
			@Override public void onSupportResult(RecognitionSupport value) { fail(); }
			@Override public void onError(int error) { errors.add(error); }
		});
		assertTrue(errors.isEmpty());
		assertEquals(1, tasks.size());
		tasks.remove(0).run();
		assertEquals(Arrays.asList(SpeechRecognizer.ERROR_CANNOT_CHECK_SUPPORT), errors);
		client.destroy();
		assertEquals(0, app.bindings);
	}
}
