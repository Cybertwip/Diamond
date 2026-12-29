package android.app;

import android.atl.ATLLoadedApp;
import android.content.ComponentName;
import android.content.Context;
import android.content.pm.ConfigurationInfo;
import android.graphics.Bitmap;
import android.graphics.drawable.Icon;
import android.os.Bundle;
import android.os.IBinder;
import android.os.Debug;
import android.os.Parcel;
import android.os.Parcelable;
import android.os.Process;
import android.os.SystemProperties;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;

public class ActivityManager {
	private final Context context;

	public ActivityManager() { this(null); }
	ActivityManager(Context context) { this.context = context; }

	public static class RunningAppProcessInfo {
		public int importance;
		public int pid;
		public int uid;
		public String processName;
		public String[] pkgList;
		public String[] pkgDeps;
		public int lru;
		public int lastTrimLevel;
		public int importanceReasonCode;
		public int importanceReasonPid;
		public ComponentName importanceReasonComponent;
		public int importanceReasonImportance;
		public int processState;

		public static final int IMPORTANCE_FOREGROUND = 100;
		public static final int IMPORTANCE_FOREGROUND_SERVICE = 125;
		public static final int IMPORTANCE_TOP_SLEEPING = 150;
		public static final int IMPORTANCE_VISIBLE = 200;
		public static final int IMPORTANCE_PERCEPTIBLE = 230;
		public static final int IMPORTANCE_CANT_SAVE_STATE = 350;
		public static final int IMPORTANCE_SERVICE = 300;
		public static final int IMPORTANCE_CACHED = 400;
		public static final int IMPORTANCE_GONE = 1000;
		public static final int REASON_UNKNOWN = 0;
		public static final int REASON_PROVIDER_IN_USE = 1;
		public static final int REASON_SERVICE_IN_USE = 2;

		/* AOSP RunningAppProcessInfo(): a foreground process of unknown reason */
		public RunningAppProcessInfo() {
			importance = IMPORTANCE_FOREGROUND;
			importanceReasonCode = REASON_UNKNOWN;
			processState = 6; /* PROCESS_STATE_IMPORTANT_FOREGROUND */
		}

		public RunningAppProcessInfo(String processName, int pid, String[] pkgList) {
			this.processName = processName;
			this.pid = pid;
			this.pkgList = pkgList;
		}
	}

	/* The process's task record is distinct from its desktop window title. */
	public static class TaskDescription implements Parcelable {
		private String mLabel;
		private android.graphics.drawable.Icon mIcon;
		private int mColorPrimary;
		private int mColorBackground;
		private int mStatusBarColor;
		private int mNavigationBarColor;

		/* AOSP ActivityManager.TaskDescription.Builder */
		public static final class Builder {
			private String mLabel = null;
			private int mIconRes = 0;
			private int mPrimaryColor = 0;
			private int mBackgroundColor = 0;
			private int mStatusBarColor = 0;
			private int mNavigationBarColor = 0;

			public Builder setLabel(String label) {
				mLabel = label;
				return this;
			}

			public Builder setIcon(int iconRes) {
				mIconRes = iconRes;
				return this;
			}

			public Builder setPrimaryColor(int color) {
				mPrimaryColor = color;
				return this;
			}

			public Builder setBackgroundColor(int color) {
				mBackgroundColor = color;
				return this;
			}

			public Builder setStatusBarColor(int color) {
				mStatusBarColor = color;
				return this;
			}

			public Builder setNavigationBarColor(int color) {
				mNavigationBarColor = color;
				return this;
			}

			public TaskDescription build() {
				final android.graphics.drawable.Icon icon = mIconRes == 0 ? null : android.graphics.drawable.Icon.createWithResource(ActivityThread.currentPackageName(), mIconRes);
				return new TaskDescription(mLabel, icon, mPrimaryColor, mBackgroundColor, mStatusBarColor, mNavigationBarColor);
			}
		}

		public TaskDescription(String label, android.graphics.drawable.Icon icon, int colorPrimary, int colorBackground, int statusBarColor, int navigationBarColor) {
			mLabel = label;
			mIcon = icon;
			mColorPrimary = colorPrimary;
			mColorBackground = colorBackground;
			mStatusBarColor = statusBarColor;
			mNavigationBarColor = navigationBarColor;
		}

		public TaskDescription() {
			this(null, null, 0, 0, 0, 0);
		}

		public TaskDescription(String label) {
			this(label, null, 0, 0, 0, 0);
		}

