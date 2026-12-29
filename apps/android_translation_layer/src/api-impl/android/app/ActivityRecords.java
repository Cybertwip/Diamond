// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.os.UserHandle;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.Executor;
import java.util.function.Consumer;

/** One ATL process has one application window. GTK owns the stack. This is its
 * queryable lifecycle state, including the original intent even after setIntent(). */
final class ActivityRecords {
	private final ArrayList<Activity> stack = new ArrayList<>();
	private Intent base;
	private int taskId;
	private ApplicationStartInfo start;
	private boolean fullyDrawn;
	private final Map<Consumer<ApplicationStartInfo>, Executor> listeners = new LinkedHashMap<>();

	synchronized void created(Activity activity, int id, int launchMode, String processName) {
		if (stack.isEmpty()) {
			taskId = id;
			base = activity.intent == null ? new Intent() : new Intent(activity.intent);
			if (base.getComponent() == null) base.setComponent(activity.component);
		}
		stack.add(activity);
		activity.refreshLockFlag(stack.size() > 1 ? stack.get(stack.size() - 2) : null);
		if (start == null) {
			// ActivityInfo and ApplicationStartInfo assign different numbers to these modes.
			int mode = launchMode == ActivityInfo.LAUNCH_SINGLE_TASK ? ApplicationStartInfo.LAUNCH_MODE_SINGLE_TASK
			    : launchMode == ActivityInfo.LAUNCH_SINGLE_INSTANCE ? ApplicationStartInfo.LAUNCH_MODE_SINGLE_INSTANCE
			    : launchMode;
			start = new ApplicationStartInfo(base, mode, processName);
		}
	}

	synchronized void resumed(Activity activity) {
		int index = indexOf(activity);
		if (index >= 0 && index != stack.size() - 1) {
			stack.remove(index);
			stack.add(activity);
			refreshLockFlags();
		}
	}

	synchronized void refreshLockFlags() {
		Activity below = null;
		for (Activity current : stack) {
			current.refreshLockFlag(below);
			below = current;
		}
	}

	private int indexOf(Activity activity) {
		for (int i = stack.size() - 1; i >= 0; i--)
			if (stack.get(i) == activity) return i;
		return -1;
	}

	synchronized void destroyed(Activity activity) {
		int index = indexOf(activity);
		if (index >= 0) {
			stack.remove(index);
			if (index < stack.size()) refreshLockFlags();
		}
		if (stack.isEmpty()) base = null;
	}

	synchronized Activity top(int id) {
		return id == taskId && !stack.isEmpty() ? stack.get(stack.size() - 1) : null;
	}

	synchronized Integer currentId() { return stack.isEmpty() ? null : taskId; }

	synchronized void exclude(int id, boolean exclude) {
		if (top(id) == null) return;
		if (exclude) base.addFlags(Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS);
		else base.removeFlags(Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS);
	}

	synchronized boolean describe(TaskInfo info, int id, boolean includeExcluded) {
		Activity current = top(id);
		if (current == null || (!includeExcluded && (base.getFlags() & Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS) != 0))
			return false;
		info.baseIntent = new Intent(base);
		info.baseActivity = base.getComponent();
		info.topActivity = current.component;
		info.numActivities = stack.size();
		info.taskId = id;
		info.userId = UserHandle.myUserId();
		info.isRunning = true;
		info.isVisible = current.atlWindowVisible();
		ActivityManager.TaskDescription description = current.atlTaskDescription;
		info.taskDescription = description == null ? null : new ActivityManager.TaskDescription(description);
		return true;
	}

	synchronized ApplicationStartInfo snapshot() {
		return start == null ? null : new ApplicationStartInfo(start);
	}

	synchronized void fullyDrawn() {
		if (start == null || fullyDrawn) return;
		fullyDrawn = true;
		if (start.getStartupState() == ApplicationStartInfo.STARTUP_STATE_FIRST_FRAME_DRAWN)
			start.getStartupTimestamps().put(ApplicationStartInfo.START_TIMESTAMP_FULLY_DRAWN, System.nanoTime());
	}

	void firstFrame(long time) {
		Map<Consumer<ApplicationStartInfo>, Executor> pending;
		synchronized (this) {
			if (start == null || start.getStartupState() != ApplicationStartInfo.STARTUP_STATE_STARTED) return;
			start.frameDrawn(time);
			if (fullyDrawn) start.getStartupTimestamps().put(ApplicationStartInfo.START_TIMESTAMP_FULLY_DRAWN, time);
			if (listeners.isEmpty()) return;
			pending = new LinkedHashMap<>(listeners);
			listeners.clear();
		}
		for (Map.Entry<Consumer<ApplicationStartInfo>, Executor> item : pending.entrySet())
			deliver(item.getValue(), item.getKey());
	}

	void listen(Executor executor, Consumer<ApplicationStartInfo> callback) {
		synchronized (this) {
			if (start == null || start.getStartupState() == ApplicationStartInfo.STARTUP_STATE_STARTED) {
				listeners.put(callback, executor);
				return;
			}
		}
		deliver(executor, callback);
	}

	private void deliver(Executor executor, Consumer<ApplicationStartInfo> callback) {
		ApplicationStartInfo copy = snapshot();
		try {
			executor.execute(() -> callback.accept(copy));
		} catch (java.util.concurrent.RejectedExecutionException ignored) {
			// An activity may have shut down its executor while the frame was being composed.
		}
	}

	synchronized void remove(Consumer<ApplicationStartInfo> callback) { listeners.remove(callback); }
}
