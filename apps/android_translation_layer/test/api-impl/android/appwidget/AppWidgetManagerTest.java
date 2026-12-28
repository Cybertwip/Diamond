// SPDX-License-Identifier: GPL-3.0-only
package android.appwidget;

import android.atl.ATLLoadedApp;
import android.content.ComponentName;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.os.Bundle;
import android.os.Looper;
import android.os.Parcel;
import android.os.UserHandle;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.View;
import android.widget.RemoteViews;
import android.widget.TextView;
import java.util.Arrays;
import junit.framework.TestCase;

public class AppWidgetManagerTest extends TestCase {
	private static final ComponentName PROVIDER = new ComponentName("test.widget", "test.widget.Clock");
	private static final int HOME = AppWidgetProviderInfo.WIDGET_CATEGORY_HOME_SCREEN;
	private static final int LOCK = AppWidgetProviderInfo.WIDGET_CATEGORY_KEYGUARD;
	private AppWidgetManager manager;
	private Host first;
	private Host second;
	private Context context;
	private Intent broadcast;

	private static class Host extends AppWidgetHostView {
		RemoteViews current;
		int updates;
		int changed;

		Host(Context context) { super(context); }

		@Override public void updateAppWidget(RemoteViews views) {
			updates++;
			current = views;
		}

		@Override void viewDataChanged(int viewId) {
			changed = viewId;
		}
	}

	public static class Target extends View {
		int calls;

		Target(Context context) {
			super(context);
			setId(7);
		}

		public void setValue(int value) {
			calls++;
		}
	}

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		context = new ContextWrapper(ATLLoadedApp.getPrimaryApplication().getApplication()) {
			@Override public void sendBroadcast(Intent intent) {
				broadcast = intent;
			}
		};
		manager = AppWidgetManager.getInstance(context);
		AppWidgetProviderInfo info = new AppWidgetProviderInfo();
		info.provider = PROVIDER;
		info.widgetCategory = HOME | LOCK;
		first = new Host(context);
		second = new Host(context);
		first.setAppWidget(81, info);
		second.setAppWidget(82, info);
	}

	@Override protected void tearDown() {
		first.setAppWidget(0, null);
		second.setAppWidget(0, null);
		manager.removeWidgetPreview(PROVIDER, HOME | LOCK);
	}

	public void testOptionsAndBinding() {
		assertTrue(Arrays.equals(new int[] {81, 82}, manager.getAppWidgetIds(PROVIDER)));
		AppWidgetProviderInfo info = manager.getAppWidgetInfo(81);
		info.minWidth = 90;
		assertEquals(0, manager.getAppWidgetInfo(81).minWidth);
		Bundle dimensions = new Bundle();
		dimensions.putInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH, 80);
		manager.updateAppWidgetOptions(81, dimensions);
		dimensions.clear();
		dimensions.putInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, 120);
		first.updateAppWidgetOptions(dimensions);
		assertEquals(AppWidgetManager.ACTION_APPWIDGET_OPTIONS_CHANGED, broadcast.getAction());
		assertEquals(PROVIDER, broadcast.getComponent());
		Bundle result = manager.getAppWidgetOptions(81);
		assertEquals(80, result.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH));
		assertEquals(120, result.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT));
		result.clear();
		assertEquals(2, manager.getAppWidgetOptions(81).size());
		assertTrue(manager.getAppWidgetOptions(82).isEmpty());
		first.setAppWidget(83, info);
		assertNull(manager.getAppWidgetInfo(81));
		assertEquals(PROVIDER, manager.getAppWidgetInfo(83).provider);
		assertTrue(manager.getAppWidgetOptions(81).isEmpty());
	}

	public void testRejectCustomRemoteSetter() {
		RemoteViews views = new RemoteViews("test.widget", 1);
		views.setInt(7, "setValue", 42);
		Target target = new Target(context);
		try {
			roundTrip(views).reapply(context, target);
			fail("Custom setters must not be callable from a widget");
		} catch (RemoteViews.ActionException expected) {
			assertEquals(0, target.calls);
		}
	}

	public void testFullAndPartialUpdates() {
		RemoteViews partial = new RemoteViews("test.widget", 2);
		partial.setTextViewText(7, "42");
		manager.partiallyUpdateAppWidget(81, partial);
		assertEquals(0, first.updates);
		RemoteViews full = new RemoteViews("test.widget", 1);
		full.setBoolean(7, "setEnabled", false);
		full.setTextViewText(7, "12");
		manager.updateAppWidget(PROVIDER, full);
		assertEquals(1, first.updates);
		assertEquals(1, second.updates);
		manager.partiallyUpdateAppWidget(new int[] {81, 1000}, partial);
		assertEquals(1, first.current.getLayoutId());
		TextView target = new TextView(context);
		target.setId(7);
		int[] calls = {0};
		target.addTextChangedListener(new TextWatcher() {
			public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
			public void onTextChanged(CharSequence s, int start, int before, int count) { calls[0]++; }
			public void afterTextChanged(Editable s) {}
		});
		roundTrip(first.current).reapply(context, target);
		assertEquals(1, calls[0]);
		assertEquals("42", target.getText().toString());
		assertFalse(target.isEnabled());
		second.current.reapply(context, target);
		assertEquals(2, calls[0]);
		assertEquals("12", target.getText().toString());
		manager.notifyAppWidgetViewDataChanged(81, 27);
		assertEquals(27, first.changed);
		assertEquals(0, second.changed);
		manager.updateAppWidget(81, null);
		assertNull(first.current);
		assertNotNull(second.current);
	}

	public void testPreviewCategoriesAndParcel() {
		RemoteViews preview = new RemoteViews("test.widget", 17);
		preview.removeAllViewsExceptId(10, 11);
		preview.setViewPadding(15, 1, 2, 3, 4);
		assertTrue(manager.setWidgetPreview(PROVIDER, HOME | LOCK, preview));
		assertEquals(HOME | LOCK, manager.getAppWidgetInfo(82).generatedPreviewCategories);
		RemoteViews home = manager.getWidgetPreview(PROVIDER, null, HOME);
		assertNotSame(preview, home);
		assertEquals(17, roundTrip(home).getLayoutId());
		manager.removeWidgetPreview(PROVIDER, HOME);
		assertNull(manager.getWidgetPreview(PROVIDER, null, HOME));
		assertEquals(17, manager.getWidgetPreview(PROVIDER, null, HOME | LOCK).getLayoutId());
		assertNull(manager.getWidgetPreview(PROVIDER, UserHandle.ALL, LOCK));
		assertEquals(LOCK, manager.getAppWidgetInfo(82).generatedPreviewCategories);
	}

	private static RemoteViews roundTrip(RemoteViews original) {
		Parcel p = Parcel.obtain();
		try {
			original.writeToParcel(p, 0);
			p.setDataPosition(0);
			RemoteViews result = RemoteViews.CREATOR.createFromParcel(p);
			assertEquals(0, p.dataAvail());
			return result;
		} finally {
			p.recycle();
		}
	}
}
