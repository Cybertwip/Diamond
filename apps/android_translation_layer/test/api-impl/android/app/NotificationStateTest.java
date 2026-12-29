// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.content.ComponentName;
import android.os.Parcel;
import android.os.VibrationEffect;
import junit.framework.TestCase;

public class NotificationStateTest extends TestCase {
	public void testUserChoicesSurviveCopiesAndParcels() {
		NotificationChannel channel = new NotificationChannel("locks", "Locks", 3);
		channel.setImportance(4);
		channel.setSound(null, null);
		channel.setVibrationEffect(VibrationEffect.createOneShot(50, 128));
		assertFalse(channel.hasUserSetSound());
		assertFalse(channel.hasUserSetImportance());
		channel.lockFields(NotificationChannel.USER_LOCKED_SOUND | NotificationChannel.USER_LOCKED_IMPORTANCE);
		NotificationChannel copy = channel.copy();
		channel.unlockFields(NotificationChannel.USER_LOCKED_SOUND);
		assertTrue(channel.hasUserSetImportance());
		assertFalse(channel.hasUserSetSound());
		assertFalse(channel.equals(copy));
		Parcel parcel = Parcel.obtain();
		try {
			copy.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			NotificationChannel restored = NotificationChannel.CREATOR.createFromParcel(parcel);
			assertTrue(restored.hasUserSetImportance());
			assertTrue(restored.hasUserSetSound());
			// ATL alternates off and on intervals, including the initial zero-length pause.
			assertTrue(java.util.Arrays.equals(new long[] { 0, 50 }, restored.getVibrationEffect().getAtlTimings()));
			assertEquals(128, restored.getVibrationEffect().getAtlAmplitudes(255)[1]);
			assertEquals(copy, restored);
			assertEquals(copy.hashCode(), restored.hashCode());
		} finally {
			parcel.recycle();
		}
	}

	public void testChannelSnapshotsAndConversationLookup() {
		NotificationManager manager = new NotificationManager();
		NotificationChannelGroup group = new NotificationChannelGroup("local-group", "Group");
		manager.createNotificationChannelGroup(group);
		try {
			NotificationChannel parent = new NotificationChannel("local-parent", "Messages", 4);
			parent.setGroup(group.getId());
			parent.setVibrationPattern(new long[] { 0, 80 });
			parent.lockFields(NotificationChannel.USER_LOCKED_IMPORTANCE);
			manager.createNotificationChannel(parent);
			parent.setImportance(1);
			parent.getVibrationPattern()[1] = 999;
			NotificationChannel saved = manager.getNotificationChannel(parent.getId());
			assertFalse(saved.hasUserSetImportance());
			assertEquals(4, saved.getImportance());
			assertEquals(80L, saved.getVibrationPattern()[1]);
			saved.setImportance(0);
			manager.getNotificationChannelGroup(group.getId()).getChannels().get(0).setImportance(0);
			assertEquals(4, manager.getNotificationChannel(parent.getId()).getImportance());
			NotificationChannel child = new NotificationChannel("local-child", "Thread", 2);
			child.setGroup(group.getId());
			child.setConversationId(parent.getId(), "thread");
			manager.createNotificationChannel(child);
			assertEquals(child.getId(), manager.getNotificationChannel(parent.getId(), "thread").getId());
			assertEquals(parent.getId(), manager.getNotificationChannel(parent.getId(), "other").getId());
		} finally {
			manager.deleteNotificationChannelGroup(group.getId());
		}
		assertNull(manager.getNotificationChannel("local-child"));
		assertNull(manager.getNotificationChannel("local-parent"));
	}

	public void testSpecialAccessAndBackendCapabilities() {
		NotificationManager manager = new NotificationManager();
		assertFalse(manager.isNotificationListenerAccessGranted(new ComponentName("example", "example.Listener")));
		assertFalse(manager.isNotificationPolicyAccessGranted());
		assertFalse(manager.canUseFullScreenIntent());
		assertFalse(manager.canPostPromotedNotifications());
		assertEquals(NotificationManager.BUBBLE_PREFERENCE_NONE, manager.getBubblePreference());
		assertFalse(manager.areBubblesAllowed());
		assertFalse(manager.areBubblesEnabled());
		try {
			manager.shouldHideSilentStatusBarIcons();
			fail();
		} catch (SecurityException expected) {}
		try {
			manager.matchesCallFilter(null);
			fail();
		} catch (NullPointerException expected) {}
	}

	public void testSummaryFallback() {
		Notification.Builder builder = new Notification.Builder(null, null);
		Notification.BigPictureStyle style = new Notification.BigPictureStyle(builder).setSummaryText("Summary");
		assertEquals("Summary", style.desktopText());
		builder.setContentText("Caption");
		assertEquals("Caption", style.desktopText());
	}
}
