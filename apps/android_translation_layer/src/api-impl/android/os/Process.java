/*
 * Copyright (C) 2006 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.os;

import android.util.Log;
import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.DataInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileReader;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import libcore.io.Libcore;

/**
 * Tools for managing OS processes.
 */
public class Process {
	private static final String LOG_TAG = "Process";

	/**
	 * Name of a process for running the platform's media services.
	 * {@hide}
	 */
	public static final String ANDROID_SHARED_MEDIA = "com.android.process.media";

	/**
	 * Name of the process that Google content providers can share.
	 * {@hide}
	 */
	public static final String GOOGLE_SHARED_APP_CONTENT = "com.google.process.content";

	/**
	 * Defines the UID/GID under which system code runs.
	 */
	public static final int SYSTEM_UID = 1000;

	/**
	 * Defines the UID/GID under which the telephony code runs.
	 */
	public static final int PHONE_UID = 1001;

	/**
	 * Defines the UID/GID for the user shell.
	 * @hide
	 */
	public static final int SHELL_UID = 2000;

	/**
	 * Defines the UID/GID for the log group.
	 * @hide
	 */
	public static final int LOG_UID = 1007;

	/**
	 * Defines the UID/GID for the WIFI supplicant process.
	 * @hide
	 */
	public static final int WIFI_UID = 1010;

	/**
	 * Defines the UID/GID for the mediaserver process.
	 * @hide
	 */
	public static final int MEDIA_UID = 1013;

	/**
	 * Defines the UID/GID for the DRM process.
	 * @hide
	 */
	public static final int DRM_UID = 1019;

	/**
	 * Defines the UID/GID for the group that controls VPN services.
	 * @hide
	 */
	public static final int VPN_UID = 1016;

	/**
	 * Defines the UID/GID for the NFC service process.
	 * @hide
	 */
	public static final int NFC_UID = 1027;

	/**
	 * Defines the UID/GID for the Bluetooth service process.
	 * @hide
	 */
	public static final int BLUETOOTH_UID = 1002;

	/**
	 * Defines the GID for the group that allows write access to the internal media storage.
	 * @hide
	 */
	public static final int MEDIA_RW_GID = 1023;

	/**
	 * Access to installed package details
	 * @hide
	 */
	public static final int PACKAGE_INFO_GID = 1032;

	/**
	 * Defines the start of a range of UIDs (and GIDs), going from this
	 * number to {@link #LAST_APPLICATION_UID} that are reserved for assigning
	 * to applications.
	 */
	public static final int FIRST_APPLICATION_UID = 10000;

	/**
	 * Last of application-specific UIDs starting at
	 * {@link #FIRST_APPLICATION_UID}.
	 */
	public static final int LAST_APPLICATION_UID = 19999;

	/**
	 * First uid used for fully isolated sandboxed processes (with no permissions of their own)
	 * @hide
	 */
	public static final int FIRST_ISOLATED_UID = 99000;

	/**
	 * Last uid used for fully isolated sandboxed processes (with no permissions of their own)
	 * @hide
	 */
	public static final int LAST_ISOLATED_UID = 99999;

	/**
	 * First gid for applications to share resources. Used when forward-locking
	 * is enabled but all UserHandles need to be able to read the resources.
	 * @hide
	 */
	public static final int FIRST_SHARED_APPLICATION_GID = 50000;

	/**
	 * Last gid for applications to share resources. Used when forward-locking
	 * is enabled but all UserHandles need to be able to read the resources.
	 * @hide
	 */
	public static final int LAST_SHARED_APPLICATION_GID = 59999;

	/**
	 * Standard priority of application threads.
	 * Use with {@link #setThreadPriority(int)} and
	 * {@link #setThreadPriority(int, int)}, <b>not</b> with the normal
	 * {@link java.lang.Thread} class.
	 */
	public static final int THREAD_PRIORITY_DEFAULT = 0;

	/*
	 * ***************************************
	 * ** Keep in sync with utils/threads.h **
	 * ***************************************
	 */

	/**
	 * Lowest available thread priority.  Only for those who really, really
	 * don't want to run if anything else is happening.
	 * Use with {@link #setThreadPriority(int)} and
	 * {@link #setThreadPriority(int, int)}, <b>not</b> with the normal
	 * {@link java.lang.Thread} class.
	 */
	public static final int THREAD_PRIORITY_LOWEST = 19;

	/**
	 * Standard priority background threads.  This gives your thread a slightly
	 * lower than normal priority, so that it will have less chance of impacting
	 * the responsiveness of the user interface.
	 * Use with {@link #setThreadPriority(int)} and
	 * {@link #setThreadPriority(int, int)}, <b>not</b> with the normal
	 * {@link java.lang.Thread} class.
	 */
	public static final int THREAD_PRIORITY_BACKGROUND = 10;

