package android.app;

import android.atl.ATLLoadedApp;
import android.atl.annotation.Export;
import android.content.Context;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageParser;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.MessageQueue;
import android.os.PersistableBundle;
import android.os.SystemClock;
import android.util.Slog;
import android.view.InputDevice;
import android.view.KeyEvent;
import com.android.server.input.InputDispatcher;
import dalvik.system.DexClassLoader;
/* for hacky classloader patching */
import dalvik.system.DexFile;
import java.io.File;
import java.io.IOException;
import java.lang.reflect.Array;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationTargetException;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;

public class Instrumentation {
	private static final String TAG = "Instrumentation";
	private ComponentName component;
	private boolean automaticSnapshots;
	private android.os.PerformanceCollector collector;
	private Bundle metrics;
	private String profileFile;
	private boolean tracing;
	public static final String REPORT_KEY_IDENTIFIER = "id";
	public static final String REPORT_KEY_STREAMRESULT = "stream";

	@Export
	private static Instrumentation create(String className, Intent arguments) throws Exception {
		Thread.setUncaughtExceptionPreHandler(new ExceptionHandler());
		try {
			String target_package = null;
			for (PackageParser.Instrumentation instrumentation : ATLLoadedApp.getPrimaryApplication().pkg.instrumentation) {
				if (className.equals(instrumentation.className)) {
					target_package = instrumentation.info.targetPackage;
					break;
				}
			}

			System.out.println("targetPackage: " + target_package);

			if (target_package != null) {
				String target_path = android.os.Environment.getExternalStorageDirectory() + "/../_installed_apks_/" + target_package + ".apk";

				ATLLoadedApp.getPrimaryApplication().default_resources.getAssets().addAssetPath(target_path);

				patchClassLoader(ATLLoadedApp.getPrimaryApplication().class_loader, new File(target_path));
			}

			Class<? extends Instrumentation> cls = ATLLoadedApp.getPrimaryApplication()
			                                           .loadClass(className)
			                                           .asSubclass(Instrumentation.class);
			Constructor<? extends Instrumentation> constructor = cls.getConstructor();
			Instrumentation i = constructor.newInstance();
			i.component = new ComponentName(ATLLoadedApp.getPrimaryApplication().pkg.packageName, className);
			i.profileFile = System.getProperty("atl.instrumentation.profile");
			i.onCreate(arguments != null ? arguments.getExtras() : null);

			return i;
		} catch (Exception e) {
			/* there is no global handler for exceptions on the main thread */
			Thread.getUncaughtExceptionPreHandler().uncaughtException(Thread.currentThread(), e);
		}
		return null; // we will never get here
	}

	public Instrumentation() {
	}

	public void start() {
		Thread t = new Thread(new Runnable() {
			public void run() {
				if (automaticSnapshots) startPerformanceSnapshot();
				onStart();
			}
		});
		t.start();
	}

	public void onCreate(Bundle arguments) {
	}

	public boolean onException(Object obj, Throwable e) {
		return false;
	}

	public void onStart() {
	}

	public Context getContext() {
		return ATLLoadedApp.getPrimaryApplication().getApplication();
	}

	public Context getTargetContext() {
		return ATLLoadedApp.getPrimaryApplication().getApplication();
	}

	public void setAutomaticPerformanceSnapshots() {
		automaticSnapshots = true;
	}

	public void setInTouchMode(boolean inTouch) {
		if (Looper.myLooper() == Looper.getMainLooper())
			Activity.nativeSetInTouchMode(inTouch);
		else
			runOnMainSync(() -> Activity.nativeSetInTouchMode(inTouch));
	}

	public void sendKeySync(KeyEvent event) {
		validateNotAppThread();
		KeyEvent copy = injectionEvent(event, SystemClock.uptimeMillis());
		runOnMainSync(() -> InputDispatcher.injectKey(copy));
	}