		public TaskDescription(String label, Bitmap icon) {
			this(label, icon != null ? android.graphics.drawable.Icon.createWithBitmap(icon) : null, 0, 0, 0, 0);
		}

		public TaskDescription(String label, Bitmap icon, int colorPrimary) {
			this(label, icon != null ? android.graphics.drawable.Icon.createWithBitmap(icon) : null, colorPrimary, 0, 0, 0);
			if ((colorPrimary != 0) && (android.graphics.Color.alpha(colorPrimary) != 255))
				throw new RuntimeException("A TaskDescription's primary color should be opaque");
		}

		public TaskDescription(String label, int iconRes) {
			this(label, android.graphics.drawable.Icon.createWithResource(ActivityThread.currentPackageName(), iconRes), 0, 0, 0, 0);
		}

		public TaskDescription(String label, int iconRes, int colorPrimary) {
			this(label, android.graphics.drawable.Icon.createWithResource(ActivityThread.currentPackageName(), iconRes), colorPrimary, 0, 0, 0);
			if ((colorPrimary != 0) && (android.graphics.Color.alpha(colorPrimary) != 255))
				throw new RuntimeException("A TaskDescription's primary color should be opaque");
		}

		public TaskDescription(TaskDescription td) {
			this(td.mLabel, td.mIcon, td.mColorPrimary, td.mColorBackground, td.mStatusBarColor, td.mNavigationBarColor);
		}

		public String getLabel() { return mLabel; }

		public int getPrimaryColor() { return mColorPrimary; }

		public int getBackgroundColor() { return mColorBackground; }

		public int getStatusBarColor() { return mStatusBarColor; }

		public int getNavigationBarColor() { return mNavigationBarColor; }

		public void setLabel(String label) { mLabel = label; }

		public void setPrimaryColor(int primaryColor) {
			if ((primaryColor != 0) && (android.graphics.Color.alpha(primaryColor) != 255))
				throw new RuntimeException("A TaskDescription's primary color should be opaque");
			mColorPrimary = primaryColor;
		}

		public void setBackgroundColor(int backgroundColor) {
			if ((backgroundColor != 0) && (android.graphics.Color.alpha(backgroundColor) != 255))
				throw new RuntimeException("A TaskDescription's background color should be opaque");
			mColorBackground = backgroundColor;
		}

		public void setStatusBarColor(int statusBarColor) { mStatusBarColor = statusBarColor; }

		public void setNavigationBarColor(int navigationBarColor) { mNavigationBarColor = navigationBarColor; }

		public void setIcon(android.graphics.drawable.Icon icon) { mIcon = icon; }

		@Deprecated public Bitmap getIcon() { return getInMemoryIcon(); }
		public Bitmap getInMemoryIcon() {
			return mIcon != null && mIcon.getType() == Icon.TYPE_BITMAP ? mIcon.getBitmap() : null;
		}
		public Icon getRawIcon() { return mIcon; }
		public int getIconResource() {
			return mIcon != null && mIcon.getType() == Icon.TYPE_RESOURCE ? mIcon.getResId() : 0;
		}
		public String getIconResourcePackage() {
			return mIcon != null && mIcon.getType() == Icon.TYPE_RESOURCE ? mIcon.getResPackage() : "";
		}

		@Override public int describeContents() { return 0; }

		@Override public void writeToParcel(Parcel dest, int flags) {
			dest.writeInt(mLabel == null ? 0 : 1);
			if (mLabel != null) dest.writeString(mLabel);
			Bitmap bitmap = getInMemoryIcon();
			dest.writeTypedObject(bitmap != null && bitmap.isRecycled() ? null : mIcon, 0);
			dest.writeInt(mColorPrimary);
			dest.writeInt(mColorBackground);
			dest.writeInt(mStatusBarColor);
			dest.writeInt(mNavigationBarColor);
		}

		public void readFromParcel(Parcel source) {
			mLabel = source.readInt() != 0 ? source.readString() : null;
			mIcon = source.readTypedObject(Icon.CREATOR);
			mColorPrimary = source.readInt();
			mColorBackground = source.readInt();
			mStatusBarColor = source.readInt();
			mNavigationBarColor = source.readInt();
		}

		public static final Parcelable.Creator<TaskDescription> CREATOR = new Parcelable.Creator<TaskDescription>() {
			@Override public TaskDescription createFromParcel(Parcel source) {
				TaskDescription description = new TaskDescription();
				description.readFromParcel(source);
				return description;
			}
			@Override public TaskDescription[] newArray(int size) { return new TaskDescription[size]; }
		};
	}

