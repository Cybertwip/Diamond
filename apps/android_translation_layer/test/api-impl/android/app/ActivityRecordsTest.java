// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.os.Looper;
import android.os.Parcel;
import java.util.ArrayList;
import java.util.function.Consumer;
import junit.framework.TestCase;

public class ActivityRecordsTest extends TestCase {
	private static Activity activity(String name) {
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		Activity a = new Activity();
		a.component = new ComponentName("test.app", "test.app." + name);
		a.intent = new Intent(Intent.ACTION_MAIN).setComponent(a.component);
		return a;
	}

	public void testChildExitsKeepStatusAndIndependentSnapshots() {
		ActivityManager manager = new ActivityManager();
		byte[] state = {1, 2};
		ActivityManager.atlProcessExited("test:worker", 876543, 42 << 8, state);
		state[0] = 3;
		ActivityManager.atlProcessExited("test:service", 876544, 9, null);
		ApplicationExitInfo latest = manager.getHistoricalProcessExitReasons(null, 0, 1).get(0);
		assertEquals(876544, latest.getPid());
		assertEquals(9, latest.getStatus());
		assertEquals(ApplicationExitInfo.REASON_SIGNALED, latest.getReason());
		ApplicationExitInfo first = manager.getHistoricalProcessExitReasons(null, 876543, 0).get(0);
		assertEquals(42, first.getStatus());
		assertEquals(ApplicationExitInfo.REASON_EXIT_SELF, first.getReason());
		assertEquals(1, first.getProcessStateSummary()[0]);
		first.getProcessStateSummary()[0] = 9;
		assertEquals(1, manager.getHistoricalProcessExitReasons(null, 876543, 1).get(0).getProcessStateSummary()[0]);
		assertTrue(manager.getHistoricalProcessExitReasons("other.package", 876543, 0).isEmpty());
		try { manager.setProcessStateSummary(new byte[129]); fail(); } catch (IllegalArgumentException expected) {}
	}

	public void testSnapshotsFollowTheStackAndKeepOriginalIntent() {
		ActivityRecords records = new ActivityRecords();
		Activity a = activity("Home"), b = activity("Next");
		records.created(a, 11, ActivityInfo.LAUNCH_MULTIPLE, "test.app");
		a.intent.setAction("replacement");
		records.created(b, 11, ActivityInfo.LAUNCH_MULTIPLE, "test.app");
		ActivityManager.TaskDescription desc = new ActivityManager.TaskDescription("label");
		b.setTaskDescription(desc);
		desc.setLabel("changed");
		ActivityManager.RunningTaskInfo info = new ActivityManager.RunningTaskInfo();
		assertTrue(records.describe(info, 11, false));
		assertEquals(a.component, info.baseActivity);
		assertEquals(b.component, info.topActivity);
		assertEquals(2, info.numActivities);
		assertEquals(Intent.ACTION_MAIN, info.baseIntent.getAction());
		assertEquals("label", info.taskDescription.getLabel());
		info.baseIntent.setAction("another");
		records.exclude(11, true);
		assertFalse(records.describe(info, 11, false));
		assertTrue(records.describe(info, 11, true));
		assertEquals(Intent.ACTION_MAIN, info.baseIntent.getAction());
		records.destroyed(b);
		assertSame(a, records.top(11));
		records.destroyed(a);
		assertNull(records.currentId());
		assertNull(records.top(11));
	}

	public void testStartupCompletionOnceAndSnapshotOwnership() {
		ActivityRecords records = new ActivityRecords();
		Activity a = activity("Launch");
		ArrayList<ApplicationStartInfo> completions = new ArrayList<>();
		Consumer<ApplicationStartInfo> removed = value -> fail("removed listener");
		records.listen(Runnable::run, removed);
		records.remove(removed);
		records.listen(Runnable::run, completions::add);
		records.created(a, 7, ActivityInfo.LAUNCH_SINGLE_TASK, "test.app");
		records.fullyDrawn();
		assertTrue(completions.isEmpty());
		assertEquals(ApplicationStartInfo.STARTUP_STATE_STARTED, records.snapshot().getStartupState());
		long time = System.nanoTime();
		records.firstFrame(time);
		records.firstFrame(time + 1);
		assertEquals(1, completions.size());
		ApplicationStartInfo info = completions.get(0);
		assertEquals(ApplicationStartInfo.LAUNCH_MODE_SINGLE_TASK, info.getLaunchMode());
		assertEquals(ApplicationStartInfo.STARTUP_STATE_FIRST_FRAME_DRAWN, info.getStartupState());
		assertEquals(Long.valueOf(time), info.getStartupTimestamps().get(ApplicationStartInfo.START_TIMESTAMP_FULLY_DRAWN));
		info.getStartupTimestamps().clear();
		info.getIntent().setAction("mutated");
		records.listen(Runnable::run, completions::add);
		assertEquals(2, completions.size());
		assertEquals(Intent.ACTION_MAIN, completions.get(1).getIntent().getAction());
		assertEquals(Long.valueOf(time), completions.get(1).getStartupTimestamps().get(ApplicationStartInfo.START_TIMESTAMP_FIRST_FRAME));
	}

	public void testTaskDescriptionRetainsResourceAndColors() {
		ActivityManager.RunningTaskInfo info = new ActivityManager.RunningTaskInfo();
		info.taskDescription = new ActivityManager.TaskDescription("tab",
		    android.graphics.drawable.Icon.createWithResource("test.app", 42), 1, 2, 3, 4);
		info.isVisible = true;
		Parcel p = Parcel.obtain();
		try {
			info.writeToParcel(p, 0);
			p.writeInt(131);
			p.setDataPosition(0);
			ActivityManager.RunningTaskInfo read = ActivityManager.RunningTaskInfo.CREATOR.createFromParcel(p);
			assertTrue(read.isVisible);
			assertEquals("tab", read.taskDescription.getLabel());
			assertEquals(42, read.taskDescription.getIconResource());
			assertEquals("test.app", read.taskDescription.getIconResourcePackage());
			assertEquals(1, read.taskDescription.getPrimaryColor());
			assertEquals(4, read.taskDescription.getNavigationBarColor());
			assertEquals(131, p.readInt());
		} finally { p.recycle(); }
	}

	public void testServiceRecordWireOrder() {
		ActivityManager.RunningServiceInfo input = new ActivityManager.RunningServiceInfo();
		input.service = new ComponentName("app", "app.Sync");
		input.process = "app:sync";
		input.pid = 345;
		input.uid = 123;
		input.foreground = true;
		input.activeSince = 0x100000001L;
		input.started = true;
		input.clientCount = 4;
		input.crashCount = 2;
		input.lastActivityTime = 4275;
		input.restarting = 4799;
		input.flags = 3;
		input.clientPackage = "caller";
		input.clientLabel = 11;
		Parcel p = Parcel.obtain();
		try {
			input.writeToParcel(p, 0);
			p.writeInt(999);
			p.setDataPosition(0);
			ActivityManager.RunningServiceInfo info = ActivityManager.RunningServiceInfo.CREATOR.createFromParcel(p);
			assertEquals(input.service, info.service);
			assertEquals(input.activeSince, info.activeSince);
			assertEquals(input.lastActivityTime, info.lastActivityTime);
			assertEquals(input.clientPackage, info.clientPackage);
			assertEquals(3, info.flags);
			assertTrue(info.foreground && info.started);
			assertEquals(999, p.readInt());
		} finally { p.recycle(); }
	}
}
