package android.content.pm;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentSender;
import android.os.Process;
import android.text.TextUtils;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.ConcurrentHashMap;

/* A process may host several APKs. Keep published state per package, shared
 * by that package's contexts, without retaining any Activity or Context. */
public class ShortcutManager {
	public static final int FLAG_MATCH_MANIFEST = 1 << 0;
	public static final int FLAG_MATCH_DYNAMIC = 1 << 1;
	public static final int FLAG_MATCH_PINNED = 1 << 2;
	public static final int FLAG_MATCH_CACHED = 1 << 3;

	private static final class Store {
		final Map<String, ShortcutInfo> manifest = new LinkedHashMap<>();
		Map<String, ShortcutInfo> dynamic = new LinkedHashMap<>();
		ComponentName launcher;
		boolean loaded;
	}

	private static final Map<String, Store> stores = new ConcurrentHashMap<>();
	private final Context context;
	private final Store store;

	public ShortcutManager() {
		this(android.app.ActivityThread.currentApplication());
	}

	/** @hide */
	public ShortcutManager(Context context) {
		this.context = Objects.requireNonNull(context);
		store = stores.computeIfAbsent(context.getPackageName(), ignored -> new Store());
	}

	private void loadManifest() {
		if (store.loaded)
			return;
		store.launcher = ShortcutManifest.load(context, store.manifest, getMaxShortcutCountPerActivity());
		store.loaded = true;
	}

	public List<ShortcutInfo> getShortcuts(int matchFlags) {
		List<ShortcutInfo> result = new ArrayList<>();
		synchronized (store) {
			if ((matchFlags & FLAG_MATCH_MANIFEST) != 0) {
				loadManifest();
				for (ShortcutInfo shortcut : store.manifest.values())
					result.add(new ShortcutInfo(shortcut));
			}
			for (ShortcutInfo shortcut : store.dynamic.values()) {
				if (((matchFlags & FLAG_MATCH_DYNAMIC) != 0 && shortcut.isDynamic())
				    || ((matchFlags & FLAG_MATCH_PINNED) != 0 && shortcut.isPinned())
				    || ((matchFlags & FLAG_MATCH_CACHED) != 0 && shortcut.isCached()))
					result.add(new ShortcutInfo(shortcut));
			}
		}
		return result;
	}

	public List<ShortcutInfo> getDynamicShortcuts() { return getShortcuts(FLAG_MATCH_DYNAMIC); }
	public List<ShortcutInfo> getManifestShortcuts() { return getShortcuts(FLAG_MATCH_MANIFEST); }
	public List<ShortcutInfo> getPinnedShortcuts() { return getShortcuts(FLAG_MATCH_PINNED); }

	private void checkOwner(ShortcutInfo shortcut) {
		if (!context.getPackageName().equals(shortcut.getPackage()) || !Process.myUserHandle().equals(shortcut.getUserHandle()))
			throw new SecurityException("Shortcut belongs to another package or user");
		if (TextUtils.isEmpty(shortcut.getId()))
			throw new IllegalArgumentException("Shortcut ID must not be empty");
		if (shortcut.getActivity() != null && !context.getPackageName().equals(shortcut.getActivity().getPackageName()))
			throw new IllegalStateException("Shortcut activity belongs to another package");
	}

	private void checkMutable(String id) {
		if (TextUtils.isEmpty(id))
			throw new IllegalArgumentException("Shortcut ID must not be empty");
		if (store.manifest.containsKey(id))
			throw new IllegalArgumentException("Manifest shortcuts cannot be changed");
	}

	private static void checkComplete(ShortcutInfo shortcut) {
		if (TextUtils.isEmpty(shortcut.getShortLabel()) || shortcut.getIntent() == null)
			throw new IllegalArgumentException("A shortcut needs a short label and an intent");
		if (!shortcut.isEnabled())
			throw new IllegalArgumentException("Cannot publish a disabled shortcut");
	}

	private enum Change { REPLACE, ADD, UPDATE, PUSH }