	static KeyEvent injectionEvent(KeyEvent event, long now) {
		long downTime = event.getDownTime();
		long eventTime = event.getEventTime();
		int source = event.getSource();
		if (source == InputDevice.SOURCE_UNKNOWN) {
			source = InputDevice.SOURCE_KEYBOARD;
		}
		if (eventTime == 0) {
			eventTime = now;
		}
		if (downTime == 0) {
			downTime = eventTime;
		}
		return KeyEvent.obtain(downTime, eventTime, event.getAction(), event.getKeyCode(), event.getRepeatCount(),
				event.getMetaState(), event.getDeviceId(), event.getScanCode(), event.getFlags() | KeyEvent.FLAG_FROM_SYSTEM,
				source, event.getCharacters());
	}

	public void sendKeyDownUpSync(int keyCode) {
		sendKeySync(new KeyEvent(KeyEvent.ACTION_DOWN, keyCode));
		sendKeySync(new KeyEvent(KeyEvent.ACTION_UP, keyCode));
	}

	static public Application newApplication(Class<?> clazz, Context context) throws InstantiationException, IllegalAccessException, ClassNotFoundException {
		// we don't (currently?) support multiple applications in a single process
		return (Application)context.getApplicationContext();
	}

	/* AOSP: the app's AppComponentFactory instantiates the application and the context is attached to it */
	public Application newApplication(ClassLoader cl, String className, Context context) throws InstantiationException, IllegalAccessException, ClassNotFoundException {
		Application app = AppComponentFactory.DEFAULT.instantiateApplication(cl, className);
		app.atl_attach_base_context(context);
		return app;
	}

	/* AOSP: the app's AppComponentFactory instantiates the activity */
	public Activity newActivity(ClassLoader cl, String className, Intent intent) throws InstantiationException, IllegalAccessException, ClassNotFoundException {
		return AppComponentFactory.DEFAULT.instantiateActivity(cl, className, intent);
	}

	public Activity newActivity(Class<?> clazz, Context context, IBinder token, Application application,
	                            Intent intent, ActivityInfo info, CharSequence title, Activity parent,
	                            String id, Object lastNonConfigurationInstance) throws InstantiationException, IllegalAccessException {
		Activity activity = (Activity)clazz.newInstance();
		activity.getWindow().set_native_window(context.get_atl_loaded_app().getNativeWindow());
		Slog.i(TAG, "activity.getWindow().native_window >" + activity.getWindow().native_window + "<");
		return activity;
	}

	/* Copyright (C) 2006 The Android Open Source Project */
	public void callActivityOnCreate(Activity activity, Bundle savedState) {
		//prePerformCreate(activity);
		runOnMainSync(new Runnable() {
			public void run() {
				activity.onCreate(savedState);
			}
		});
		//postPerformCreate(activity);
	}

	/* AOSP performCreate(): onCreate(Bundle, PersistableBundle), whose default is onCreate(Bundle) */
	public void callActivityOnCreate(Activity activity, Bundle savedState, PersistableBundle persistentState) {
		runOnMainSync(new Runnable() {
			public void run() {
				activity.onCreate(savedState, persistentState);
			}
		});
	}

	public Activity startActivitySync(Intent intent) {
		return startActivitySync(intent, null);
	}

	/* TODO - deduplicate with startActivityForResult? */
	public Activity startActivitySync(Intent intent, Bundle options) {
		Slog.i(TAG, "startActivitySync(" + intent + ", " + options + ") called");
		if (intent.getComponent() != null) {
			try {
				final Activity activity = Activity.internalCreateActivity(
				    intent.getComponent().getClassName(),
				    ATLLoadedApp.getPrimaryApplication().getNativeWindow(),
				    intent);
				runOnMainSync(new Runnable() {
					@Override
					public void run() {
						Activity.nativeStartActivity(activity);
					}
				});

				return activity;
			} catch (Exception e) {
				/* not sure what to do here */
			}
		} /*else if (FILE_CHOOSER_ACTIONS.contains(intent.getAction())) { // not sure what to do here either
			nativeFileChooser(FILE_CHOOSER_ACTIONS.indexOf(intent.getAction()), intent.getType(), intent.getStringExtra("android.intent.extra.TITLE"), requestCode);
		} */
		else {
			Slog.i(TAG, "startActivityForResult: intent was not handled.");
		}

		return null;
	}

