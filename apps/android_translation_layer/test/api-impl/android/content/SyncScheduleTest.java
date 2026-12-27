// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.accounts.Account;
import android.os.Bundle;
import junit.framework.TestCase;

public class SyncScheduleTest extends TestCase {
	private final Account account = new Account("one", "example");
	private final Account other = new Account("two", "example");
	private final SyncSchedule schedule = new SyncSchedule();

	public void testMinimumPeriodAndSaturatingDeadline() {
		schedule.put(account, "inbox", new Bundle(), 30, 1000, 500);
		SyncSchedule.Entry entry = schedule.entries.get(0);
		assertEquals(900, entry.sync.period);
		assertEquals(900, entry.sync.flexTime);
		assertEquals(900500, entry.next);
		entry.advance(5000000);
		assertEquals(5900000, entry.next);
		schedule.put(account, "inbox", new Bundle(), Long.MAX_VALUE, -1, 12);
		assertEquals(1, schedule.entries.size());
		assertEquals(Long.MAX_VALUE, schedule.entries.get(0).next);
		assertEquals(0, schedule.entries.get(0).sync.flexTime);
	}

	public void testIdentityAndDefensiveCopies() {
		Bundle original = new Bundle();
		original.putInt("page", 23);
		original.putString("filter", null);
		schedule.put(account, "inbox", original, 3600, 3, 10);
		original.putInt("page", 24);
		schedule.put(account, "inbox", original, 3600, 3, 10);
		Bundle copy = schedule.get(account, "inbox").get(0).extras;
		assertEquals(23, copy.getInt("page"));
		copy.clear();
		Bundle match = new Bundle();
		match.putString("filter", null);
		match.putInt("page", 23);
		schedule.put(account, "inbox", match, 7200, 5, 20);
		assertEquals(2, schedule.get(account, "inbox").size());
		assertFalse(schedule.remove(other, "inbox", match));
		assertFalse(schedule.remove(account, "sent", match));
		assertTrue(schedule.remove(account, "inbox", match));
		assertFalse(schedule.remove(account, "inbox", match));
		assertEquals(24, schedule.get(account, "inbox").get(0).extras.getInt("page"));
	}

	public void testSettingsAndParcelRoundTrip() {
		assertFalse(schedule.enabled(account, "inbox"));
		SyncSchedule.Settings s = schedule.settings(account, "inbox", true);
		s.automatic = true;
		s.syncable = 0;
		assertFalse(schedule.enabled(account, "inbox"));
		s.syncable = 1;
		assertTrue(schedule.enabled(account, "inbox"));
		schedule.master = false;
		Bundle extras = new Bundle();
		extras.putParcelable("owner", other);
		extras.putBoolean("upload", true);
		schedule.put(account, "inbox", extras, 3600, 120, 4567);
		SyncSchedule restored = SyncSchedule.read(schedule.save());
		assertFalse(restored.enabled(account, "inbox"));
		restored.master = true;
		assertTrue(restored.enabled(account, "inbox"));
		assertFalse(restored.enabled(other, "inbox"));
		assertEquals(3604567L, restored.entries.get(0).next);
		PeriodicSync copy = restored.get(account, "inbox").get(0);
		assertEquals(120, copy.flexTime);
		assertEquals(other, copy.extras.get("owner"));
		assertEquals(schedule.get(account, "inbox").get(0), copy);
	}

	public void testRejectsInvalidInputBeforeChangingSchedule() {
		for (String key : new String[] {ContentResolver.SYNC_EXTRAS_MANUAL, ContentResolver.SYNC_EXTRAS_DO_NOT_RETRY,
		     ContentResolver.SYNC_EXTRAS_IGNORE_BACKOFF, ContentResolver.SYNC_EXTRAS_IGNORE_SETTINGS,
		     ContentResolver.SYNC_EXTRAS_INITIALIZE, ContentResolver.SYNC_EXTRAS_EXPEDITED,
		     ContentResolver.SYNC_EXTRAS_SCHEDULE_AS_EXPEDITED_JOB}) {
			Bundle extras = new Bundle();
			extras.putBoolean(key, true);
			assertRejected(account, "inbox", extras);
		}
		Bundle nested = new Bundle();
		nested.putBundle("bad", new Bundle());
		assertRejected(account, "inbox", nested);
		assertRejected(null, "inbox", new Bundle());
		assertRejected(account, "", new Bundle());
		assertRejected(account, "inbox", null);
		assertTrue(schedule.entries.isEmpty());
	}

	private void assertRejected(Account a, String authority, Bundle extras) {
		try {
			schedule.put(a, authority, extras, 2000, 0, 0);
			fail("invalid periodic sync");
		} catch (IllegalArgumentException expected) {
		}
	}
}
