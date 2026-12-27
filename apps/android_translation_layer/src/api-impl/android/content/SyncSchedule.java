// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.accounts.Account;
import android.os.Bundle;
import android.os.Parcel;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.TimeUnit;

/* Per-package sync settings. The manager serializes access. Keep wall-clock
 * deadlines so a restart can pick up an overdue sync without replaying every
 * missed interval. The caller supplies the time for deterministic tests. */
final class SyncSchedule {
	static final long MIN_PERIOD = 15 * 60;
	private static final long FIRST_RETRY_MS = 30000;
	private static final long MAX_RETRY_MS = 60 * 60 * 1000;
	boolean master = true;
	final List<Settings> settings = new ArrayList<>();
	final List<Entry> entries = new ArrayList<>();

	static final class Settings {
		final Account account;
		final String authority;
		boolean automatic;
		int syncable = -1;
		long uploadAt;
		long delayUntil;
		long retryAt;
		long retryDelay;

		Settings(Account account, String authority) {
			this.account = account;
			this.authority = authority;
		}

		long readyAt() {
			return Math.max(delayUntil, retryAt);
		}

		void completed(SyncResult result, boolean retry, long now) {
			delayUntil = Math.max(0, TimeUnit.SECONDS.toMillis(result.delayUntil));
			if (delayUntil <= now)
				delayUntil = 0;
			if (retry) {
				retryDelay = retryDelay == 0 ? FIRST_RETRY_MS : Math.min(MAX_RETRY_MS, retryDelay * 2);
				retryAt = after(now, retryDelay);
			} else {
				retryAt = retryDelay = 0;
			}
		}
	}

	static long after(long now, long delay) {
		return now > Long.MAX_VALUE - delay ? Long.MAX_VALUE : now + delay;
	}

	static final class Entry {
		final PeriodicSync sync;
		long next;

		Entry(PeriodicSync sync, long next) {
			this.sync = sync;
			this.next = next;
		}

		void advance(long now) {
			next = after(now, TimeUnit.SECONDS.toMillis(sync.period));
		}
	}

	static void check(Account account, String authority) {
		if (account == null || authority == null || authority.isEmpty())
			throw new IllegalArgumentException("A sync needs an account and a nonempty authority");
	}

	Settings settings(Account account, String authority, boolean create) {
		check(account, authority);
		for (Settings s : settings)
			if (s.account.equals(account) && s.authority.equals(authority))
				return s;
		if (!create)
			return null;
		Settings s = new Settings(account, authority);
		settings.add(s);
		return s;
	}

	boolean enabled(Account account, String authority) {
		Settings s = settings(account, authority, false);
		return master && s != null && s.automatic && s.syncable != 0;
	}

	static boolean matches(Account account, String authority, Account other, String provider) {
		return (account == null || account.equals(other)) && (authority == null || authority.equals(provider));
	}

	boolean remove(Account account, String authority, Bundle extras) {
		check(account, authority);
		ContentResolver.validateSyncExtrasBundle(extras);
		return entries.removeIf(e -> matches(account, authority, e.sync.account, e.sync.authority)
		                       && PeriodicSync.syncExtrasEquals(e.sync.extras, extras));
	}

	void put(Account account, String authority, Bundle extras, long seconds, long flex, long now) {
		check(account, authority);
		ContentResolver.validateSyncExtrasBundle(extras);
		if (ContentResolver.invalidPeriodicExtras(extras))
			throw new IllegalArgumentException("Illegal extras were set for a periodic sync");
		long period = Math.max(MIN_PERIOD, seconds);
		remove(account, authority, extras);
		Entry entry = new Entry(new PeriodicSync(account, authority, extras, period,
		                        Math.max(0, Math.min(period, flex))), 0);
		entry.advance(now);
		entries.add(entry);
	}

	List<PeriodicSync> get(Account account, String authority) {
		check(account, authority);
		List<PeriodicSync> copies = new ArrayList<>();
		for (Entry e : entries)
			if (matches(account, authority, e.sync.account, e.sync.authority))
				copies.add(new PeriodicSync(e.sync));
		return copies;
	}

	byte[] save() {
		Parcel out = Parcel.obtain();
		try {
			out.writeInt(2);
			out.writeInt(master ? 1 : 0);
			out.writeInt(settings.size());
			for (Settings s : settings) {
				out.writeString(s.account.name);
				out.writeString(s.account.type);
				out.writeString(s.authority);
				out.writeInt(s.automatic ? 1 : 0);
				out.writeInt(s.syncable);
				out.writeLong(s.uploadAt);
				out.writeLong(s.delayUntil);
				out.writeLong(s.retryAt);
				out.writeLong(s.retryDelay);
			}
			out.writeInt(entries.size());
			for (Entry e : entries) {
				e.sync.writeToParcel(out, 0);
				out.writeLong(e.next);
			}
			return out.marshall();
		} finally {
			out.recycle();
		}
	}

	static SyncSchedule read(byte[] bytes) {
		SyncSchedule schedule = new SyncSchedule();
		Parcel in = Parcel.obtain();
		try {
			in.unmarshall(bytes, 0, bytes.length);
			in.setDataPosition(0);
			int version = in.readInt();
			if (version != 1 && version != 2)
				throw new IllegalArgumentException("Unknown sync schedule version");
			schedule.master = in.readInt() != 0;
			for (int i = in.readInt(); i > 0; i--) {
				Account account = new Account(in.readString(), in.readString());
				Settings s = schedule.settings(account, in.readString(), true);
				s.automatic = in.readInt() != 0;
				s.syncable = in.readInt();
				if (version >= 2) {
					s.uploadAt = in.readLong();
					s.delayUntil = in.readLong();
					s.retryAt = in.readLong();
					s.retryDelay = in.readLong();
					if (s.uploadAt < 0 || s.delayUntil < 0 || s.retryAt < 0
					    || s.retryDelay < 0 || s.retryDelay > MAX_RETRY_MS)
						throw new IllegalArgumentException("Invalid saved sync deadline");
				}
			}
			for (int i = in.readInt(); i > 0; i--) {
				PeriodicSync sync = PeriodicSync.CREATOR.createFromParcel(in);
				check(sync.account, sync.authority);
				if (sync.period < MIN_PERIOD || ContentResolver.invalidPeriodicExtras(sync.extras))
					throw new IllegalArgumentException("Invalid saved sync");
				ContentResolver.validateSyncExtrasBundle(sync.extras);
				schedule.entries.add(new Entry(sync, in.readLong()));
			}
			return schedule;
		} finally {
			in.recycle();
		}
	}
}