	/**
	 * Standard priority of threads that are currently running a user interface
	 * that the user is interacting with.  Applications can not normally
	 * change to this priority; the system will automatically adjust your
	 * application threads as the user moves through the UI.
	 * Use with {@link #setThreadPriority(int)} and
	 * {@link #setThreadPriority(int, int)}, <b>not</b> with the normal
	 * {@link java.lang.Thread} class.
	 */
	public static final int THREAD_PRIORITY_FOREGROUND = -2;

	/**
	 * Standard priority of system display threads, involved in updating
	 * the user interface.  Applications can not
	 * normally change to this priority.
	 * Use with {@link #setThreadPriority(int)} and
	 * {@link #setThreadPriority(int, int)}, <b>not</b> with the normal
	 * {@link java.lang.Thread} class.
	 */
	public static final int THREAD_PRIORITY_DISPLAY = -4;

	/**
	 * Standard priority of the most important display threads, for compositing
	 * the screen and retrieving input events.  Applications can not normally
	 * change to this priority.
	 * Use with {@link #setThreadPriority(int)} and
	 * {@link #setThreadPriority(int, int)}, <b>not</b> with the normal
	 * {@link java.lang.Thread} class.
	 */
	public static final int THREAD_PRIORITY_URGENT_DISPLAY = -8;

	/**
	 * Standard priority of audio threads.  Applications can not normally
	 * change to this priority.
	 * Use with {@link #setThreadPriority(int)} and
	 * {@link #setThreadPriority(int, int)}, <b>not</b> with the normal
	 * {@link java.lang.Thread} class.
	 */
	public static final int THREAD_PRIORITY_AUDIO = -16;

	/**
	 * Standard priority of the most important audio threads.
	 * Applications can not normally change to this priority.
	 * Use with {@link #setThreadPriority(int)} and
	 * {@link #setThreadPriority(int, int)}, <b>not</b> with the normal
	 * {@link java.lang.Thread} class.
	 */
	public static final int THREAD_PRIORITY_URGENT_AUDIO = -19;

	/**
	 * Minimum increment to make a priority more favorable.
	 */
	public static final int THREAD_PRIORITY_MORE_FAVORABLE = -1;

	/**
	 * Minimum increment to make a priority less favorable.
	 */
	public static final int THREAD_PRIORITY_LESS_FAVORABLE = +1;

	/**
	 * Default scheduling policy
	 * @hide
	 */
	public static final int SCHED_OTHER = 0;

	/**
	 * First-In First-Out scheduling policy
	 * @hide
	 */
	public static final int SCHED_FIFO = 1;

	/**
	 * Round-Robin scheduling policy
	 * @hide
	 */
	public static final int SCHED_RR = 2;

	/**
	 * Batch scheduling policy
	 * @hide
	 */
	public static final int SCHED_BATCH = 3;

	/**
	 * Idle scheduling policy
	 * @hide
	 */
	public static final int SCHED_IDLE = 5;

	// Keep in sync with SP_* constants of enum type SchedPolicy
	// declared in system/core/include/cutils/sched_policy.h,
	// except THREAD_GROUP_DEFAULT does not correspond to any SP_* value.

	/**
	 * Default thread group -
	 * has meaning with setProcessGroup() only, cannot be used with setThreadGroup().
	 * When used with setProcessGroup(), the group of each thread in the process
	 * is conditionally changed based on that thread's current priority, as follows:
	 * threads with priority numerically less than THREAD_PRIORITY_BACKGROUND
	 * are moved to foreground thread group.  All other threads are left unchanged.
	 * @hide
	 */
	public static final int THREAD_GROUP_DEFAULT = -1;

	/**
	 * Background thread group - All threads in
	 * this group are scheduled with a reduced share of the CPU.
	 * Value is same as constant SP_BACKGROUND of enum SchedPolicy.
	 * FIXME rename to THREAD_GROUP_BACKGROUND.
	 * @hide
	 */
	public static final int THREAD_GROUP_BG_NONINTERACTIVE = 0;

	/**
	 * Foreground thread group - All threads in
	 * this group are scheduled with a normal share of the CPU.
	 * Value is same as constant SP_FOREGROUND of enum SchedPolicy.
	 * Not used at this level.
	 * @hide
	 **/
	private static final int THREAD_GROUP_FOREGROUND = 1;

	/**
	 * System thread group.
	 * @hide
	 **/
	public static final int THREAD_GROUP_SYSTEM = 2;

