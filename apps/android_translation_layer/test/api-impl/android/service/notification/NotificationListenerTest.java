// SPDX-License-Identifier: GPL-3.0-only
package android.service.notification;

import android.app.Notification;
import android.app.NotificationManager;
import android.content.ComponentName;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.IBinder;
import android.os.UserHandle;
import android.service.notification.NotificationListenerService.Filter;
import android.service.notification.NotificationListenerService.Ranking;
import android.service.notification.NotificationListenerService.RankingMap;
import java.util.Collections;
import junit.framework.TestCase;

public class NotificationListenerTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	private static StatusBarNotification item(String pkg, UserHandle user, int id, int priority) {
		Notification n = new Notification.Builder(null, null).setPriority(priority).setContentText("Body").build();
		n.extras.putParcelable("detail", new Bundle());
		return new StatusBarNotification(pkg, pkg, id, "tag", 10000, 1, n, user, null, id);
	}

	public void testBindingAloneCannotReadOrControlNotifications() throws Exception {
		NotificationListenerService listener = new NotificationListenerService() {
			@Override public void onListenerConnected() { fail(); }
			@Override public void onNotificationPosted(StatusBarNotification item) { fail(); }
		};
		assertFalse(listener.isBound());
		IBinder binder = listener.onBind(new Intent(NotificationListenerService.SERVICE_INTERFACE));
		assertSame(binder, listener.onBind(null));
		assertEquals("android.service.notification.INotificationListener", binder.getInterfaceDescriptor());
		assertTrue(listener.isBound());
		NotificationListenerService.requestRebind(new ComponentName("example", "example.Listener"));
		assertFalse(listener.atlApproved());
		assertNull(listener.getActiveNotifications());
		assertNull(listener.getSnoozedNotifications());
		assertNull(listener.getCurrentRanking());
		listener.requestListenerHints(NotificationListenerService.HINT_HOST_DISABLE_EFFECTS);
		listener.requestInterruptionFilter(NotificationManager.INTERRUPTION_FILTER_ALL);
		assertEquals(0, listener.getCurrentListenerHints());
		assertEquals(NotificationManager.INTERRUPTION_FILTER_UNKNOWN, listener.getCurrentInterruptionFilter());
		listener.cancelAllNotifications();
		listener.snoozeNotification("missing", 1L);
		listener.setNotificationsShown(new String[] { "missing" });
		listener.requestUnbind();
		listener.onDestroy();
		assertFalse(listener.isBound());
	}

	public void testProviderRequiresPolicyAccess() throws Exception {
		ConditionProviderService provider = new ConditionProviderService() {
			public void onConnected() { fail(); }
			public void onSubscribe(Uri id) { fail(); }
			public void onUnsubscribe(Uri id) { fail(); }
		};
		IBinder binder = provider.onBind(null);
		assertSame(binder, provider.onBind(null));
		assertEquals("android.service.notification.IConditionProvider", binder.getInterfaceDescriptor());
		ConditionProviderService.requestRebind(new ComponentName("example", "example.Provider"));
		provider.notifyCondition(new Condition(Uri.parse("condition://example/1"), "One", Condition.STATE_TRUE));
		assertFalse(provider.isBound());
		provider.requestUnbind();
	}

	public void testKeyOrderIsolationAndLightTrim() {
		StatusBarNotification a = item("pkg", UserHandle.OWNER, 1, 0);
		StatusBarNotification b = item("pkg", UserHandle.OWNER, 2, 0);
		StatusBarNotification foreign = item("other", UserHandle.OWNER, 3, 0);
		StatusBarNotification otherUser = item("pkg", new UserHandle(10), 4, 0);
		StatusBarNotification[] items = { a, b, foreign, otherUser };
		Filter filter = new Filter("pkg", UserHandle.OWNER, null);
		StatusBarNotification[] light = filter.select(items,
		    new String[] { b.getKey(), "missing", foreign.getKey(), otherUser.getKey(), a.getKey() },
		    NotificationListenerService.TRIM_LIGHT);
		assertEquals(2, light.length);
		assertEquals(2, light[0].getId());
		assertEquals(1, light[1].getId());
		assertEquals("Body", light[0].getNotification().extras.getCharSequence(Notification.EXTRA_TEXT));
		assertFalse(light[0].getNotification().extras.containsKey("detail"));
		assertTrue(b.getNotification().extras.containsKey("detail"));
		StatusBarNotification[] full = filter.select(items, null, NotificationListenerService.TRIM_FULL);
		assertEquals(2, full.length);
		assertNotSame(a.getNotification(), full[0].getNotification());
		assertTrue(full[0].getNotification().extras.containsKey("detail"));
		assertEquals(0, filter.select(items, new String[0], 0).length);
	}

	public void testRankingAndManifestFilters() {
		StatusBarNotification low = item("pkg", UserHandle.OWNER, 1, Notification.PRIORITY_MIN);
		StatusBarNotification high = item("pkg", UserHandle.OWNER, 2, Notification.PRIORITY_HIGH);
		StatusBarNotification[] items = { high, low, item("other", UserHandle.OWNER, 3, 0) };
		Filter all = new Filter("pkg", UserHandle.OWNER, null);
		RankingMap ranks = all.ranking(items, NotificationManager.INTERRUPTION_FILTER_NONE, 0);
		assertEquals(2, ranks.getOrderedKeys().length);
		assertEquals(high.getKey(), ranks.getOrderedKeys()[0]);
		Ranking rank = new Ranking();
		assertTrue(ranks.getRanking(low.getKey(), rank));
		assertEquals(1, rank.getRank());
		assertTrue(rank.isAmbient());
		assertFalse(rank.matchesInterruptionFilter());
		assertTrue(all.migrate(NotificationListenerService.FLAG_FILTER_TYPE_ALERTING, null));
		assertFalse(all.migrate(0, null));
		assertFalse(all.accepts(low));
		assertTrue(all.accepts(high));
		Bundle metadata = new Bundle();
		metadata.putString(NotificationListenerService.META_DATA_DEFAULT_FILTER_TYPES, "alerting|silent");
		metadata.putString(NotificationListenerService.META_DATA_DISABLED_FILTER_TYPES, "2,8");
		Filter restricted = new Filter("pkg", UserHandle.OWNER, metadata);
		assertFalse(restricted.accepts(high));
		assertTrue(restricted.accepts(low));
		assertTrue(restricted.migrate(15, Collections.singletonList("pkg")));
		assertFalse(restricted.accepts(low));
	}

	public void testPostedAndRemovedCallbacksUseIndependentPayloads() {
		StatusBarNotification source = item("pkg", UserHandle.OWNER, 7, 0);
		Filter filter = new Filter("pkg", UserHandle.OWNER, null);
		RankingMap active = filter.ranking(new StatusBarNotification[] { source },
		    NotificationManager.INTERRUPTION_FILTER_ALL, 0);
		RankingMap empty = new RankingMap(new Ranking[0]);
		int[] callbacks = new int[2];
		NotificationListenerService listener = new NotificationListenerService() {
			@Override public void onNotificationPosted(StatusBarNotification item, RankingMap ranking) {
				assertSame(active, ranking);
				assertNotSame(source, item);
				assertTrue(item.getNotification().extras.containsKey("detail"));
				item.getNotification().extras.clear();
				callbacks[0]++;
			}

			@Override public void onNotificationRemoved(StatusBarNotification item, RankingMap ranking, int reason) {
				assertSame(empty, ranking);
				assertEquals(REASON_TIMEOUT, reason);
				assertFalse(item.getNotification().extras.containsKey("detail"));
				assertEquals("Body", item.getNotification().extras.getCharSequence(Notification.EXTRA_TEXT));
				callbacks[1]++;
			}
		};
		listener.deliver(source, 0, NotificationListenerService.TRIM_FULL, active);
		listener.deliver(source, NotificationListenerService.REASON_TIMEOUT, NotificationListenerService.TRIM_FULL, empty);
		assertEquals(1, callbacks[0]);
		assertEquals(1, callbacks[1]);
		assertTrue(source.getNotification().extras.containsKey("detail"));
	}
}
