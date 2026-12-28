// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Matrix;
import android.graphics.drawable.ColorDrawable;
import android.os.Bundle;
import android.os.Looper;
import android.view.SurfaceHolder;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.widget.ImageView;
import android.widget.ProgressBar;
import java.util.List;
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
}
