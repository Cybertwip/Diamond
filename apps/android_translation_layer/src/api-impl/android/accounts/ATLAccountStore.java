// SPDX-License-Identifier: GPL-3.0-only
package android.accounts;

import android.os.Bundle;
import java.io.IOException;
import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.WeakHashMap;
import org.json.JSONException;
import org.json.JSONObject;

/** One store per keyring. Managers synchronize account changes and listener registration on it. */
abstract class ATLAccountStore {
	abstract String read(Account account, String key) throws IOException;
	abstract boolean write(Account account, String key, String value);
	abstract boolean delete(Account account);
	abstract String[] records();

	/* The marker is the only key read during enumeration. Older installations wrote an empty string.
	 * Store initial visibility in the marker so an account is never listed with half its grants. */
	static final class Entry {
		final String owner;
		final Map<String, Integer> overrides = new HashMap<>();

		Entry(String owner) {
			this.owner = owner;
		}

		String encode() {
			Map<String, Object> data = new HashMap<>();
			data.put("owner", owner);
			data.put("packages", overrides);
			return new JSONObject(data).toString();
		}

		static Entry decode(String marker) {
			if (marker == null)
				return null;
			if (marker.isEmpty())
				return new Entry("");
			try {
				JSONObject data = new JSONObject(marker);
				Entry entry = new Entry(data.getString("owner"));
				JSONObject packages = data.getJSONObject("packages");
				for (Iterator<String> keys = packages.keys(); keys.hasNext();) {
					String key = keys.next();
					int value = packages.getInt(key);
					if (value < AccountManager.VISIBILITY_VISIBLE || value > AccountManager.VISIBILITY_USER_MANAGED_NOT_VISIBLE)
						return null;
					entry.overrides.put(key, value);
				}
				return entry;
			} catch (JSONException invalid) {
				return null;
			}
		}
	}

	final WeakHashMap<AccountManager, Boolean> observers = new WeakHashMap<>();

	Map<Account, Entry> accounts(String type) {
		Map<Account, Entry> result = new LinkedHashMap<>();
		String[] records = records();
		for (int i = 0; i + 2 < records.length; i += 3) {
			if (records[i] == null || records[i].isEmpty() || records[i + 1] == null || records[i + 1].isEmpty()
			        || (type != null && !type.equals(records[i])))
				continue;
			Entry entry = Entry.decode(records[i + 2]);
			if (entry != null)
				result.put(new Account(records[i + 1], records[i]), entry);
		}
		return result;
	}

	String get(Account account, String key) {
		try {
			return read(account, key);
		} catch (IOException unavailable) {
			// The keyring logged the error. Only non-destructive reads may treat it as absent.
			return null;
		}
	}

	Entry entry(Account account) {
		if (account == null)
			throw new IllegalArgumentException("account is null");
		return Entry.decode(get(account, "account"));
	}

	/* Keep the existing key indexes so accounts from older builds can also be renamed. */
	synchronized boolean setIndexed(Account account, String index, String prefix, String key, String value) {
		try {
			if (value != null) {
				String keys = read(account, index);
				if (keys == null || keys.isEmpty()) {
					if (!write(account, index, key))
						return false;
				} else if (!("\n" + keys + "\n").contains("\n" + key + "\n")
				        && !write(account, index, keys + "\n" + key)) {
					return false;
				}
			}
			return write(account, prefix + key, value);
		} catch (IOException unavailable) {
			return false;
		}
	}

	boolean add(Account account, Entry entry, String password, Bundle extras) {
		try {
			if (read(account, "account") != null)
				return false;
		} catch (IOException unavailable) {
			return false;
		}
		boolean added = false;
		try {
			if (password != null && !write(account, "password", password))
				return false;
			if (extras != null) {
				for (String key : extras.keySet()) {
					if (!setIndexed(account, "userdatakeys", "userdata:", key, extras.getString(key)))
						return false;
				}
			}
			added = write(account, "account", entry.encode());
			return added;
		} finally {
			if (!added)
				delete(account);
		}
	}

	private boolean copyIndexed(Account from, Account to, String index, String prefix) throws IOException {
		String keys = read(from, index);
		if (keys == null || keys.isEmpty())
			return true;
		for (String key : keys.split("\n")) {
			String value = read(from, prefix + key);
			if (value != null && !write(to, prefix + key, value))
				return false;
		}
		return write(to, index, keys);
	}

	boolean rename(Account from, Account to, Entry entry) {
		boolean copying = false, moved = false;
		try {
			if (read(to, "account") != null)
				return false;
			copying = true;
			String password = read(from, "password");
			moved = (password == null || write(to, "password", password))
			        && write(to, "previousname", from.name)
			        && copyIndexed(from, to, "userdatakeys", "userdata:")
			        && copyIndexed(from, to, "authtokentypes", "authtoken:")
			        && write(to, "account", entry.encode())
			        && delete(from);
			return moved;
		} catch (IOException unavailable) {
			return false;
		} finally {
			if (copying && !moved)
				delete(to);
		}
	}
}