	/**
	 * Application audio thread group.
	 * @hide
	 **/
	public static final int THREAD_GROUP_AUDIO_APP = 3;

	/**
	 * System audio thread group.
	 * @hide
	 **/
	public static final int THREAD_GROUP_AUDIO_SYS = 4;

	public static final int SIGNAL_QUIT = 3;
	public static final int SIGNAL_KILL = 9;
	public static final int SIGNAL_USR1 = 10;

	/**
	 * Start a new process.
	 *
	 * <p>If processes are enabled, a new process is created and the
	 * static main() function of a <var>processClass</var> is executed there.
	 * The process will continue running after this function returns.
	 *
	 * <p>If processes are not enabled, a new thread in the caller's
	 * process is created and main() of <var>processClass</var> called there.
	 *
	 * <p>The niceName parameter, if not an empty string, is a custom name to
	 * give to the process instead of using processClass.  This allows you to
	 * make easily identifyable processes even if you are using the same base
	 * <var>processClass</var> to start them.
	 *
	 * @param processClass The class to use as the process's main entry
	 *                     point.
	 * @param niceName A more readable name to use for the process.
	 * @param uid The user-id under which the process will run.
	 * @param gid The group-id under which the process will run.
	 * @param gids Additional group-ids associated with the process.
	 * @param debugFlags Additional flags.
	 * @param targetSdkVersion The target SDK version for the app.
	 * @param seInfo null-ok SE Android information for the new process.
	 * @param zygoteArgs Additional arguments to supply to the zygote process.
	 *
	 * @return An object that describes the result of the attempt to start the process.
	 * @throws RuntimeException on fatal start failure
	 *
	 * {@hide}
	 */
	public static final ProcessStartResult start(final String processClass,
	                                             final String niceName,
	                                             int uid, int gid, int[] gids,
	                                             int debugFlags, int mountExternal,
	                                             int targetSdkVersion,
	                                             String seInfo,
	                                             String[] zygoteArgs) {
		System.out.println("NOT starting a process");

		return null;
	}

	/**
	 * retry interval for opening a zygote socket
	 */
	static final int ZYGOTE_RETRY_MILLIS = 500;

	/**
	 * Returns elapsed milliseconds of the time this process has run.
	 * @return  Returns the number of milliseconds this process has return.
	 */
	public static final native long getElapsedCpuTime();

	/**
	 * Returns the identifier of this process, which can be used with
	 * {@link #killProcess} and {@link #sendSignal}.
	 */
	public static final int myPid() {
		return Libcore.os.getpid();
	}

	/**
	 * Returns the identifier of this process' parent.
	 * @hide
	 */
	public static final int myPpid() {
		return Libcore.os.getppid();
	}

	/**
	 * Returns the identifier of the calling thread, which be used with
	 * {@link #setThreadPriority(int, int)}.
	 */
	public static final int myTid() {
		return Libcore.os.gettid();
	}

	/**
	 * Returns the identifier of this process's uid.  This is the kernel uid
	 * that the process is running under, which is the identity of its
	 * app-specific sandbox.  It is different from {@link #myUserHandle} in that
	 * a uid identifies a specific app sandbox in a specific user.
	 */
	public static final int myUid() {
		return Libcore.os.getuid();
	}

	/**
	 * Returns this process's user handle.  This is the
	 * user the process is running under.  It is distinct from
	 * {@link #myUid()} in that a particular user will have multiple
	 * distinct apps running under it each with their own uid.
	 */
	public static final UserHandle myUserHandle() {
		return new UserHandle(UserHandle.getUserId(myUid()));
	}

	/**
	 * Returns whether the given uid belongs to an application.
	 * @param uid A kernel uid.
	 * @return Whether the uid corresponds to an application sandbox running in
	 *     a specific user.
	 */
	public static boolean isApplicationUid(int uid) {
		return UserHandle.isApp(uid);
	}

	/**
	 * Return the name of this process. This name may be modified by the app via
	 * setArgV0(), so it may not reflect the original process name.
	 */
	public static String myProcessName() {
		/* AOSP: the process name ActivityThread set; ATL runs the app in its default process */
		return android.app.Application.getProcessName();
	}

	/**
	 * Returns whether the current process is in an isolated sandbox.
	 * @hide
	 */
	public static final boolean isIsolated() {
		return android.atl.ATLProcess.isIsolated();
	}

	/**
	 * Returns the UID assigned to a particular user name, or -1 if there is
	 * none.  If the given string consists of only numbers, it is converted
	 * directly to a uid.
	 */
	public static final native int getUidForName(String name);

	/** @hide ATL: the exit status by which the app asks to be started again (EX_TEMPFAIL of sysexits.h) */
	public static final int EXIT_RESTART = 75;