	/* the app's processes (android:process, see ATLProcess); a process started by the main process knows itself */
	public List<RunningAppProcessInfo> getRunningAppProcesses() {
		ArrayList<RunningAppProcessInfo> ret = new ArrayList<>();
		for (java.util.Map.Entry<Integer, String> p : android.atl.ATLProcess.runningProcesses().entrySet())
			ret.add(new RunningAppProcessInfo(p.getValue(), p.getKey(), new String[] {ATLLoadedApp.getPrimaryApplication().pkg.packageName}));
		return ret;
	}

	public boolean isLowRamDevice() {
		return isLowRamDeviceStatic();
	}

	public static boolean isLowRamDeviceStatic() {
		return SystemProperties.getBoolean("ro.config.low_ram", false);
	}
	/* AOSP ActivityManager.LOCK_TASK_MODE_* and getLockTaskModeState(): no task is ever locked */
	public static final int LOCK_TASK_MODE_NONE = 0;
	public static final int LOCK_TASK_MODE_LOCKED = 1;
	public static final int LOCK_TASK_MODE_PINNED = 2;

	public int getLockTaskModeState() { return LOCK_TASK_MODE_NONE; }

	public static boolean isLowMemoryKillReportSupported() {
		return android.os.SystemProperties.getBoolean("persist.sys.lmk.reportkills", false);
	}


