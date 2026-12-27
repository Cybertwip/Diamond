// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.accounts.Account;
import android.os.Bundle;
import android.os.Parcel;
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
		s.uploadAt = 1234567;
		SyncResult deferred = new SyncResult();
		deferred.delayUntil = 2000;
		s.completed(deferred, true, 10000);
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
		SyncSchedule.Settings saved = restored.settings(account, "inbox", false);
		assertEquals(1234567L, saved.uploadAt);
		assertEquals(2000000L, saved.readyAt());
		assertEquals(40000L, saved.retryAt);
		saved.completed(new SyncResult(), true, 40000);
		assertEquals(100000L, saved.retryAt);
		assertFalse(restored.enabled(other, "inbox"));
		assertEquals(3604567L, restored.entries.get(0).next);
		PeriodicSync copy = restored.get(account, "inbox").get(0);
		assertEquals(120, copy.flexTime);
		assertEquals(other, copy.extras.get("owner"));
		assertEquals(schedule.get(account, "inbox").get(0), copy);
	}

	public void testPreviousScheduleSurvivesUpgrade() {
		Parcel parcel = Parcel.obtain();
		try {
			parcel.writeInt(1);
			parcel.writeInt(1);
			parcel.writeInt(1);
			parcel.writeString(account.name);
			parcel.writeString(account.type);
			parcel.writeString("inbox");
			parcel.writeInt(1);
			parcel.writeInt(1);
			parcel.writeInt(1);
			new PeriodicSync(account, "inbox", new Bundle(), 1800).writeToParcel(parcel, 0);
			parcel.writeLong(321000);
			SyncSchedule old = SyncSchedule.read(parcel.marshall());
			assertTrue(old.enabled(account, "inbox"));
			assertEquals(0L, old.settings(account, "inbox", false).uploadAt);
			assertEquals(0L, old.settings(account, "inbox", false).readyAt());
			assertEquals(321000L, old.entries.get(0).next);
			assertEquals(1800L, SyncSchedule.read(old.save()).entries.get(0).sync.period);
		} finally {
			parcel.recycle();
		}
	}

	public void testRetryLimitAndReset() {
		SyncSchedule.Settings s = schedule.settings(account, "inbox", true);
		for (int i = 0; i < 50; i++)
			s.completed(new SyncResult(), true, 500);
		assertEquals(3600500L, s.readyAt());
		SyncResult result = new SyncResult();
		result.delayUntil = Long.MAX_VALUE;
		s.completed(result, true, Long.MAX_VALUE - 10);
		assertEquals(Long.MAX_VALUE, s.readyAt());
		s.completed(new SyncResult(), false, 900);
		assertEquals(0L, s.readyAt());
		assertEquals(0L, s.retryDelay);
	}

	public void testResultRetryPolicyAndReset() {
		Bundle extras = new Bundle();
		SyncResult result = new SyncResult();
		assertFalse(ATLSyncManager.shouldRetry(result, extras));
		result.databaseError = true;
		assertFalse(ATLSyncManager.shouldRetry(result, extras));
		result.stats.numDeletes++;
		assertTrue(result.madeSomeProgress());
		assertTrue(ATLSyncManager.shouldRetry(result, extras));
		result.tooManyDeletions = true;
		assertFalse(result.madeSomeProgress());
		result.stats.numUpdates++;
		result.tooManyRetries = true;
		assertFalse(ATLSyncManager.shouldRetry(result, extras));
		result.clear();
		assertFalse(result.hasError());
		assertFalse(result.madeSomeProgress());
		assertEquals("", result.toDebugString());
		result.stats.numIoExceptions = 3;
		assertTrue(ATLSyncManager.shouldRetry(result, extras));
		assertEquals("x1I3", result.toDebugString());
		extras.putBoolean(ContentResolver.SYNC_EXTRAS_DO_NOT_RETRY, true);
		assertFalse(ATLSyncManager.shouldRetry(result, extras));
		assertTrue(ATLSyncManager.shouldRetry(SyncResult.ALREADY_IN_PROGRESS, extras));
		try {
			SyncResult.ALREADY_IN_PROGRESS.clear();
			fail("The shared busy result cannot be cleared");
		} catch (UnsupportedOperationException expected) {
		}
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