	// Validate and rank a working set. Failed updates leave every published
	// shortcut (including timestamps and ranks) untouched.
	private boolean publish(List<ShortcutInfo> shortcuts, Change change) {
		Objects.requireNonNull(shortcuts);
		synchronized (store) {
			loadManifest();
			Map<String, ShortcutInfo> next = new LinkedHashMap<>();
			if (change != Change.REPLACE)
				for (ShortcutInfo value : store.dynamic.values())
					next.put(value.getId(), new ShortcutInfo(value));
			Map<String, Integer> changed = new HashMap<>();
			for (ShortcutInfo source : shortcuts) {
				checkOwner(source);
				String id = source.getId();
				checkMutable(id);
				ShortcutInfo value;
				if (change == Change.UPDATE) {
					value = next.get(id);
					if (value == null) continue;
					value.merge(source);
				} else {
					value = new ShortcutInfo(source);
				}
				checkComplete(value);
				ComponentName activity = value.getActivity() != null ? value.getActivity() : store.launcher;
				if (activity == null)
					throw new IllegalArgumentException("No launcher activity");
				int rank = value.getRank();
				if (rank == ShortcutInfo.RANK_NOT_SET && change == Change.PUSH)
					rank = 0;
				value.publish(activity, ShortcutInfo.FLAG_DYNAMIC, rank);
				next.put(id, value);
				changed.put(id, changed.size());
			}
			Map<ComponentName, List<ShortcutInfo>> groups = new LinkedHashMap<>();
			for (ShortcutInfo value : next.values())
				groups.computeIfAbsent(value.getActivity(), ignored -> new ArrayList<>()).add(value);
			next.clear();
			for (Map.Entry<ComponentName, List<ShortcutInfo>> group : groups.entrySet()) {
				List<ShortcutInfo> values = group.getValue();
				int limit = getMaxShortcutCountPerActivity();
				for (ShortcutInfo fixed : store.manifest.values())
					if (fixed.isEnabled() && group.getKey().equals(fixed.getActivity())) limit--;
				if (values.size() > limit && change != Change.PUSH)
					throw new IllegalArgumentException("Too many shortcuts for activity");
				values.sort(Comparator.comparingInt(ShortcutInfo::getRank)
				    .thenComparingInt(value -> changed.getOrDefault(value.getId(), Integer.MAX_VALUE)));
				for (int rank = 0; rank < Math.min(values.size(), limit); rank++) {
					ShortcutInfo value = values.get(rank);
					value.setRank(rank);
					next.put(value.getId(), value);
				}
			}
			store.dynamic = next;
		}
		return true;
	}

	public boolean setDynamicShortcuts(List<ShortcutInfo> shortcuts) {
		return publish(shortcuts, Change.REPLACE);
	}

	public boolean addDynamicShortcuts(List<ShortcutInfo> shortcuts) {
		return publish(shortcuts, Change.ADD);
	}

	public boolean updateShortcuts(List<ShortcutInfo> shortcuts) {
		return publish(shortcuts, Change.UPDATE);
	}

	public void pushDynamicShortcut(ShortcutInfo shortcut) {
		publish(Collections.singletonList(shortcut), Change.PUSH);
	}

	public void removeAllDynamicShortcuts() {
		synchronized (store) {
			store.dynamic.clear();
		}
	}

	public void removeLongLivedShortcuts(List<String> ids) {
		removeDynamicShortcuts(ids);
	}

	public void removeDynamicShortcuts(List<String> ids) {
		synchronized (store) {
			loadManifest();
			for (String id : ids) checkMutable(id);
			for (String id : ids) store.dynamic.remove(id);
			Map<ComponentName, Integer> counts = new HashMap<>();
			for (ShortcutInfo value : store.dynamic.values()) {
				int rank = counts.getOrDefault(value.getActivity(), 0);
				value.setRank(rank);
				counts.put(value.getActivity(), rank + 1);
			}
		}
	}

	public void disableShortcuts(List<String> ids) {
		disableShortcuts(ids, null);
	}

	public void disableShortcuts(List<String> ids, CharSequence disabledMessage) {
		// Only pinned or system-cached shortcuts survive disabling. Neither
		// backing service is available to an ATL app.
		removeDynamicShortcuts(ids);
	}

	public void enableShortcuts(List<String> ids) {
		synchronized (store) {
			loadManifest();
			for (String id : ids) checkMutable(id);
			for (String id : ids) {
				ShortcutInfo value = store.dynamic.get(id);
				if (value != null && !value.isEnabled())
					value.setDisabled(false, null);
			}
		}
	}

	public void reportShortcutUsed(String shortcutId) {
		Objects.requireNonNull(shortcutId);
		synchronized (store) {
			loadManifest();
			if (!store.dynamic.containsKey(shortcutId) && !store.manifest.containsKey(shortcutId))
				return;
		}
		android.app.usage.UsageStatsManager.atlReportShortcut(context, shortcutId);
	}

	// A desktop launcher cannot approve an Android pin request.
	public boolean isRequestPinShortcutSupported() { return false; }

	public boolean requestPinShortcut(ShortcutInfo shortcut, IntentSender resultIntent) {
		checkOwner(shortcut);
		if (!shortcut.isEnabled())
			throw new IllegalArgumentException("Cannot pin a disabled shortcut");
		return false;
	}

	public Intent createShortcutResultIntent(ShortcutInfo shortcut) {
		checkOwner(shortcut);
		if (!shortcut.isEnabled())
			throw new IllegalArgumentException("Cannot pin a disabled shortcut");
		return null;
	}

	public int getMaxShortcutCountPerActivity() { return 15; }
	public boolean isRateLimitingActive() { return false; }

	public int getIconMaxWidth() {
		return (int)(96 * context.getResources().getDisplayMetrics().density);
	}

	public int getIconMaxHeight() { return getIconMaxWidth(); }
}