	/**
	 * Returns the GID assigned to a particular user name, or -1 if there is
	 * none.  If the given string consists of only numbers, it is converted
	 * directly to a gid.
	 */
	public static final native int getGidForName(String name);

	/**
	 * Returns a uid for a currently running process.
	 * @param pid the process id
	 * @return the uid of the process, or -1 if the process is not running.
	 * @hide pending API council review
	 */
	public static final int getUidForPid(int pid) {
		String[] procStatusLabels = {"Uid:"};
		long[] procStatusValues = new long[1];
		procStatusValues[0] = -1;
		Process.readProcLines("/proc/" + pid + "/status", procStatusLabels, procStatusValues);
		return (int)procStatusValues[0];
	}

	/**
	 * Returns the parent process id for a currently running process.
	 * @param pid the process id
	 * @return the parent process id of the process, or -1 if the process is not running.
	 * @hide
	 */
	public static final int getParentPid(int pid) {
		String[] procStatusLabels = {"PPid:"};
		long[] procStatusValues = new long[1];
		procStatusValues[0] = -1;
		Process.readProcLines("/proc/" + pid + "/status", procStatusLabels, procStatusValues);
		return (int)procStatusValues[0];
	}

	/**
	 * Returns the thread group leader id for a currently running thread.
	 * @param tid the thread id
	 * @return the thread group leader id of the thread, or -1 if the thread is not running.
	 *         This is same as what getpid(2) would return if called by tid.
	 * @hide
	 */
	public static final int getThreadGroupLeader(int tid) {
		String[] procStatusLabels = {"Tgid:"};
		long[] procStatusValues = new long[1];
		procStatusValues[0] = -1;
		Process.readProcLines("/proc/" + tid + "/status", procStatusLabels, procStatusValues);
		return (int)procStatusValues[0];
	}

	/**
	 * Set the priority of a thread, based on Linux priorities.
	 *
	 * @param tid The identifier of the thread/process to change.
	 * @param priority A Linux priority level, from -20 for highest scheduling
	 * priority to 19 for lowest scheduling priority.
	 *
	 * @throws IllegalArgumentException Throws IllegalArgumentException if
	 * <var>tid</var> does not exist.
	 * @throws SecurityException Throws SecurityException if your process does
	 * not have permission to modify the given thread, or to use the given
	 * priority.
	 */
	public static final void setThreadPriority(int tid, int priority)
	    throws IllegalArgumentException, SecurityException {
		if (tid < 0 || priority < -20 || priority > 19)
			throw new IllegalArgumentException("Invalid thread or priority");
		// ATL guests can share a host UID. Restrict changes to this process.
		if (tid != 0 && tid != myTid()) {
			int leader = getThreadGroupLeader(tid);
			if (leader < 0) throw new IllegalArgumentException("Unknown thread");
			if (leader != myPid()) throw new SecurityException("Thread belongs to another process");
		}
		nativeSetThreadPriority(tid, priority);
	}

	private static native void nativeSetThreadPriority(int tid, int priority);

	/**
	 * Call with 'false' to cause future calls to {@link #setThreadPriority(int)} to
	 * throw an exception if passed a background-level thread priority.  This is only
	 * effective if the JNI layer is built with GUARD_THREAD_PRIORITY defined to 1.
	 *
	 * @hide
	 */
	public static final native void setCanSelfBackground(boolean backgroundOk);

	/**
	 * Sets the scheduling group for a thread.
	 * @hide
	 * @param tid The identifier of the thread to change.
	 * @param group The target group for this thread from THREAD_GROUP_*.
	 *
	 * @throws IllegalArgumentException Throws IllegalArgumentException if
	 * <var>tid</var> does not exist.
	 * @throws SecurityException Throws SecurityException if your process does
	 * not have permission to modify the given thread, or to use the given
	 * priority.
	 * If the thread is a thread group leader, that is it's gettid() == getpid(),
	 * then the other threads in the same thread group are _not_ affected.
	 */
	public static final native void setThreadGroup(int tid, int group)
	    throws IllegalArgumentException, SecurityException;

	/**
	 * Sets the scheduling group for a process and all child threads
	 * @hide
	 * @param pid The identifier of the process to change.
	 * @param group The target group for this process from THREAD_GROUP_*.
	 *
	 * @throws IllegalArgumentException Throws IllegalArgumentException if
	 * <var>tid</var> does not exist.
	 * @throws SecurityException Throws SecurityException if your process does
	 * not have permission to modify the given thread, or to use the given
	 * priority.
	 *
	 * group == THREAD_GROUP_DEFAULT means to move all non-background priority
	 * threads to the foreground scheduling group, but to leave background
	 * priority threads alone.  group == THREAD_GROUP_BG_NONINTERACTIVE moves all
	 * threads, regardless of priority, to the background scheduling group.
	 * group == THREAD_GROUP_FOREGROUND is not allowed.
	 */
	public static final native void setProcessGroup(int pid, int group)
	    throws IllegalArgumentException, SecurityException;

