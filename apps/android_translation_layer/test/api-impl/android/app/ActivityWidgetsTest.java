// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.IBinder;
import android.os.Looper;
import android.view.View;
import android.widget.ListView;
import junit.framework.TestCase;

public class ActivityWidgetsTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testListCallbacksAndEmptySelection() {
		Context context = ATLLoadedApp.getPrimaryApplication().getApplication();
		ListView list = new ListView(context);
		View empty = new View(context);
		long[] clicked = {-1, -1};
		ListActivity activity = new ListActivity() {
			@SuppressWarnings("unchecked")
			@Override public <T extends View> T findViewById(int id) {
				if (id == android.R.id.list) return (T)list;
				if (id == android.R.id.empty) return (T)empty;
				return null;
			}
			@Override protected void onListItemClick(ListView parent, View view, int position, long id) {
				assertSame(list, parent);
				clicked[0] = position;
				clicked[1] = id;
			}
		};
		activity.onContentChanged();
		assertSame(empty, list.getEmptyView());
		assertEquals(list.getSelectedItemPosition(), activity.getSelectedItemPosition());
		assertEquals(list.getSelectedItemId(), activity.getSelectedItemId());
		list.getOnItemClickListener().onItemClick(list, empty, 3, 15);
		assertEquals(3L, clicked[0]);
		assertEquals(15L, clicked[1]);
	}

	public void testServiceUsesOnlyDeclaredForegroundTypes() {
		Service service = new Service() {
			@Override public IBinder onBind(Intent intent) { return null; }
		};
		int media = ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK;
		int both = media | ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC;
		service.atlSetManifestForegroundTypes(both);
		assertEquals(0, service.getForegroundServiceType());
		NotificationManager nm = new NotificationManager();
		String channel = "disabled-service-test";
		nm.createNotificationChannel(new NotificationChannel(channel, "Test", NotificationManager.IMPORTANCE_NONE));
		try {
			Notification n = new Notification.Builder(null, channel).build();
			service.startForeground(17, n);
			assertEquals(both, service.getForegroundServiceType());
			service.startForeground(17, n, media);
			try { service.startForeground(17, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA); fail(); }
			catch (IllegalArgumentException expected) {}
			assertEquals(media, service.getForegroundServiceType());
			service.stopForeground(true);
			assertEquals(0, service.getForegroundServiceType());
		} finally {
			service.atl_destroy();
			nm.deleteNotificationChannel(channel);
		}
	}

	public void testDatePickerDialogRestoresLeapDayBeforeFirstShow() {
		Context context = ATLLoadedApp.getPrimaryApplication().getApplication();
		DatePickerDialog dialog = new DatePickerDialog(context, null, 2024, 1, 29);
		android.os.Bundle state = dialog.onSaveInstanceState();
		dialog.updateDate(2025, 3, 15);
		assertEquals(2025, dialog.getDatePicker().getYear());
		dialog.onRestoreInstanceState(state);
		assertEquals(2024, dialog.getDatePicker().getYear());
		assertEquals(1, dialog.getDatePicker().getMonth());
		assertEquals(29, dialog.getDatePicker().getDayOfMonth());
	}
}