	/* Query the package that obtained this manager. Several package contexts can share a UID. */
	public boolean isBackgroundRestricted() {
		Context caller = context == null ? ActivityThread.currentApplication() : context;
		if (caller == null) return false;
		AppOpsManager ops = caller.getSystemService(AppOpsManager.class);
		if (ops == null) return false;
		int mode = ops.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_RUN_ANY_IN_BACKGROUND,
		    caller.getApplicationInfo().uid, caller.getOpPackageName());
		return mode == AppOpsManager.MODE_IGNORED || mode == AppOpsManager.MODE_ERRORED;
	}

	/* AOSP ActivityManager.getLauncherLargeIconSizeInner: app_icon_size, one density step larger from
	 * smallestScreenWidthDp 600 on (the framework dimen is the same in the app's and the system resources) */
	public int getLauncherLargeIconSize() {
		final android.content.res.Resources res = android.content.res.Resources.getSystem();
		final int size = res.getDimensionPixelSize(android.R.dimen.app_icon_size);
		final int sw = res.getConfiguration().smallestScreenWidthDp;
		if (sw < 600)
			return size;
		switch (res.getDisplayMetrics().densityDpi) {
			case android.util.DisplayMetrics.DENSITY_LOW:
				return (size * android.util.DisplayMetrics.DENSITY_MEDIUM) / android.util.DisplayMetrics.DENSITY_LOW;
			case android.util.DisplayMetrics.DENSITY_MEDIUM:
				return (size * android.util.DisplayMetrics.DENSITY_HIGH) / android.util.DisplayMetrics.DENSITY_MEDIUM;
			case android.util.DisplayMetrics.DENSITY_TV:
				return (size * android.util.DisplayMetrics.DENSITY_XHIGH) / android.util.DisplayMetrics.DENSITY_HIGH;
			case android.util.DisplayMetrics.DENSITY_HIGH:
				return (size * android.util.DisplayMetrics.DENSITY_XHIGH) / android.util.DisplayMetrics.DENSITY_HIGH;
			case android.util.DisplayMetrics.DENSITY_XHIGH:
				return (size * android.util.DisplayMetrics.DENSITY_XXHIGH) / android.util.DisplayMetrics.DENSITY_XHIGH;
			case android.util.DisplayMetrics.DENSITY_XXHIGH:
				return (size * android.util.DisplayMetrics.DENSITY_XHIGH * 2) / android.util.DisplayMetrics.DENSITY_XXHIGH;
			default:
				return (int)((size * 1.5f) + .5f);
		}
	}

	public static class MemoryInfo implements Parcelable {
		public long availMem;

		public long totalMem;

		public long advertisedMem;

		public long threshold;

		public boolean lowMemory;

		public long hiddenAppThreshold;

		public long secondaryServerThreshold;

		public long visibleAppThreshold;

		public long foregroundAppThreshold;

		public int describeContents() {
			return 0;
		}

		public void writeToParcel(Parcel dest, int flags) {
			dest.writeLong(availMem);
			dest.writeLong(totalMem);
			dest.writeLong(advertisedMem);
			dest.writeLong(threshold);
			dest.writeInt(lowMemory ? 1 : 0);
			dest.writeLong(hiddenAppThreshold);
			dest.writeLong(secondaryServerThreshold);
			dest.writeLong(visibleAppThreshold);
			dest.writeLong(foregroundAppThreshold);
		}

		public void readFromParcel(Parcel source) {
			availMem = source.readLong();
			totalMem = source.readLong();
			advertisedMem = source.readLong();
			threshold = source.readLong();
			lowMemory = source.readInt() != 0;
			hiddenAppThreshold = source.readLong();
			secondaryServerThreshold = source.readLong();
			visibleAppThreshold = source.readLong();
			foregroundAppThreshold = source.readLong();
		}

		public static final Parcelable.Creator<MemoryInfo> CREATOR = new Parcelable.Creator<MemoryInfo>() {
			public MemoryInfo createFromParcel(Parcel in) {
				MemoryInfo info = new MemoryInfo();
				info.readFromParcel(in);
				return info;
			}

			public MemoryInfo[] newArray(int size) {
				return new MemoryInfo[size];
			}
		};
	}

	/* AOSP ProcessList.getMemoryInfo(): availMem = MemFree + Cached and totalMem = MemTotal of /proc/meminfo
	 * (android_util_Process.cpp), the thresholds the low memory killer levels of ProcessList.updateOomLevels()
	 * (max scale, 64 bit: foreground 73728 KB, visible 92160 KB, cached/home/service 221184 KB, which for a
	 * device with less than 700 MB would need the display size too: this takes the memory scale only);
	 * advertisedMem is totalMem here (not looked up) */
	public void getMemoryInfo(MemoryInfo outInfo) {
		long[] kb = new long[3];
		Process.readProcLines("/proc/meminfo", new String[]{"MemFree:", "Cached:", "MemTotal:"}, kb);
		long total = kb[2] * 1024L;
		final float scaleMem = ((float)(total / (1024 * 1024) - 350)) / (700 - 350);
		final float scale = scaleMem < 0 ? 0 : scaleMem > 1 ? 1 : scaleMem;
		final int[] low = {12288, 18432, 24576, 36864, 43008, 49152};
		final int[] high = {73728, 92160, 110592, 129024, 147456 * 3 / 2, 184320 * 7 / 4};
		final long[] level = new long[6]; // foreground, visible, perceptible, perceptible low, cached min, cached lmk first
		for (int i = 0; i < 6; i++)
			level[i] = (long)(int)(low[i] + ((high[i] - low[i]) * scale)) * 1024;
		final long homeAppMem = level[4]; // getMemLevel(HOME_APP_ADJ 600): the first level with adj >= 600 is 900
		final long cachedAppMem = level[4];
		outInfo.advertisedMem = total;
		outInfo.availMem = (kb[0] + kb[1]) * 1024L;
		outInfo.totalMem = total;
		outInfo.threshold = homeAppMem;
		outInfo.lowMemory = outInfo.availMem < (homeAppMem + ((cachedAppMem - homeAppMem) / 2));
		outInfo.hiddenAppThreshold = cachedAppMem;
		outInfo.secondaryServerThreshold = level[4];
		outInfo.visibleAppThreshold = level[1];
		outInfo.foregroundAppThreshold = level[0];
	}

	public ConfigurationInfo getDeviceConfigurationInfo() {
		return new ConfigurationInfo();
	}

	public int getMemoryClass() {
		return staticGetMemoryClass();
	}

	public int getLargeMemoryClass() {
		return staticGetLargeMemoryClass();
	}

	public static int staticGetMemoryClass() {
		int limit = heapMegabytes("dalvik.vm.heapgrowthlimit");
		return limit > 0 ? limit : staticGetLargeMemoryClass();
	}

	public static int staticGetLargeMemoryClass() {
		int size = heapMegabytes("dalvik.vm.heapsize");
		return size > 0 ? size : (int)(Runtime.getRuntime().maxMemory() >> 20);
	}

	private static int heapMegabytes(String key) {
		String value = SystemProperties.get(key);
		if (!value.endsWith("m") && !value.endsWith("M"))
			return 0;
		try {
			return Integer.parseInt(value.substring(0, value.length() - 1));
		} catch (NumberFormatException ignored) {
			return 0;
		}
	}

	/* AOSP ActivityManagerService.fillInProcMemInfoLocked(): the process's own ids and its importance; ATL
	 * does not track whether the app is visible, it counts as the top app (IMPORTANCE_FOREGROUND, state TOP) */
	public static void getMyMemoryState(RunningAppProcessInfo outInfo) {
		outInfo.pid = android.os.Process.myPid();
		outInfo.uid = android.os.Process.myUid();
		String pkg = ATLLoadedApp.getPrimaryApplication().pkg.packageName;
		outInfo.processName = pkg;
		outInfo.pkgList = new String[] {pkg};
		outInfo.lastTrimLevel = 0;
		outInfo.importance = RunningAppProcessInfo.IMPORTANCE_FOREGROUND;
		outInfo.importanceReasonCode = RunningAppProcessInfo.REASON_UNKNOWN;
		outInfo.processState = 2; // PROCESS_STATE_TOP
	}

	/* AOSP ActivityManager.getProcessMemoryInfo(): ActivityManagerService fills each MemoryInfo with
	 * Debug.getMemoryInfo() of the process */
	public Debug.MemoryInfo[] getProcessMemoryInfo(int[] pids) {
		Debug.MemoryInfo[] infos = new Debug.MemoryInfo[pids.length];
		for (int i = 0; i < pids.length; i++) {
			infos[i] = new Debug.MemoryInfo();
			if (pids[i] == Process.myPid() || (pids[i] > 0 && Process.getUidForPid(pids[i]) == Process.myUid()))
				Debug.getMemoryInfo(pids[i], infos[i]);
		}
		return infos;
	}

	public boolean clearApplicationUserData() { return false; }

	public static class ProcessErrorStateInfo implements Parcelable {
		public int condition;
		public String processName;
		public int pid;
		public int uid;
		public String tag;
		public String shortMsg;
		public String longMsg;
		public byte[] crashData;
		public int uid_mm;
		public int etype;
		public int euid;
		public int epid;
		public String eproc;
		public String edata;
		public Map<String, Object> extras;

		public static final int CRASHED = 1;
		public static final int NOT_RESPONDING = 2;
		public static final int NO_ERROR = 0;

		public int describeContents() {
			return 0;
		}

		public void writeToParcel(Parcel dest, int flags) {
			dest.writeInt(condition);
			dest.writeString(processName);
			dest.writeInt(pid);
			dest.writeInt(uid);
			dest.writeString(tag);
			dest.writeString(shortMsg);
			dest.writeString(longMsg);
		}

		public void readFromParcel(Parcel source) {
			condition = source.readInt();
			processName = source.readString();
			pid = source.readInt();
			uid = source.readInt();
			tag = source.readString();
			shortMsg = source.readString();
			longMsg = source.readString();
		}

		public static final Parcelable.Creator<ProcessErrorStateInfo> CREATOR = new Parcelable.Creator<ProcessErrorStateInfo>() {
			public ProcessErrorStateInfo createFromParcel(Parcel in) {
				ProcessErrorStateInfo info = new ProcessErrorStateInfo();
				info.readFromParcel(in);
				return info;
			}

			public ProcessErrorStateInfo[] newArray(int size) {
				return new ProcessErrorStateInfo[size];
			}
		};
	}

	static final ActivityRecords records = new ActivityRecords();
	public static final int RECENT_WITH_EXCLUDED = 1;

	public static class AppTask {
		private final int taskId;

		public AppTask() { this(-1); }
		private AppTask(int id) { taskId = id; }

		public RecentTaskInfo getTaskInfo() {
			RecentTaskInfo result = new RecentTaskInfo();
			if (!records.describe(result, taskId, true)) return null;
			result.id = result.persistentId = taskId;
			return result;
		}

		public void finishAndRemoveTask() {
			Activity current = records.top(taskId);
			if (current != null) current.runOnUiThread(() -> {
				Activity top = records.top(taskId);
				if (top != null) top.finishAndRemoveTask();
			});
		}

		public void moveToFront() { bringToFront(taskId); }

		public void setExcludeFromRecents(boolean exclude) { records.exclude(taskId, exclude); }
	}

	public List<ActivityManager.AppTask> getAppTasks() {
		Integer task = records.currentId();
		List<AppTask> result = new ArrayList<>(1);
		if (task != null) result.add(new AppTask(task));
		return result;
	}

	/* AOSP ActivityManager.RecentTaskInfo/RunningTaskInfo (Android 16): extend TaskInfo, which holds
	 * baseIntent, baseActivity, topActivity, origActivity, numActivities and userId; parcelled like AOSP
	 * readFromParcel()/writeToParcel() (own fields, then TaskInfo.read/writeTaskToParcel()) */
	public static class RecentTaskInfo extends TaskInfo implements Parcelable {
		@Deprecated
		public int id;

		@Deprecated
		public int persistentId;

		@Deprecated
		public CharSequence description;

		@Deprecated
		public int affiliatedTaskId;

		public RecentTaskInfo() {
		}

		private RecentTaskInfo(Parcel source) {
			readFromParcel(source);
		}

		@Override
		public int describeContents() {
			return 0;
		}

		public void readFromParcel(Parcel source) {
			id = source.readInt();
			persistentId = source.readInt();
			super.readTaskFromParcel(source);
		}

		@Override
		public void writeToParcel(Parcel dest, int flags) {
			dest.writeInt(id);
			dest.writeInt(persistentId);
			super.writeTaskToParcel(dest, flags);
		}

		public static final Parcelable.Creator<RecentTaskInfo> CREATOR = new Parcelable.Creator<RecentTaskInfo>() {
			public RecentTaskInfo createFromParcel(Parcel source) {
				return new RecentTaskInfo(source);
			}

			public RecentTaskInfo[] newArray(int size) {
				return new RecentTaskInfo[size];
			}
		};
	}

	public static class RunningTaskInfo extends TaskInfo implements Parcelable {
		@Deprecated
		public int id;

		@Deprecated
		public android.graphics.Bitmap thumbnail;

		@Deprecated
		public CharSequence description;

		@Deprecated
		public int numRunning;

		public RunningTaskInfo() {
		}

		private RunningTaskInfo(Parcel source) {
			readFromParcel(source);
		}

		@Override
		public int describeContents() {
			return 0;
		}

		public void readFromParcel(Parcel source) {
			id = source.readInt();
			super.readTaskFromParcel(source);
		}

		@Override
		public void writeToParcel(Parcel dest, int flags) {
			dest.writeInt(id);
			super.writeTaskToParcel(dest, flags);
		}

		public static final Parcelable.Creator<RunningTaskInfo> CREATOR = new Parcelable.Creator<RunningTaskInfo>() {
			public RunningTaskInfo createFromParcel(Parcel source) {
				return new RunningTaskInfo(source);
			}

			public RunningTaskInfo[] newArray(int size) {
				return new RunningTaskInfo[size];
			}
		};
	}

	public List<RecentTaskInfo> getRecentTasks(int maxNum, int flags) {
		List<RecentTaskInfo> result = new ArrayList<>(1);
		Integer task = records.currentId();
		if (maxNum > 0 && task != null) {
			RecentTaskInfo recent = new RecentTaskInfo();
			if (records.describe(recent, task, (flags & RECENT_WITH_EXCLUDED) != 0)) {
				recent.id = recent.persistentId = task;
				result.add(recent);
			}
		}
		return result;
	}

	public List<RunningTaskInfo> getRunningTasks(int maxNum) {
		List<RunningTaskInfo> result = new ArrayList<>(1);
		Integer task = records.currentId();
		if (maxNum > 0 && task != null) {
			RunningTaskInfo running = new RunningTaskInfo();
			if (records.describe(running, task, true)) {
				running.id = task;
				running.numRunning = running.numActivities;
				result.add(running);
			}
		}
		return result;
	}

	private static volatile ProcessErrorStateInfo unresponsive;

	public List<ActivityManager.ProcessErrorStateInfo> getProcessesInErrorState() {
		ProcessErrorStateInfo current = unresponsive;
		if (current == null) return Collections.emptyList();
		Parcel parcel = Parcel.obtain();
		try {
			current.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			return Collections.singletonList(ProcessErrorStateInfo.CREATOR.createFromParcel(parcel));
		} finally {
			parcel.recycle();
		}
	}

	public static class RunningServiceInfo implements Parcelable {
		public android.content.ComponentName service;
		public int pid;
		public int uid;
		public String process;
		public boolean foreground;
		public long activeSince;
		public boolean started;
		public int clientCount;
		public int clientPackageCount;
		public int crashCount;
		public long lastActivityTime;
		public long restarting;
		public int flags;
		public String clientPackage;
		public int clientLabel;
		public static final int FLAG_STARTED = 1;
		public static final int FLAG_FOREGROUND = 2;
		public static final int FLAG_SYSTEM_PROCESS = 4;
		public static final int FLAG_PERSISTENT_PROCESS = 8;

		public RunningServiceInfo() {
		}

		public int describeContents() {
			return 0;
		}

		public void writeToParcel(Parcel dest, int parcelFlags) {
			ComponentName.writeToParcel(service, dest);
			dest.writeInt(pid);
			dest.writeInt(uid);
			dest.writeString(process);
			dest.writeInt(foreground ? 1 : 0);
			dest.writeLong(activeSince);
			dest.writeInt(started ? 1 : 0);
			dest.writeInt(clientCount);
			dest.writeInt(crashCount);
			dest.writeLong(lastActivityTime);
			dest.writeLong(restarting);
			dest.writeInt(flags);
			dest.writeString(clientPackage);
			dest.writeInt(clientLabel);
		}

		public void readFromParcel(Parcel source) {
			service = ComponentName.readFromParcel(source);
			pid = source.readInt();
			uid = source.readInt();
			process = source.readString();
			foreground = source.readInt() != 0;
			activeSince = source.readLong();
			started = source.readInt() != 0;
			clientCount = source.readInt();
			crashCount = source.readInt();
			lastActivityTime = source.readLong();
			restarting = source.readLong();
			flags = source.readInt();
			clientPackage = source.readString();
			clientLabel = source.readInt();
		}

		public static final Parcelable.Creator<RunningServiceInfo> CREATOR = new Parcelable.Creator<RunningServiceInfo>() {
			public RunningServiceInfo createFromParcel(Parcel in) {
				RunningServiceInfo result = new RunningServiceInfo();
				result.readFromParcel(in);
				return result;
			}
			public RunningServiceInfo[] newArray(int count) { return new RunningServiceInfo[count]; }
		};
	}

	public List<RunningServiceInfo> getRunningServices(int maxNum) throws SecurityException {
		return ATLLoadedApp.getPrimaryApplication().runningServices(maxNum);
	}

	// A process can observe exits only for the children it manages. Keep bounded
	// snapshots for the lifetime of the parent. A zygote may reap a child first.
	private static final java.util.ArrayDeque<ApplicationExitInfo> exits = new java.util.ArrayDeque<>();

	/** @hide Called when ATL loses its connection to a secondary process. */
	public static void atlProcessExited(String name, int pid, int waitStatus, byte[] state) {
		ApplicationExitInfo record = new ApplicationExitInfo();
		record.setPid(pid);
		record.setRealUid(Process.myUid());
		record.setPackageUid(Process.myUid());
		record.setDefiningUid(Process.myUid());
		record.setProcessName(name);
		record.setPackageName(ActivityThread.currentPackageName());
		record.setTimestamp(System.currentTimeMillis());
		if (waitStatus >= 0) {
			int signal = waitStatus & 0x7f;
			record.setReason(signal == 0 ? ApplicationExitInfo.REASON_EXIT_SELF : ApplicationExitInfo.REASON_SIGNALED);
			record.setStatus(signal == 0 ? (waitStatus >> 8) & 0xff : signal);
		}
		if (state != null) record.setProcessStateSummary(state.clone());
		synchronized (exits) {
			if (exits.size() == 32) exits.removeLast();
			exits.addFirst(record);
		}
	}

	public List<ApplicationExitInfo> getHistoricalProcessExitReasons(String pkgname, int pid, int maxNum) {
		if (maxNum < 0) throw new IllegalArgumentException("maxNum");
		if (pkgname != null && !pkgname.equals(ActivityThread.currentPackageName()))
			return Collections.emptyList();
		ArrayList<ApplicationExitInfo> result = new ArrayList<>();
		synchronized (exits) {
			for (ApplicationExitInfo record : exits) {
				if (pid != 0 && pid != record.getPid()) continue;
				Parcel parcel = Parcel.obtain();
				try {
					record.writeToParcel(parcel, 0);
					parcel.setDataPosition(0);
					result.add(ApplicationExitInfo.CREATOR.createFromParcel(parcel));
				} finally {
					parcel.recycle();
				}
				if (result.size() == maxNum) break;
			}
		}
		return result;
	}

	/** The current process launch is retained until the process exits. */
	public List<ApplicationStartInfo> getHistoricalProcessStartReasons(int maxNum) {
		if (maxNum < 0) throw new IllegalArgumentException("maxNum");
		ApplicationStartInfo startup = records.snapshot();
		return startup == null ? Collections.emptyList() : Collections.singletonList(startup);
	}

	/**
	 * Set custom state data for this process. It will be included in the record of
	 * {@link ApplicationExitInfo} when the parent observes this process exiting.
	 */
	public void setProcessStateSummary(byte[] state) {
		if (state != null && state.length > 128) {
			throw new IllegalArgumentException("Data size is too large");
		}
		android.atl.ATLProcess.setProcessStateSummary(state);
	}

	public static boolean isUserAMonkey() { return false; }

	/* These properties are set by the host when running a harness. */
	public static boolean isRunningInTestHarness() { return SystemProperties.getBoolean("ro.test_harness", false); }
	public static boolean isRunningInUserTestHarness() { return SystemProperties.getBoolean("persist.sys.test_harness", false); }

	/* Completion is delivered once, even if the first frame preceded registration. */
	public void addApplicationStartInfoCompletionListener(java.util.concurrent.Executor executor, java.util.function.Consumer<ApplicationStartInfo> listener) {
		if (executor == null || listener == null) {
			throw new NullPointerException("executor and listener must not be null");
		}
		records.listen(executor, listener);
	}

	public void removeApplicationStartInfoCompletionListener(java.util.function.Consumer<ApplicationStartInfo> listener) {
		if (listener == null) {
			throw new NullPointerException("listener must not be null");
		}
		records.remove(listener);
	}

	/* AOSP ActivityManager.moveTaskToFront(int, int): moveTaskToFront(taskId, flags, null) */
	public void moveTaskToFront(int taskId, int flags) {
		moveTaskToFront(taskId, flags, null);
	}

	public void moveTaskToFront(int taskId, int flags, Bundle options) {
		bringToFront(taskId);
	}

	private static void bringToFront(int taskId) {
		Activity current = records.top(taskId);
		if (current != null) current.runOnUiThread(() -> {
			if (records.top(taskId) != null) Activity.nativeMoveTaskToFront();
		});
	}

	/* AOSP ActivityManager members that call ActivityManagerService/ActivityTaskManagerService: without them there is no
	 * lock task, no other process to kill (killBackgroundProcesses() only kills background processes of other apps),
	 * no control panel of a service, no heap watch */
	public boolean isInLockTaskMode() { return getLockTaskModeState() != LOCK_TASK_MODE_NONE; }
	public void killBackgroundProcesses(String packageName) {}
	public void restartPackage(String packageName) { killBackgroundProcesses(packageName); }
	public PendingIntent getRunningServiceControlPanel(android.content.ComponentName service) { return null; }
	public void appNotResponding(String reason) {
		ProcessErrorStateInfo report = new ProcessErrorStateInfo();
		report.pid = Process.myPid();
		report.uid = Process.myUid();
		report.condition = ProcessErrorStateInfo.NOT_RESPONDING;
		report.processName = ActivityThread.currentProcessName();
		report.shortMsg = reason;
		android.os.Looper main = android.os.Looper.getMainLooper();
		StringBuilder trace = new StringBuilder("ANR in ").append(report.processName).append(": ").append(reason);
		if (main != null) {
			for (StackTraceElement frame : main.getThread().getStackTrace())
				trace.append("\n    at ").append(frame);
		}
		report.longMsg = trace.toString();
		android.util.Log.e("ActivityManager", report.longMsg);
		unresponsive = report;
		if (main != null) new android.os.Handler(main).post(() -> {
			if (unresponsive == report) unresponsive = null;
		});
	}
	public void clearWatchHeapLimit() {}
	public void setWatchHeapLimit(long pssSize) {}
	public static void setVrThread(int tid) {}
	public void dumpPackageState(java.io.FileDescriptor fd, String packageName) {
		if (!ActivityThread.currentPackageName().equals(packageName)) return;
		try (android.os.ParcelFileDescriptor copy = android.os.ParcelFileDescriptor.dup(fd);
		     java.io.PrintWriter out = new java.io.PrintWriter(new android.os.ParcelFileDescriptor.AutoCloseOutputStream(copy))) {
			out.println("Package " + packageName);
			for (RunningAppProcessInfo process : getRunningAppProcesses())
				out.println("  Process " + process.pid + " " + process.processName);
			for (RunningTaskInfo task : getRunningTasks(Integer.MAX_VALUE))
				out.println("  Task " + task.taskId + " top=" + task.topActivity + " activities=" + task.numActivities);
			for (ProcessErrorStateInfo report : getProcessesInErrorState())
				out.println(report.longMsg);
			for (ApplicationExitInfo exit : getHistoricalProcessExitReasons(packageName, 0, 0))
				out.println("  Exit " + exit.getPid() + " reason=" + exit.getReason() + " status=" + exit.getStatus());
		} catch (java.io.IOException e) {
			android.util.Log.w("ActivityManager", "Could not dump package state", e);
		}
	}
}