	public void runOnMainSync(Runnable runner) {
		validateNotAppThread();
		SyncRunnable sr = new SyncRunnable(runner);
		if (!new Handler(Looper.getMainLooper()).post(sr))
			throw new IllegalStateException("Main looper has quit");
		sr.waitForComplete();
	}

	public void sendStatus(int resultCode, Bundle results) {
		if (results != null) {
			for (String key : sorted(results.keySet())) {
				System.out.println("INSTRUMENTATION_STATUS: " + key + "=" + results.get(key));
			}
		}
		System.out.println("INSTRUMENTATION_STATUS_CODE: " + resultCode);
	}

	Bundle snapshotResults(Bundle results) {
		if (automaticSnapshots) endPerformanceSnapshot();
		if (metrics == null) return results;
		Bundle merged = results == null ? new Bundle() : new Bundle(results);
		merged.putAll(metrics);
		return merged;
	}

	public void finish(int resultCode, Bundle results) {
		results = snapshotResults(results);
		boolean need_hack = false;
		if (results != null) {
			for (String key : sorted(results.keySet())) {
				System.out.println("INSTRUMENTATION_RESULT: " + key + "=" + results.get(key));
				/* HACK: no idea why this isn't recognized as an error otherwise */
				if (String.valueOf(results.get(key)).contains("Test run aborted due to unexpected exception"))
					need_hack = true;
			}
		}
		if (need_hack) {
			System.out.println("INSTRUMENTATION_STATUS: shortMsg=ugly hack: Test run aborted due to unexpected exception");
			System.out.println("INSTRUMENTATION_STATUS_CODE: -1");
		}

		System.out.println("INSTRUMENTATION_CODE: " + resultCode);
		System.exit(0);
	}

	/* Copyright (C) 2006 The Android Open Source Project */
	private static Collection<String> sorted(Collection<String> list) {
		final ArrayList<String> copy = new ArrayList<>(list);
		Collections.sort(copy);
		return copy;
	}

	/* Copyright (C) 2006 The Android Open Source Project */
	private static final class SyncRunnable implements Runnable {
		private final Runnable mTarget;
		private boolean mComplete;
		public SyncRunnable(Runnable target) {
			mTarget = target;
		}
		public void run() {
			try {
				mTarget.run();
			} finally {
				synchronized (this) {
					mComplete = true;
					notifyAll();
				}
			}
		}
		public void waitForComplete() {
			synchronized (this) {
				while (!mComplete) {
					try {
						wait();
					} catch (InterruptedException e) {
					}
				}
			}
		}
	}

	/* Copyright (C) 2006 The Android Open Source Project */
	private static final class EmptyRunnable implements Runnable {
		public void run() {}
	}

	/* Copyright (C) 2006 The Android Open Source Project */
	private static final class Idler implements MessageQueue.IdleHandler {
		private final Runnable mCallback;
		private boolean mIdle;
		public Idler(Runnable callback) {
			mCallback = callback;
			mIdle = false;
		}
		public final boolean queueIdle() {
			if (mCallback != null) {
				mCallback.run();
			}
			synchronized (this) {
				mIdle = true;
				notifyAll();
			}
			return false;
		}
		public void waitForIdle() {
			synchronized (this) {
				while (!mIdle) {
					try {
						wait();
					} catch (InterruptedException e) {
					}
				}
			}
		}
	}

	/* Copyright (C) 2006 The Android Open Source Project */
	public void waitForIdleSync() {
		validateNotAppThread();
		awaitIdle(null).waitForIdle();
	}

	public void waitForIdle(Runnable recipient) {
		awaitIdle(recipient);
	}

	private Idler awaitIdle(Runnable callback) {
		Looper main = Looper.getMainLooper();
		Idler idler = new Idler(callback);
		main.getQueue().addIdleHandler(idler);
		if (!new Handler(main).post(new EmptyRunnable())) {
			main.getQueue().removeIdleHandler(idler);
			throw new IllegalStateException("Main looper has quit");
		}
		return idler;
	}

	/* Copyright (C) 2006 The Android Open Source Project */
	private final void validateNotAppThread() {
		if (Looper.myLooper() == Looper.getMainLooper()) {
			throw new RuntimeException("This method can not be called from the main application thread");
		}
	}