	/**
	 * Return the scheduling group of requested process.
	 *
	 * @hide
	 */
	public static final native int getProcessGroup(int pid)
	    throws IllegalArgumentException, SecurityException;

	/**
	 * Set the priority of the calling thread, based on Linux priorities.  See
	 * {@link #setThreadPriority(int, int)} for more information.
	 *
	 * @param priority A Linux priority level, from -20 for highest scheduling
	 * priority to 19 for lowest scheduling priority.
	 *
	 * @throws IllegalArgumentException Throws IllegalArgumentException if
	 * <var>tid</var> does not exist.
	 * @throws SecurityException Throws SecurityException if your process does
	 * not have permission to modify the given thread, or to use the given
	 * priority.
	 *
	 * @see #setThreadPriority(int, int)
	 */
	public static final void setThreadPriority(int priority)
	    throws IllegalArgumentException, SecurityException {
		setThreadPriority(0, priority);
	}

	/**
	 * Return the current priority of a thread, based on Linux priorities.
	 *
	 * @param tid The identifier of the thread/process to change.
	 *
	 * @return Returns the current priority, as a Linux priority level,
	 * from -20 for highest scheduling priority to 19 for lowest scheduling
	 * priority.
	 *
	 * @throws IllegalArgumentException Throws IllegalArgumentException if
	 * <var>tid</var> does not exist.
	 */
	public static final native int getThreadPriority(int tid)
	    throws IllegalArgumentException;

	/**
	 * Set the scheduling policy and priority of a thread, based on Linux.
	 *
	 * @param tid The identifier of the thread/process to change.
	 * @param policy A Linux scheduling policy such as SCHED_OTHER etc.
	 * @param priority A Linux priority level in a range appropriate for the given policy.
	 *
	 * @throws IllegalArgumentException Throws IllegalArgumentException if
	 * <var>tid</var> does not exist, or if <var>priority</var> is out of range for the policy.
	 * @throws SecurityException Throws SecurityException if your process does
	 * not have permission to modify the given thread, or to use the given
	 * scheduling policy or priority.
	 *
	 * {@hide}
	 */
	public static final native void setThreadScheduler(int tid, int policy, int priority)
	    throws IllegalArgumentException;

	/**
	 * Determine whether the current environment supports multiple processes.
	 *
	 * @return Returns true if the system can run in multiple processes, else
	 * false if everything is running in a single process.
	 *
	 * @deprecated This method always returns true.  Do not use.
	 */
	@Deprecated
	public static final boolean supportsProcesses() {
		return true;
	}

	/**
	 * Set the out-of-memory badness adjustment for a process.
	 *
	 * @param pid The process identifier to set.
	 * @param amt Adjustment value -- linux allows -16 to +15.
	 *
	 * @return Returns true if the underlying system supports this
	 *         feature, else false.
	 *
	 * {@hide}
	 */
	public static final native boolean setOomAdj(int pid, int amt);

	/**
	 * Adjust the swappiness level for a process.
	 *
	 * @param pid The process identifier to set.
	 * @param is_increased Whether swappiness should be increased or default.
	 *
	 * @return Returns true if the underlying system supports this
	 *         feature, else false.
	 *
	 * {@hide}
	 */
	public static final native boolean setSwappiness(int pid, boolean is_increased);

	/**
	 * Change this process's argv[0] parameter.  This can be useful to show
	 * more descriptive information in things like the 'ps' command.
	 *
	 * @param text The new name of this process.
	 *
	 * {@hide}
	 */
	public static final native void setArgV0(String text);

