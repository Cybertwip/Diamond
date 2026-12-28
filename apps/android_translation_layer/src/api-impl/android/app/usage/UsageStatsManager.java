package android.app.usage;

import android.app.Activity;
import android.app.ActivityThread;
import android.app.usage.UsageEvents.Event;
import android.content.ComponentName;
import android.content.Context;
import android.content.LocusId;
import android.content.pm.PackageManager;
import android.os.UserHandle;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Objects;
import java.util.Set;
import java.util.List;

public class UsageStatsManager {
	/* AOSP UsageStatsManager standby buckets */
	public static final int STANDBY_BUCKET_EXEMPTED = 5;
	public static final int STANDBY_BUCKET_ACTIVE = 10;
	public static final int STANDBY_BUCKET_WORKING_SET = 20;
	public static final int STANDBY_BUCKET_FREQUENT = 30;
	public static final int STANDBY_BUCKET_RARE = 40;
	public static final int STANDBY_BUCKET_RESTRICTED = 45;
	public static final int STANDBY_BUCKET_NEVER = 50;

	/* AOSP asks AppStandbyController; an app ATL runs is in use, which is the active bucket */
	public int getAppStandbyBucket() {
		return STANDBY_BUCKET_ACTIVE;
	}

	// Retain recent events for the lifetime of this process. Snapshots never expose the
	// shared records and only events for the caller's package are available without usage access.
	private static final ArrayDeque<Event> history = new ArrayDeque<>();
	private static final int HISTORY_LIMIT = 4096;
	private final Context context;

	public UsageStatsManager() {
		this(android.app.ActivityThread.currentApplication());
	}

	/** @hide */
	public UsageStatsManager(Context context) {
		this.context = context;
	}

	private static void append(Event event) {
		synchronized (history) {
			if (history.size() == HISTORY_LIMIT) history.removeFirst();
			history.addLast(event);
		}
	}

	/** @hide */
	public static void atlReportActivity(Activity activity, int type, LocusId locusId) {
		ComponentName name = activity.getComponentName();
		if (name == null || !name.getPackageName().equals(android.atl.ATLLoadedApp.getPrimaryApplication().pkg.packageName))
			return;
		Event event = new Event(type, System.currentTimeMillis());
		event.mInstanceId = System.identityHashCode(activity);
		event.mPackage = name.getPackageName();
		event.mClass = name.getClassName();
		if (type == Event.LOCUS_ID_SET && locusId != null) event.mLocusId = locusId.getId();
		append(event);
	}

	/** @hide */
	public static void atlReportShortcut(Context context, String id) {
		String publisher = context.getPackageName();
		if (!publisher.equals(android.atl.ATLLoadedApp.getPrimaryApplication().pkg.packageName)) return;
		Event event = new Event(Event.SHORTCUT_INVOCATION, System.currentTimeMillis());
		event.mPackage = publisher;
		event.mShortcutId = id;
		append(event);
	}

	private UsageEvents events(long begin, long end, Set<String> packages, int[] types, boolean self) {
		ArrayList<Event> result = new ArrayList<>();
		String caller = android.atl.ATLLoadedApp.getPrimaryApplication().pkg.packageName;
		if (!caller.equals(context.getPackageName())) return new UsageEvents();
		boolean shortcuts = self || ActivityThread.currentApplication().checkSelfPermission("android.permission.ACCESS_SHORTCUTS")
		    == PackageManager.PERMISSION_GRANTED;
		boolean locus = self || ActivityThread.currentApplication().checkSelfPermission("android.permission.ACCESS_LOCUS_ID_USAGE_STATS")
		    == PackageManager.PERMISSION_GRANTED;
		synchronized (history) {
			for (Event event : history) {
				if (event.mTimeStamp < begin || event.mTimeStamp >= end) continue;
				if (self && !caller.equals(event.mPackage)) continue;
				if (!packages.isEmpty() && !packages.contains(event.mPackage)) continue;
				if (!shortcuts && event.mEventType == Event.SHORTCUT_INVOCATION) continue;
				if (!locus && event.mEventType == Event.LOCUS_ID_SET) continue;
				if (types.length > 0) {
					boolean match = false;
					for (int type : types) if (type == event.mEventType) match = true;
					if (!match) continue;
				}
				result.add(new Event(event));
			}
		}
		result.sort((a, b) -> Long.compare(a.mTimeStamp, b.mTimeStamp));
		return new UsageEvents(result, null);
	}

	private boolean hasUsageAccess() {
		return ActivityThread.currentApplication().checkSelfPermission("android.permission.PACKAGE_USAGE_STATS")
		    == PackageManager.PERMISSION_GRANTED;
	}

	public static final int INTERVAL_DAILY = 0;
	public static final int INTERVAL_WEEKLY = 1;
	public static final int INTERVAL_MONTHLY = 2;
	public static final int INTERVAL_YEARLY = 3;
	public static final int INTERVAL_BEST = 4;

	public List<UsageStats> queryUsageStats(int intervalType, long beginTime, long endTime) {
		return Collections.emptyList();
	}

	public UsageEvents queryEvents(long beginTime, long endTime) {
		if (!hasUsageAccess()) return new UsageEvents();
		return events(beginTime, endTime, Collections.emptySet(), new int[0], false);
	}

	public UsageEvents queryEvents(UsageEventsQuery query) {
		Objects.requireNonNull(query);
		if (query.getUserId() != UserHandle.USER_NULL && query.getUserId() != UserHandle.myUserId())
			throw new SecurityException("Cannot query usage for another user");
		if (!hasUsageAccess()) return new UsageEvents();
		return events(query.getBeginTimeMillis(), query.getEndTimeMillis(), query.getPackageNames(),
		    query.getEventTypes(), false);
	}

	public UsageEvents queryEventsForSelf(long beginTime, long endTime) {
		return events(beginTime, endTime, Collections.emptySet(), new int[0], true);
	}

	/* AOSP: the service's answer, false when it has none (an app ATL runs is in use) */
	public boolean isAppInactive(String packageName) {
		return false;
	}
}