	private static class ExceptionHandler implements Thread.UncaughtExceptionHandler {
		public void uncaughtException(Thread t, Throwable e) {
			//onException(null /*FIXME?*/, e);
			System.out.print("INSTRUMENTATION_RESULT: shortMsg=");
			e.printStackTrace();
			System.out.println("INSTRUMENTATION_STATUS_CODE: -1");
			System.exit(1);
		}
	}

	/* -- a hacky method to patch in a classpath entry (there should be a better way *in theory*, but other approaches didn't work) -- */
	private static Object getFieldObject(Class cls, Object obj, String field_name) {
		try {
			Field field = cls.getDeclaredField(field_name);
			field.setAccessible(true);
			Object ret = field.get(obj);
			field.setAccessible(false);
			return ret;
		} catch (Exception e) {
			e.printStackTrace();
		}

		return null;
	}

	private static void setFieldObject(Class cls, Object obj, String field_name, Object value) {
		try {
			Field field = cls.getDeclaredField(field_name);
			field.setAccessible(true);
			field.set(obj, value);
			field.setAccessible(false);
		} catch (Exception e) {
			e.printStackTrace();
		}
	}

	private static Object createObject(Class cls, Class[] type_array, Object[] value_array) {
		try {
			Constructor<?> ctor = cls.getDeclaredConstructor(type_array);
			ctor.setAccessible(true);
			Object ret = ctor.newInstance(value_array);
			ctor.setAccessible(false);
			return ret;
		} catch (Exception e) {
			e.printStackTrace();
		}

		return null;
	}

	private static void patchClassLoader(ClassLoader cl, File apk_path) throws IOException {
		// get cl.pathList
		Object pathList = getFieldObject(DexClassLoader.class.getSuperclass(), cl, "pathList");
		// get pathList.dexElements
		Object[] dexElements = (Object[])getFieldObject(pathList.getClass(), pathList, "dexElements");
		// Element type
		Class<?> Element_class = dexElements.getClass().getComponentType();
		// Create an array to replace the original array
		Object[] DexElements_new = (Object[])Array.newInstance(Element_class, dexElements.length + 1);
		// use this constructor: ElementDexFile.class(DexFile dexFile, File file)
		Class<?>[] type_array = {DexFile.class, File.class};
		Object[] value_array = {DexFile.loadDex(apk_path.getCanonicalPath(), null, 0), apk_path};
		Object new_element = createObject(Element_class, type_array, value_array);
		Object[] new_element_wrapper_array = new Object[] {new_element};
		// Copy the original elements
		System.arraycopy(dexElements, 0, DexElements_new, 0, dexElements.length);
		// The element of the plugin is copied in
		System.arraycopy(new_element_wrapper_array, 0, DexElements_new, dexElements.length, new_element_wrapper_array.length);
		// replace
		setFieldObject(pathList.getClass(), pathList, "dexElements", DexElements_new);
	}