	/**
	 * Kill the process with the given PID.
	 * Note that, though this API allows us to request to
	 * kill any process based on its PID, the kernel will
	 * still impose standard restrictions on which PIDs you
	 * are actually able to kill.  Typically this means only
	 * the process running the caller's packages/application
	 * and any additional processes created by that app; packages
	 * sharing a common UID will also be able to kill each
	 * other's processes.
	 */
	public static final void killProcess(int pid) {
		if (pid == Process.myPid()) {
			/* on AOSP a component of another process (android:process) kills the app's main process this
			 * way and then starts the app anew (ProcessPhoenix); its own process lives on. ATL runs all
			 * components in one process: end with EXIT_RESTART, on which a launcher starts the app again */
			if (android.app.Activity.isCreatingInOtherProcess()) {
				System.out.println("the app restarts its process (exit " + EXIT_RESTART + ")");
				System.exit(EXIT_RESTART);
			}
			System.out.println("the app called killProcess on itself");
			System.exit(0);
		}

		/* a restart activity in another process of the app (android:process: Gmail, OsmAnd) kills the main process
		 * and starts the app anew: ATL ends the main process with EXIT_RESTART, as above */
		if (android.atl.ATLProcess.isSecondary() && android.atl.ATLProcess.restartMainProcess(pid))
			return;
		sendSignal(pid, SIGNAL_KILL);
	}

	/**
	 * @hide
	 */
	public static final native int setUid(int uid);

	/**
	 * @hide
	 */
	public static final native int setGid(int uid);

	/**
	 * Send a signal to the given process.
	 *
	 * @param pid The pid of the target process.
	 * @param signal The signal to send.
	 */
	public static final native void sendSignal(int pid, int signal);

	/**
	 * @hide
	 * Private impl for avoiding a log message...  DO NOT USE without doing
	 * your own log, or the Android Illuminati will find you some night and
	 * beat you up.
	 */
	public static final void killProcessQuiet(int pid) {
		sendSignalQuiet(pid, SIGNAL_KILL);
	}

	/**
	 * @hide
	 * Private impl for avoiding a log message...  DO NOT USE without doing
	 * your own log, or the Android Illuminati will find you some night and
	 * beat you up.
	 */
	public static final native void sendSignalQuiet(int pid, int signal);

	/**
	 * @hide
	 */
	public static final long getFreeMemory() {
		long[] sizes = new long[2];
		readProcLines("/proc/meminfo", new String[]{"MemFree:", "Cached:"}, sizes);
		return (sizes[0] + sizes[1]) * 1024L;
	}

	/**
	 * @hide
	 */
	public static final long getTotalMemory() {
		long[] sizes = new long[1];
		readProcLines("/proc/meminfo", new String[]{"MemTotal:"}, sizes);
		return sizes[0] * 1024L;
	}

	/**
	 * @hide
	 */
	public static final void readProcLines(String path, String[] reqFields, long[] outSizes) {
		if (outSizes.length < reqFields.length)
			throw new IllegalArgumentException("Missing output slots");
		try (BufferedReader reader = new BufferedReader(new FileReader(path))) {
			int remaining = reqFields.length;
			String line;
			while (remaining > 0 && (line = reader.readLine()) != null) {
				for (int i = 0; i < reqFields.length; i++) {
					if (!line.startsWith(reqFields[i]))
						continue;
					int start = reqFields[i].length();
					while (start < line.length() && Character.isWhitespace(line.charAt(start)))
						start++;
					int end = start;
					if (end < line.length() && line.charAt(end) == '-')
						end++;
					while (end < line.length() && line.charAt(end) >= '0' && line.charAt(end) <= '9')
						end++;
					try {
						outSizes[i] = Long.parseLong(line.substring(start, end));
						remaining--;
					} catch (NumberFormatException ignored) {}
					break;
				}
			}
		} catch (IOException ignored) {
			// A process can disappear between reading its pid and opening status.
			// Keep caller-supplied sentinels for fields that could not be read.
		}
	}

	/**
	 * @hide
	 */
	public static final int[] getPids(String path, int[] lastArray) {
		String[] names = new File(path).list();
		if (names == null)
			return null;
		int[] pids = lastArray == null ? new int[0] : lastArray;
		int count = 0;
		for (String name : names) {
			if (name.isEmpty() || name.charAt(0) < '0' || name.charAt(0) > '9')
				continue;
			int pid;
			try {
				pid = Integer.parseInt(name);
			} catch (NumberFormatException invalid) {
				continue;
			}
			if (count == pids.length)
				pids = Arrays.copyOf(pids, Math.max(10, count * 2));
			pids[count++] = pid;
		}
		Arrays.sort(pids, 0, count);
		Arrays.fill(pids, count, pids.length, -1);
		return pids;
	}

	/**
	 * @hide
	 */
	public static final int PROC_TERM_MASK = 0xff;
	/**
	 * @hide
	 */
	public static final int PROC_ZERO_TERM = 0;
	/**
	 * @hide
	 */
	public static final int PROC_SPACE_TERM = (int)' ';
	/**
	 * @hide
	 */
	public static final int PROC_TAB_TERM = (int)'\t';
	/**
	 * @hide
	 */
	public static final int PROC_COMBINE = 0x100;
	/**
	 * @hide
	 */
	public static final int PROC_PARENS = 0x200;
	/**
	 * @hide
	 */
	public static final int PROC_QUOTES = 0x400;
	/**
	 * @hide
	 */
	public static final int PROC_OUT_STRING = 0x1000;
	/**
	 * @hide
	 */
	public static final int PROC_OUT_LONG = 0x2000;
	/**
	 * @hide
	 */
	public static final int PROC_OUT_FLOAT = 0x4000;
	public static final int PROC_CHAR = 0x800;

