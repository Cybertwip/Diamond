// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.atl.ATLLoadedApp;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Matrix;
import android.graphics.drawable.ColorDrawable;
import android.hardware.display.DisplayManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.SystemClock;
import android.view.Display;
import android.view.SurfaceHolder;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.view.animation.Animation;
import android.widget.ImageView;
import android.widget.ProgressBar;
import android.window.SplashScreen;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

public class WindowFeaturesTest extends TestCase {
	private Activity activity;
	private Context context;
	private Intent broadcast;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		context = ATLLoadedApp.getPrimaryApplication().getApplication();
		activity = new Activity() {
			@Override public void sendBroadcast(Intent intent) { broadcast = intent; }
		};
		activity.window = new Window(context);
	}

	public void testNightModeOverridesDesktop() {
		UiModeManager manager = new UiModeManager();
		int mask = android.content.res.Configuration.UI_MODE_NIGHT_MASK;
		int dark = android.content.res.Configuration.UI_MODE_NIGHT_YES;
		int light = android.content.res.Configuration.UI_MODE_NIGHT_NO;
		int previous = Context.sys_config.uiMode & mask;
		try {
			UiModeManager.desktopNightModeChanged(light);
			assertEquals(UiModeManager.MODE_NIGHT_NO, manager.getNightMode());
			manager.setApplicationNightMode(UiModeManager.MODE_NIGHT_YES);
			assertEquals(dark, Context.sys_config.uiMode & mask);
			UiModeManager.desktopNightModeChanged(light);
			assertEquals(dark, Context.sys_config.uiMode & mask);
			manager.setApplicationNightMode(UiModeManager.MODE_NIGHT_AUTO);
			assertEquals(light, Context.sys_config.uiMode & mask);
			manager.setNightMode(UiModeManager.MODE_NIGHT_YES);
			assertEquals(dark, Context.sys_config.uiMode & mask);
		} finally {
			manager.setApplicationNightMode(UiModeManager.MODE_NIGHT_AUTO);
			manager.setNightMode(UiModeManager.MODE_NIGHT_AUTO);
			UiModeManager.desktopNightModeChanged(previous);
		}
	}

	public void testProgressAndIconsSurviveContentReplacement() {
		Window window = activity.getWindow();
		window.requestFeature(Window.FEATURE_NO_TITLE);
		window.requestFeature(Window.FEATURE_LEFT_ICON);
		window.requestFeature(Window.FEATURE_PROGRESS);
		window.requestFeature(Window.FEATURE_INDETERMINATE_PROGRESS);
		window.setContentView(new View(context));
		activity.setProgressBarVisibility(true);
		activity.setProgress(3500);
		activity.setSecondaryProgress(8200);
		View decor = window.getDecorView();
		ProgressBar bar = decor.findViewById(com.android.internal.R.id.progress_horizontal);
		assertEquals(3500, bar.getProgress());
		assertEquals(8200, bar.getSecondaryProgress());
		assertEquals(View.VISIBLE, bar.getVisibility());
		activity.setProgressBarIndeterminateVisibility(false);
		assertEquals(View.GONE, decor.findViewById(com.android.internal.R.id.progress_circular).getVisibility());
		window.setFeatureDrawable(Window.FEATURE_LEFT_ICON, new ColorDrawable(0xffabc123));
		window.setFeatureDrawableAlpha(Window.FEATURE_LEFT_ICON, 135);
		ImageView icon = decor.findViewById(com.android.internal.R.id.left_icon);
		assertEquals(135, icon.getImageAlpha());
		window.setContentView(new View(context));
		assertSame(icon, decor.findViewById(com.android.internal.R.id.left_icon));
		window.setFeatureDrawableResource(Window.FEATURE_LEFT_ICON, 0);
		assertEquals(View.GONE, icon.getVisibility());
	}

	public void testOwnedSurfaceDetachedOnRelease() {
		Window window = activity.getWindow();
		window.requestFeature(Window.FEATURE_NO_TITLE);
		window.setContentView(new View(context));
		ViewGroup decor = (ViewGroup)window.getDecorView();
		int count = decor.getChildCount();
		SurfaceHolder.Callback2 cb = new SurfaceHolder.Callback2() {
			public void surfaceRedrawNeeded(SurfaceHolder holder) {}
			public void surfaceCreated(SurfaceHolder holder) {}
			public void surfaceDestroyed(SurfaceHolder holder) {}
			public void surfaceChanged(SurfaceHolder holder, int format, int w, int h) {}
		};
		window.takeSurface(cb);
		window.takeSurface(cb);
		assertEquals(count + 1, decor.getChildCount());
		window.takeSurface(null);
		assertEquals(count, decor.getChildCount());
	}

	public void testSceneSnapshotAndPostpone() {
		Window window = activity.getWindow();
		window.requestFeature(Window.FEATURE_ACTIVITY_TRANSITIONS);
		window.requestFeature(Window.FEATURE_NO_TITLE);
		ImageView image = new ImageView(context);
		image.setImageBitmap(Bitmap.createBitmap(2, 2, Bitmap.Config.ARGB_8888));
		image.setTransitionName("photo");
		image.setScaleType(ImageView.ScaleType.MATRIX);
		Matrix matrix = new Matrix();
		matrix.setTranslate(8, 3);
		image.setImageMatrix(matrix);
		image.layout(0, 0, 16, 16);
		assertEquals(matrix, image.getImageMatrix());
		window.setContentView(image);
		int[] calls = {0};
		activity.setEnterSharedElementCallback(new SharedElementCallback() {
			@Override public void onSharedElementStart(List<String> names, List<View> views, List<View> snapshots) {
				assertSame(image, views.get(0));
				assertEquals("photo", names.get(0));
				ImageView copy = (ImageView)snapshots.get(0);
				assertNotSame(image, copy);
				assertEquals(ImageView.ScaleType.MATRIX, copy.getScaleType());
				copy.layout(0, 0, 16, 16);
				assertEquals(matrix, copy.getImageMatrix());
				calls[0]++;
			}
		});
		ActivityOptions options = ActivityOptions.makeSceneTransitionAnimation(activity, image, "photo");
		activity.postponeEnterTransition();
		activity.applyLaunchOptions(options.toBundle());
		activity.dispatchSharedElements();
		assertEquals(0, calls[0]);
		activity.startPostponedEnterTransition();
		activity.startPostponedEnterTransition();
		assertEquals(1, calls[0]);
		ActivityOptions next = ActivityOptions.makeCustomAnimation(context, 3, 7, 22);
		options.update(next);
		assertEquals(7, options.toBundle().getInt(ActivityOptions.KEY_ANIM_EXIT_RES_ID));
		assertFalse(options.toBundle().containsKey(ActivityOptions.SCENE_NAMES));
	}

	public void testAssistAndShortcutCallbacks() {
		Application application = new Application();
		Application.OnProvideAssistDataListener listener = new Application.OnProvideAssistDataListener() {
			public void onProvideAssistData(Activity supplied, Bundle data) {
				assertSame(activity, supplied);
				data.putBoolean("received", true);
				application.unregisterOnProvideAssistDataListener(this);
			}
		};
		application.registerOnProvideAssistDataListener(listener);
		Bundle data = new Bundle();
		application.dispatchOnProvideAssistData(activity, data);
		assertTrue(data.getBoolean("received"));
		data.clear();
		application.dispatchOnProvideAssistData(activity, data);
		assertTrue(data.isEmpty());
		assertFalse(activity.showAssist(null));
		activity.requestShowKeyboardShortcuts();
		assertEquals("com.android.systemui", broadcast.getPackage());
		assertEquals(Intent.ACTION_SHOW_KEYBOARD_SHORTCUTS, broadcast.getAction());
		activity.dismissKeyboardShortcutsHelper();
		assertEquals(Intent.ACTION_DISMISS_KEYBOARD_SHORTCUTS, broadcast.getAction());
		activity.setHandoffEnabled(true, true);
		assertTrue(activity.isHandoffFullTaskRecreationAllowed());
		activity.setHandoffEnabled(false, true);
		assertFalse(activity.isHandoffEnabled());
		assertFalse(activity.isHandoffFullTaskRecreationAllowed());
	}

	public void testOnlySamePackageCanRequestAssistFromTopActivity() {
		Bundle args = new Bundle();
		args.putString("request", "selection");
		int[] calls = {0};
		Activity top = new Activity() {
			@Override public String getPackageName() { return "test.top"; }
			@Override public boolean showAssist(Bundle supplied) {
				assertNotSame(args, supplied);
				assertEquals("selection", supplied.getString("request"));
				calls[0]++;
				return true;
			}
		};
		top.component = new ComponentName("test.top", "test.top.Home");
		ActivityManager.records.created(top, 231, 0, "test.top");
		try {
			new SearchManager(new ContextWrapper(context) {
				@Override public String getPackageName() { return "test.other"; }
			}).launchAssist(args);
			assertEquals(0, calls[0]);
			new SearchManager(top).launchAssist(args);
			assertEquals(1, calls[0]);
		} finally {
			ActivityManager.records.destroyed(top);
		}
	}

	public void testLockFlagTracksUnderlyingActivity() {
		int flag = WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED;
		Activity child = new Activity();
		child.window = new Window(context);
		activity.component = new ComponentName("test.lock", "test.lock.Parent");
		child.component = new ComponentName("test.lock", "test.lock.Child");
		ActivityManager.records.created(activity, 232, 0, "test.lock");
		ActivityManager.records.created(child, 232, 0, "test.lock");
		try {
			child.setInheritShowWhenLocked(true);
			assertEquals(0, child.window.getAttributes().flags & flag);
			activity.setShowWhenLocked(true);
			assertEquals(flag, child.window.getAttributes().flags & flag);
			child.setInheritShowWhenLocked(false);
			assertEquals(0, child.window.getAttributes().flags & flag);
			child.setShowWhenLocked(true);
			child.setInheritShowWhenLocked(true);
			activity.setShowWhenLocked(false);
			assertEquals(flag, child.window.getAttributes().flags & flag);
			child.setShowWhenLocked(false);
			assertEquals(0, child.window.getAttributes().flags & flag);
			activity.setShowWhenLocked(true);
			ActivityManager.records.destroyed(activity);
			assertEquals(0, child.window.getAttributes().flags & flag);
		} finally {
			ActivityManager.records.destroyed(child);
			ActivityManager.records.destroyed(activity);
		}
	}

	public void testDesktopLaunchAndRelease() {
		SplashScreen splash = activity.getSplashScreen();
		assertSame(splash, activity.getSplashScreen());
		assertNotSame(splash, new Activity().getSplashScreen());
		splash.setOnExitAnimationListener(view -> fail("No starting surface"));
		splash.setSplashScreenTheme(android.R.style.Theme);
		splash.clearOnExitAnimationListener();
		splash.setSplashScreenTheme(0);
		assertFalse(activity.isLaunchedFromBubble());
		assertFalse(activity.requestVisibleBehind(true));
		activity.onVisibleBehindCanceled();
		assertFalse(activity.requestVisibleBehind(false));
		assertFalse(activity.setTranslucent(true));
		assertFalse(activity.setTranslucent(false));
		assertFalse(activity.releaseInstance());
		assertFalse(activity.isDestroyed());
		assertFalse(activity.isFinishing());
		assertEquals(3, activity.getMaxNumPictureInPictureActions());
		int flags = activity.window.getAttributes().flags;
		activity.setRecentsScreenshotEnabled(false);
		activity.setDisablePreviewScreenshots(false);
		activity.requestOpenInBrowserEducation();
		activity.setAllowCrossUidActivitySwitchFromBelow(true);
		activity.setAllowCrossUidActivitySwitchFromBelow(false);
		assertEquals(flags, activity.window.getAttributes().flags);
		assertNull(broadcast);
	}

	public void testDesktopDoesNotAcquireSystemLocks() {
		ActivityManager manager = new ActivityManager();
		KeyguardManager keyguard = new KeyguardManager();
		boolean locked = keyguard.isKeyguardLocked();
		KeyguardManager.KeyguardLock lock = keyguard.newKeyguardLock("test");
		lock.disableKeyguard();
		assertEquals(locked, keyguard.isKeyguardLocked());
		lock.reenableKeyguard();
		assertEquals(locked, keyguard.isKeyguardLocked());
		activity.startLockTask();
		assertFalse(manager.isInLockTaskMode());
		activity.showLockTaskEscapeMessage();
		activity.stopLockTask();
		assertEquals(ActivityManager.LOCK_TASK_MODE_NONE, manager.getLockTaskModeState());
		assertNull(broadcast);
	}

	public void testNoSystemPanelsOrPinning() {
		StatusBarManager status = new StatusBarManager();
		status.expandNotificationsPanel();
		status.expandSettingsPanel();
		status.collapsePanels();
		int[] result = {-1};
		ComponentName component = new ComponentName("test.panel", "test.panel.Tile");
		status.requestAddTileService(component, "test", android.graphics.drawable.Icon.createWithResource(
		    "test.panel", 1), Runnable::run, value -> result[0] = value);
		assertEquals(StatusBarManager.TILE_ADD_REQUEST_ERROR_NO_STATUS_BAR_SERVICE, result[0]);
		AppWidgetManager widgets = new AppWidgetManager();
		assertFalse(widgets.isRequestPinAppWidgetSupported());
		assertFalse(widgets.requestPinAppWidget(component, Bundle.EMPTY, null));
		assertEquals(0, widgets.getAppWidgetIds(component).length);
		assertNull(context.getSystemService(android.view.contentcapture.ContentCaptureManager.class));
	}

	public void testExactAlarmDispatch() throws Exception {
		HandlerThread thread = new HandlerThread("alarm-test");
		thread.start();
		try {
			AlarmManager alarms = new AlarmManager();
			assertTrue(alarms.canScheduleExactAlarms());
			CountDownLatch called = new CountDownLatch(1);
			alarms.setExact(AlarmManager.ELAPSED_REALTIME, SystemClock.elapsedRealtime(),
			    "test", called::countDown, new Handler(thread.getLooper()));
			assertTrue(called.await(5, TimeUnit.SECONDS));
		} finally {
			thread.quit();
			thread.join(5000);
		}
	}

	public void testExitAnimationOnlyClosesAtEnd() {
		int[] closes = {0};
		Animation.AnimationListener listener = Dialog.onExitComplete(() -> closes[0]++);
		listener.onAnimationStart(null);
		listener.onAnimationRepeat(null);
		assertEquals(0, closes[0]);
		listener.onAnimationEnd(null);
		assertEquals(1, closes[0]);
	}

	public void testPresentationIgnoresAddedDisplay() throws Exception {
		int[] changes = {0};
		Display display = new Display();
		Presentation presentation = new Presentation(context, display) {
			@Override public void onDisplayChanged() { changes[0]++; }
			@Override public void onDisplayRemoved() { fail("Display still attached"); }
		};
		java.lang.reflect.Field field = Presentation.class.getDeclaredField("mDisplayListener");
		field.setAccessible(true);
		DisplayManager.DisplayListener listener = (DisplayManager.DisplayListener)field.get(presentation);
		listener.onDisplayAdded(display.getDisplayId() + 1);
		assertSame(display, presentation.getDisplay());
		assertEquals(0, changes[0]);
		listener.onDisplayChanged(display.getDisplayId());
		assertEquals(1, changes[0]);
	}
}