	/* AOSP Instrumentation.callActivityOn*(): the lifecycle callbacks of the Activity (performXxx() of ATL's Activity are
	 * these on* methods), callApplicationOnCreate() */
	public void callActivityOnDestroy(Activity activity) { activity.onDestroy(); }
	public void callActivityOnNewIntent(Activity activity, Intent intent) {
		callActivityOnNewIntent(activity, intent, new ComponentCaller(null, null, activity.getPackageName(), android.system.Os.getuid()));
	}
	public void callActivityOnNewIntent(Activity activity, Intent intent, ComponentCaller caller) { activity.onNewIntent(intent, caller); }
	public void callActivityOnPause(Activity activity) { activity.onPause(); }
	public void callActivityOnPictureInPictureRequested(Activity activity) { activity.onPictureInPictureRequested(); }
	public void callActivityOnPostCreate(Activity activity, Bundle savedInstanceState) { activity.onPostCreate(savedInstanceState); }
	public void callActivityOnPostCreate(Activity activity, Bundle savedInstanceState, PersistableBundle persistentState) {
		activity.onPostCreate(savedInstanceState, persistentState);
	}
	public void callActivityOnRestart(Activity activity) { activity.onRestart(); }
	public void callActivityOnRestoreInstanceState(Activity activity, Bundle savedInstanceState) {
		activity.onRestoreInstanceState(savedInstanceState);
	}
	public void callActivityOnRestoreInstanceState(Activity activity, Bundle savedInstanceState, PersistableBundle persistentState) {
		activity.onRestoreInstanceState(savedInstanceState, persistentState);
	}
	public void callActivityOnResume(Activity activity) { activity.onResume(); }
	public void callActivityOnSaveInstanceState(Activity activity, Bundle outState) { activity.onSaveInstanceState(outState); }
	public void callActivityOnSaveInstanceState(Activity activity, Bundle outState, PersistableBundle outPersistentState) {
		activity.onSaveInstanceState(outState, outPersistentState);
	}
	public void callActivityOnStart(Activity activity) { activity.onStart(); }
	public void callActivityOnStop(Activity activity) { activity.onStop(); }
	public void callActivityOnUserLeaving(Activity activity) { activity.onUserLeaveHint(); }
	public void callApplicationOnCreate(Application app) { app.onCreate(); }

	// The host can request a trace for the instrumentation process only.
	public boolean isProfiling() { return profileFile != null && !profileFile.isEmpty(); }

	public synchronized void startProfiling() {
		if (!isProfiling() || tracing) return;
		File target = new File(profileFile);
		File parent = target.getParentFile();
		if (parent != null) parent.mkdirs();
		android.os.Debug.startMethodTracing(target.toString(), 8 * 1024 * 1024);
		tracing = true;
	}

	public synchronized void stopProfiling() {
		if (!tracing) return;
		try { android.os.Debug.stopMethodTracing(); }
		finally { tracing = false; }
	}

	private static void collectPending() {
		Runtime.getRuntime().gc();
		Runtime.getRuntime().runFinalization();
		Runtime.getRuntime().gc();
	}

	public void startAllocCounting() {
		collectPending();
		android.os.Debug.resetAllCounts();
		android.os.Debug.startAllocCounting();
	}
	public void stopAllocCounting() {
		collectPending();
		android.os.Debug.stopAllocCounting();
	}
	public synchronized void startPerformanceSnapshot() {
		if (isProfiling() || collector != null) return;
		collector = new android.os.PerformanceCollector();
		collector.beginSnapshot(null);
	}
	public synchronized void endPerformanceSnapshot() {
		if (collector == null) return;
		metrics = collector.endSnapshot();
		collector = null;
	}

	public Bundle getAllocCounts() {
		Bundle results = new Bundle();
		results.putLong("global_alloc_count", android.os.Debug.getGlobalAllocCount());
		results.putLong("global_alloc_size", android.os.Debug.getGlobalAllocSize());
		results.putLong("global_freed_count", android.os.Debug.getGlobalFreedCount());
		results.putLong("global_freed_size", android.os.Debug.getGlobalFreedSize());
		results.putLong("gc_invocation_count", android.os.Debug.getGlobalGcInvocationCount());
		return results;
	}
	public Bundle getBinderCounts() {
		Bundle results = new Bundle();
		results.putLong("sent_transactions", android.os.Debug.getBinderSentTransactions());
		results.putLong("received_transactions", android.os.Debug.getBinderReceivedTransactions());
		return results;
	}
	public String getProcessName() { return Application.getProcessName(); }
	public void sendCharacterSync(int keyCode) { sendKeyDownUpSync(keyCode); }
	public void sendStringSync(String text) {
		if (text == null)
			return;
		KeyEvent[] events = android.view.KeyCharacterMap.load(android.view.KeyCharacterMap.VIRTUAL_KEYBOARD).getEvents(text.toCharArray());
		if (events != null) {
			for (int i = 0; i < events.length; i++)
				sendKeySync(KeyEvent.changeTimeRepeat(events[i], android.os.SystemClock.uptimeMillis(), 0));
		}
	}
	public void resetInTouchMode() { setInTouchMode(true); }
	public void onDestroy() {}
	public ComponentName getComponentName() { return component; }
}