	/**
	 * @hide
	 */
	public static final boolean readProcFile(String file, int[] format,
	                                         String[] outStrings, long[] outLongs, float[] outFloats) {
		try (FileInputStream input = new FileInputStream(file)) {
			byte[] buffer = new byte[4096];
			int size = input.read(buffer);
			return size > 0 && parseProcLine(buffer, 0, size, format, outStrings, outLongs, outFloats);
		} catch (IOException ignored) {
			return false;
		}
	}

	/**
	 * @hide
	 */
	public static final boolean parseProcLine(byte[] buffer, int startIndex, int endIndex,
	                                          int[] format, String[] outStrings, long[] outLongs, float[] outFloats) {
		if (startIndex < 0 || endIndex > buffer.length || endIndex < startIndex)
			throw new IndexOutOfBoundsException();
		int offset = startIndex, output = 0;
		for (int spec : format) {
			if (offset >= endIndex)
				return false;
			byte term = (byte)(spec & PROC_TERM_MASK);
			boolean parens = (spec & PROC_PARENS) != 0 && buffer[offset] == '(';
			boolean quoted = (spec & PROC_QUOTES) != 0 && buffer[offset] == '"';
			int start = offset, end;
			if (parens || quoted) {
				start = ++offset;
				byte close = (byte)(parens ? ')' : '"');
				while (offset < endIndex && buffer[offset] != close)
					offset++;
				if (offset == endIndex)
					return false;
				end = offset++;
				while (offset < endIndex && buffer[offset] != term)
					offset++;
			} else {
				while (offset < endIndex && buffer[offset] != term)
					offset++;
				end = offset;
			}
			if (offset < endIndex)
				offset++;
			if ((spec & PROC_COMBINE) != 0)
				while (offset < endIndex && buffer[offset] == term)
					offset++;
			if ((spec & (PROC_OUT_STRING | PROC_OUT_LONG | PROC_OUT_FLOAT)) == 0)
				continue;
			String value = new String(buffer, start, end - start, StandardCharsets.UTF_8);
			if ((spec & PROC_OUT_STRING) != 0 && outStrings != null && output < outStrings.length)
				outStrings[output] = value;
			if ((spec & PROC_OUT_LONG) != 0 && outLongs != null && output < outLongs.length) {
				try {
					outLongs[output] = (spec & PROC_CHAR) != 0 && start < end
							? buffer[start] & 0xff : Long.parseLong(value.trim());
				} catch (NumberFormatException ignored) {
					outLongs[output] = 0;
				}
			}
			if ((spec & PROC_OUT_FLOAT) != 0 && outFloats != null && output < outFloats.length) {
				try {
					outFloats[output] = Float.parseFloat(value);
				} catch (NumberFormatException ignored) {
					outFloats[output] = 0;
				}
			}
			output++;
		}
		return true;
	}

	/**
	 * @hide
	 */
	public static final int[] getPidsForCommands(String[] cmds) {
		int[] pids = getPids("/proc", null);
		if (pids == null)
			return null;
		int count = 0;
		int[] format = {PROC_ZERO_TERM | PROC_OUT_STRING};
		String[] name = new String[1];
		for (int pid : pids) {
			if (pid == -1)
				break;
			if (readProcFile("/proc/" + pid + "/cmdline", format, name, null, null)) {
				for (String command : cmds) {
					if (name[0].equals(command)) {
						pids[count++] = pid;
						break;
					}
				}
			}
		}
		return Arrays.copyOf(pids, count);
	}

	/**
	 * Gets the total Pss value for a given process, in bytes.
	 *
	 * @param pid the process to the Pss for
	 * @return the total Pss value for the given process in bytes,
	 *  or -1 if the value cannot be determined
	 * @hide
	 */
	public static final long getPss(int pid) {
		long kb = Debug.readPss(pid);
		return kb < 0 ? -1 : kb * 1024L;
	}

	/**
	 * Specifies the outcome of having started a process.
	 * @hide
	 */
	public static final class ProcessStartResult {
		/**
		 * The PID of the newly started process.
		 * Always >= 0.  (If the start failed, an exception will have been thrown instead.)
		 */
		public int pid;

		/**
		 * True if the process was started with a wrapper attached.
		 */
		public boolean usingWrapper;
	}

	public static final native boolean is64Bit();

	// Allocator counters for Debug, sampled together when both are requested.
	static native long nativeHeapBytes(boolean allocated, boolean free);

	public static long getStartUptimeMillis() {
		return startTimes().uptime;
	}

	// /proc stat field 22 is measured in clock ticks since boot, including
	// suspend. Capture the offset to the uptime clock once per fork.
	private static final class StartTimes {
		final int pid;
		final long elapsed, uptime;

		StartTimes(int pid) {
			this.pid = pid;
			long bootNow = SystemClock.elapsedRealtime();
			long upNow = SystemClock.uptimeMillis();
			long start = bootNow;
			try (BufferedReader reader = new BufferedReader(new FileReader("/proc/self/stat"))) {
				String stat = reader.readLine();
				// The command name in parentheses can itself contain spaces and ')'.
				int close = stat == null ? -1 : stat.lastIndexOf(')');
				if (close > 0) {
					String[] fields = stat.substring(close + 1).trim().split(" +", 21);
					long ticks = Libcore.os.sysconf(android.system.OsConstants._SC_CLK_TCK);
					if (fields.length >= 20 && ticks > 0)
						start = Long.parseLong(fields[19]) * 1000L / ticks;
				}
			} catch (IOException | NumberFormatException ignored) {}
			elapsed = Math.min(start, bootNow);
			uptime = Math.max(0, upNow - (bootNow - elapsed));
		}
	}

	private static volatile StartTimes start;
	private static StartTimes startTimes() {
		StartTimes times = start;
		int pid = myPid();
		if (times == null || times.pid != pid)
			start = times = new StartTimes(pid);
		return times;
	}

	/* AOSP getStartRequestedUptimeMillis(): the time the zygote was asked to fork; ATL has no zygote, so the
	 * request is the start */
	public static long getStartRequestedUptimeMillis() {
		return getStartUptimeMillis();
	}

	public static final int FIRST_SDK_SANDBOX_UID = 20000;
	public static final int LAST_SDK_SANDBOX_UID = 29999;
	public static final int FIRST_APP_ZYGOTE_ISOLATED_UID = 90000;
	public static final int LAST_APP_ZYGOTE_ISOLATED_UID = 98999;

	/* AOSP isIsolatedUid(): isolated and app zygote isolated uid ranges of the app id */
	public static final boolean isIsolatedUid(int uid) {
		uid = UserHandle.getAppId(uid);
		return (uid >= FIRST_ISOLATED_UID && uid <= LAST_ISOLATED_UID)
				|| (uid >= FIRST_APP_ZYGOTE_ISOLATED_UID && uid <= LAST_APP_ZYGOTE_ISOLATED_UID);
	}

	/* AOSP isSdkSandboxUid() */
	public static final boolean isSdkSandboxUid(int uid) {
		uid = UserHandle.getAppId(uid);
		return (uid >= FIRST_SDK_SANDBOX_UID && uid <= LAST_SDK_SANDBOX_UID);
	}

	/* AOSP getAppUidForSdkSandboxUid() */
	public static final int getAppUidForSdkSandboxUid(int uid) {
		if (!isSdkSandboxUid(uid)) {
			throw new IllegalArgumentException("Input UID is not an SDK sandbox UID");
		}
		return uid - (FIRST_SDK_SANDBOX_UID - FIRST_APPLICATION_UID);
	}

	/* AOSP getSdkSandboxUidForAppUid() */
	public static final int getSdkSandboxUidForAppUid(int uid) {
		if (!isApplicationUid(uid)) {
			throw new IllegalArgumentException("Input UID is not an app UID");
		}
		return uid + (FIRST_SDK_SANDBOX_UID - FIRST_APPLICATION_UID);
	}

	/* AOSP getExclusiveCores(): the cores the scheduler reserved for the foreground app; a desktop reserves none,
	 * which is the answer "length zero if no CPU cores are exclusively reserved" */
	public static final int[] getExclusiveCores() {
		return new int[0];
	}

	/* AOSP getStartRequestedElapsedRealtime(): before the zygote fork; ATL has no zygote, the request is the start */
	public static long getStartRequestedElapsedRealtime() {
		return getStartElapsedRealtime();
	}

	/* AOSP isSdkSandbox() = isSdkSandboxUid(myUid()); sandbox uids are 20000..29999, an app's is not */
	public static final boolean isSdkSandbox() {
		int uid = myUid();
		return uid >= 20000 && uid <= 29999;
	}

	public static long getStartElapsedRealtime() {
		return startTimes().elapsed;
	}
}
