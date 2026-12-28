package android.content.pm;

import android.app.Activity;
import android.app.AppOpsManager;
import android.atl.ATLLoadedApp;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentSender;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.Process;
import android.os.storage.StorageManager;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.util.ArrayMap;
import android.util.ArraySet;
import android.util.Slog;
import android.util.SparseArray;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Random;
import java.util.Set;
import java.util.concurrent.Executor;

/* AOSP core/java/android/content/pm/PackageInstaller.java (android14-release): the public API an app store uses
 * (sessions, splits, commit with status to an IntentSender, session callbacks).
 *
 * On Android PackageInstallerService keeps the sessions and the system's PackageInstaller app asks the user. ATL
 * keeps the sessions of this process, staged in the app's cache. A commit always needs the user, as on AOSP for an
 * installer without INSTALL_PACKAGES: the receiver gets STATUS_PENDING_USER_ACTION with an ACTION_CONFIRM_INSTALL
 * intent, and when the app starts that intent, ATL hands the staged APKs to the program in ATL_INSTALL_COMMAND
 * (e.g. the launcher that runs ATL), which asks the user and installs:
 *
 *   $ATL_INSTALL_COMMAND APK... (base and split APKs), environment ATL_INSTALLER_PACKAGE / ATL_INSTALLER_LABEL
 *   (the installer of the session: the package whose context made it, AOSP's installerPackageName)
 *   exit status = PackageInstaller.STATUS_* (0 installed, 3 aborted by the user, 7 incompatible, others failed),
 *   the last line on stderr = EXTRA_STATUS_MESSAGE
 *
 * Without ATL_INSTALL_COMMAND a single APK goes to "android-translation-layer --install" (as ACTION_INSTALL_PACKAGE). */
public class PackageInstaller {
	private static final String TAG = "PackageInstaller";

	public static final String ACTION_SESSION_DETAILS = "android.content.pm.action.SESSION_DETAILS";
	public static final String ACTION_SESSION_COMMITTED = "android.content.pm.action.SESSION_COMMITTED";
	public static final String ACTION_SESSION_UPDATED = "android.content.pm.action.SESSION_UPDATED";
	public static final String ACTION_CONFIRM_INSTALL = "android.content.pm.action.CONFIRM_INSTALL";
	public static final String EXTRA_SESSION_ID = "android.content.pm.extra.SESSION_ID";
	public static final String EXTRA_SESSION = "android.content.pm.extra.SESSION";
	public static final String EXTRA_PACKAGE_NAME = "android.content.pm.extra.PACKAGE_NAME";
	public static final String EXTRA_STATUS = "android.content.pm.extra.STATUS";
	public static final String EXTRA_STATUS_MESSAGE = "android.content.pm.extra.STATUS_MESSAGE";
	public static final String EXTRA_LEGACY_STATUS = "android.content.pm.extra.LEGACY_STATUS";

	public static final int STATUS_PENDING_USER_ACTION = -1;
	public static final int STATUS_SUCCESS = 0;
	public static final int STATUS_FAILURE = 1;
	public static final int STATUS_FAILURE_BLOCKED = 2;
	public static final int STATUS_FAILURE_ABORTED = 3;
	public static final int STATUS_FAILURE_INVALID = 4;
	public static final int STATUS_FAILURE_CONFLICT = 5;
	public static final int STATUS_FAILURE_STORAGE = 6;
	public static final int STATUS_FAILURE_INCOMPATIBLE = 7;
	public static final int STATUS_FAILURE_TIMEOUT = 8;

	public static final int PACKAGE_SOURCE_UNSPECIFIED = 0;
	public static final int PACKAGE_SOURCE_OTHER = 1;
	public static final int PACKAGE_SOURCE_STORE = 2;
	public static final int PACKAGE_SOURCE_LOCAL_FILE = 3;
	public static final int PACKAGE_SOURCE_DOWNLOADED_FILE = 4;

	/* the sessions of this process (AOSP: PackageInstallerService.mSessions) */
	private static final SparseArray<SessionState> sSessions = new SparseArray<>();
	private static final Random sRandom = new Random();
	private static final List<CallbackDelegate> sCallbacks = new ArrayList<>();

	/* AOSP mInstallerPackageName: the package of the context whose package manager made this PackageInstaller
	 * (ApplicationPackageManager.getPackageInstaller() passes mContext.getPackageName()) */
	private final String mInstallerPackageName;

	public PackageInstaller() {
		this(ownPackage());
	}

	/** @hide */
	public PackageInstaller(String installerPackageName) {
		mInstallerPackageName = installerPackageName;
	}

	private static final class SessionState {
		final int sessionId;
		final SessionParams params;
		final File stageDir;
		final String installer;
		final List<SessionOutput> writers = new ArrayList<>();
		float progress;
		volatile boolean sealed;
		boolean installing;
		boolean active;
		IntentSender statusReceiver;

		SessionState(int sessionId, SessionParams params, File stageDir, String installer) {
			this.sessionId = sessionId;
			this.params = params;
			this.stageDir = stageDir;
			this.installer = installer;
		}

		SessionInfo info() {
			SessionInfo info = new SessionInfo();
			info.sessionId = sessionId;
			info.installerPackageName = params.installerPackageName != null ? params.installerPackageName : installer;
			info.progress = progress;
			info.sealed = sealed;
			info.active = active;
			info.mode = params.mode;
			info.sizeBytes = params.sizeBytes;
			info.appPackageName = params.appPackageName;
			info.appIcon = params.appIcon;
			info.appLabel = params.appLabel;
			info.installLocation = params.installLocation;
			info.originatingUri = params.originatingUri;
			info.originatingUid = params.originatingUid;
			info.referrerUri = params.referrerUri;
			info.installReason = params.installReason;
			info.installScenario = params.installScenario;
			info.installFlags = params.installFlags;
			info.grantedRuntimePermissions = params.getLegacyGrantedRuntimePermissions();
			info.whitelistedRestrictedPermissions = params.whitelistedRestrictedPermissions == null
			    ? null : new ArrayList<>(params.whitelistedRestrictedPermissions);
			info.autoRevokePermissionsMode = params.autoRevokePermissionsMode;
			info.isMultiPackage = params.isMultiPackage;
			info.packageSource = params.packageSource;
			info.requireUserAction = params.requireUserAction;
			return info;
		}
	}

	private static final class CallbackDelegate {
		final LauncherApps launcher;
		final SessionCallback callback;
		final Executor executor;

		CallbackDelegate(LauncherApps launcher, SessionCallback callback, Executor executor) {
			this.launcher = launcher;
			this.callback = Objects.requireNonNull(callback);
			this.executor = Objects.requireNonNull(executor);
		}
	}

	private static String ownPackage() {
		return ATLLoadedApp.getPrimaryApplication().pkg.packageName;
	}

	private static Context appContext() {
		return ATLLoadedApp.getPrimaryApplication().getApplication();
	}

	private interface CallbackCall {
		void call(SessionCallback callback);
	}

	private static void notifyCallbacks(final CallbackCall call) {
		List<CallbackDelegate> delegates;
		synchronized (sCallbacks) {
			delegates = new ArrayList<>(sCallbacks);
		}
		for (CallbackDelegate d : delegates) {
			try {
				d.executor.execute(() -> call.call(d.callback));
			} catch (RuntimeException e) {
				// A rejected callback must not interrupt creation or cleanup of a session.
				Slog.w(TAG, "Session callback failed", e);
			}
		}
	}

	private static SessionState session(int sessionId) {
		synchronized (sSessions) {
			return sSessions.get(sessionId);
		}
	}

	public int createSession(SessionParams params) throws IOException {
		SessionParams snapshot = params.copy();
		// The launcher accepts a single package with its splits. Reject an unsupported
		// atomic parent before allocating an id or creating a staging directory.
		if (snapshot.isMultiPackage)
			throw new UnsupportedOperationException("multi-package sessions are not supported");
		if (snapshot.mode != SessionParams.MODE_FULL_INSTALL && snapshot.mode != SessionParams.MODE_INHERIT_EXISTING)
			throw new IllegalArgumentException("Invalid install mode: " + snapshot.mode);
		final int sessionId;
		SessionState state;
		synchronized (sSessions) {
			/* AOSP PackageInstallerService.allocateSessionIdLocked(): random positive ids */
			int id;
			do {
				id = sRandom.nextInt(Integer.MAX_VALUE - 1) + 1;
			} while (sSessions.get(id) != null);
			sessionId = id;
			File stageDir = new File(new File(appContext().getCacheDir(), "atl_install_sessions"), "vmdl" + sessionId + ".tmp");
			if (!stageDir.mkdirs() && !stageDir.isDirectory())
				throw new IOException("Failed to create session directory " + stageDir);
			state = new SessionState(sessionId, snapshot, stageDir, mInstallerPackageName);
			sSessions.put(sessionId, state);
		}
		notifyCallbacks(new CallbackCall() {
			public void call(SessionCallback cb) { cb.onCreated(sessionId); }
		});
		return sessionId;
	}

	public Session openSession(int sessionId) throws IOException {
		SessionState state = session(sessionId);
		if (state == null)
			throw new SecurityException("Caller has no access to session " + sessionId);
		if (state.sealed)
			throw new SecurityException("Session " + sessionId + " is sealed");
		if (!state.active) {
			state.active = true;
			notifyCallbacks(new CallbackCall() {
				public void call(SessionCallback cb) { cb.onActiveChanged(sessionId, true); }
			});
		}
		return new Session(state);
	}

	public SessionInfo getSessionInfo(int sessionId) {
		SessionState state = session(sessionId);
		return state != null ? state.info() : null;
	}

	public List<SessionInfo> getAllSessions() {
		List<SessionInfo> list = new ArrayList<>();
		synchronized (sSessions) {
			for (int i = 0; i < sSessions.size(); i++)
				list.add(sSessions.valueAt(i).info());
		}
		return list;
	}

	public List<SessionInfo> getMySessions() {
		return getAllSessions();
	}

	public void abandonSession(int sessionId) {
		SessionState state = session(sessionId);
		if (state == null)
			throw new SecurityException("Caller has no access to session " + sessionId);
		abandon(state);
	}

	public void updateSessionAppIcon(int sessionId, Bitmap appIcon) {
		synchronized (sSessions) {
			SessionState state = sSessions.get(sessionId);
			if (state == null) return;
			state.params.appIcon = appIcon;
		}
		notifyCallbacks(cb -> cb.onBadgingChanged(sessionId));
	}

	public void updateSessionAppLabel(int sessionId, CharSequence appLabel) {
		String label = appLabel != null ? appLabel.toString() : null;
		synchronized (sSessions) {
			SessionState state = sSessions.get(sessionId);
			if (state == null) return;
			state.params.appLabel = label;
		}
		notifyCallbacks(cb -> cb.onBadgingChanged(sessionId));
	}

	public void registerSessionCallback(SessionCallback callback) {
		registerSessionCallback(callback, new Handler(Looper.getMainLooper()));
	}

	public void registerSessionCallback(SessionCallback callback, Handler handler) {
		Handler target = handler != null ? handler : new Handler(Looper.getMainLooper());
		registerSessionCallback(null, callback, target::post);
	}

	static void registerSessionCallback(LauncherApps launcher, SessionCallback callback, Executor executor) {
		synchronized (sCallbacks) {
			sCallbacks.add(new CallbackDelegate(launcher, callback, executor));
		}
	}

	public void unregisterSessionCallback(SessionCallback callback) {
		unregisterSessionCallback(null, callback);
	}

	static void unregisterSessionCallback(LauncherApps launcher, SessionCallback callback) {
		synchronized (sCallbacks) {
			for (int i = sCallbacks.size() - 1; i >= 0; i--)
				if (sCallbacks.get(i).launcher == launcher && sCallbacks.get(i).callback == callback)
					sCallbacks.remove(i);
		}
	}

	private static void deleteRecursively(File f) {
		File[] children = java.nio.file.Files.isSymbolicLink(f.toPath()) ? null : f.listFiles();
		if (children != null)
			for (File c : children)
				deleteRecursively(c);
		f.delete();
	}

	private static boolean removeSession(SessionState state) {
		synchronized (sSessions) {
			if (sSessions.get(state.sessionId) != state)
				return false;
			sSessions.remove(state.sessionId);
			return true;
		}
	}

	/* A queued request for confirmation must not outlive an abandoned session. */
	private static void abandon(SessionState state) {
		if (!removeSession(state))
			return;
		if (state.sealed) {
			new Handler(Looper.getMainLooper()).post(() ->
			    sendStatus(state, STATUS_FAILURE_ABORTED, "Session was abandoned", null));
		}
		destroy(state, false);
	}

	private static void destroy(SessionState state, final boolean success) {
		List<SessionOutput> writers;
		synchronized (sSessions) {
			writers = new ArrayList<>(state.writers);
		}
		for (SessionOutput writer : writers)
			libcore.io.IoUtils.closeQuietly(writer);
		deleteRecursively(state.stageDir);
		final int sessionId = state.sessionId;
		notifyCallbacks(new CallbackCall() {
			public void call(SessionCallback cb) { cb.onFinished(sessionId, success); }
		});
	}

	/* AOSP PackageInstallerSession.sendOnPackageInstalled()/sendPendingUserActionIntent(): the fill-in intent
	 * for the IntentSender given to commit() */
	private static boolean sendStatus(SessionState state, int status, String message, Intent confirm) {
		Intent fillIn = new Intent();
		fillIn.putExtra(EXTRA_SESSION_ID, state.sessionId);
		fillIn.putExtra(EXTRA_STATUS, status);
		if (state.params.appPackageName != null)
			fillIn.putExtra(EXTRA_PACKAGE_NAME, state.params.appPackageName);
		if (message != null)
			fillIn.putExtra(EXTRA_STATUS_MESSAGE, message);
		if (confirm != null)
			fillIn.putExtra(Intent.EXTRA_INTENT, confirm);
		Slog.i(TAG, "session " + state.sessionId + " (" + state.params.appPackageName + "): status " + status);
		try {
			state.statusReceiver.sendIntent(appContext(), 0, fillIn, null, null);
			return true;
		} catch (IntentSender.SendIntentException e) {
			Slog.w(TAG, "status for session " + state.sessionId + " not delivered: " + e);
			return false;
		}
	}

	/* Called by startActivity() for ACTION_CONFIRM_INSTALL, which on AOSP opens the system's
	 * PackageInstallerActivity. Returns false for other intents. */
	public static boolean handleConfirmIntent(Intent intent) {
		if (intent == null || !ACTION_CONFIRM_INSTALL.equals(intent.getAction()))
			return false;
		final SessionState state;
		synchronized (sSessions) {
			state = sSessions.get(intent.getIntExtra(EXTRA_SESSION_ID, -1));
			if (state == null || !state.sealed || state.installing) {
				Slog.w(TAG, "Ignoring stale or duplicate install confirmation");
				return true;
			}
			state.installing = true;
		}
		new Thread(new Runnable() {
			@Override
			public void run() {
				install(state);
			}
		}, "PackageInstaller-" + state.sessionId).start();
		return true;
	}

	/* the base APK first, then the splits in name order (AOSP sorts nothing, but a launcher needs the base) */
	private static List<String> stagedApks(SessionState state) {
		File[] files = state.stageDir.listFiles();
		List<String> apks = new ArrayList<>();
		if (files == null)
			return apks;
		Arrays.sort(files);
		for (File f : files)
			if (f.isFile())
				apks.add(f.getAbsolutePath());
		return apks;
	}

	private static String[] runInstaller(List<String> apks, String installer) {
		if (apks.isEmpty())
			return new String[] {String.valueOf(STATUS_FAILURE_INVALID), "No APKs in session"};
		List<String> command = new ArrayList<>();
		String installCommand = System.getenv("ATL_INSTALL_COMMAND");
		if (installCommand != null && !installCommand.trim().isEmpty()) {
			command.addAll(Arrays.asList(installCommand.trim().split("\\s+")));
			command.addAll(apks);
		} else if (apks.size() == 1) {
			command.addAll(Arrays.asList("/usr/bin/env", "android-translation-layer", "--install", apks.get(0)));
		} else {
			return new String[] {String.valueOf(STATUS_FAILURE_INCOMPATIBLE), "Split APKs need ATL_INSTALL_COMMAND"};
		}
		return runLauncher(command, installer);
	}

	private static void install(final SessionState state) {
		List<String> apks = stagedApks(state);
		if (session(state.sessionId) != state)
			return;
		String[] result = runInstaller(apks, state.installer);
		final int finalStatus = Integer.parseInt(result[0]);
		final String finalMessage = finalStatus == STATUS_SUCCESS ? null : result[1];
		if (finalMessage != null)
			Slog.i(TAG, "session " + state.sessionId + ": " + finalMessage);
		/* the receiver runs on the main thread, as broadcasts do */
		new Handler(Looper.getMainLooper()).post(new Runnable() {
			@Override
			public void run() {
				if (!removeSession(state))
					return;
				try {
					sendStatus(state, finalStatus, finalMessage, null);
				} finally {
					destroy(state, finalStatus == STATUS_SUCCESS);
				}
			}
		});
	}

	/* Legacy ACTION_INSTALL_PACKAGE uses the same launcher and confirmation as
	 * a session. A content URI names a provider document, so copy its bytes
	 * while the grant is valid. Only the temporary copy belongs to ATL. */
	private static int installUri(Uri uri, String installer) {
		File copy = null;
		try {
			File apk;
			if (uri != null && ContentResolver.SCHEME_CONTENT.equals(uri.getScheme())) {
				try (InputStream in = appContext().getContentResolver().openInputStream(uri)) {
					if (in == null)
						return STATUS_FAILURE_INVALID;
					copy = File.createTempFile("atl-install-", ".apk", appContext().getCacheDir());
					try (OutputStream out = new FileOutputStream(copy)) {
						byte[] buffer = new byte[65536];
						int count;
						while ((count = in.read(buffer)) != -1)
							out.write(buffer, 0, count);
					}
				}
				apk = copy;
			} else if (uri != null && ContentResolver.SCHEME_FILE.equals(uri.getScheme()) && uri.getPath() != null) {
				apk = new File(uri.getPath());
			} else {
				return STATUS_FAILURE_INVALID;
			}
			if (!apk.isFile() || !apk.canRead() || apk.length() == 0)
				return STATUS_FAILURE_INVALID;
			return Integer.parseInt(runInstaller(Arrays.asList(apk.getAbsolutePath()), installer)[0]);
		} catch (IOException | RuntimeException e) {
			Slog.w(TAG, "Cannot install APK", e);
			return STATUS_FAILURE;
		} finally {
			if (copy != null && !copy.delete())
				Slog.w(TAG, "Cannot delete temporary APK " + copy);
		}
	}

	/* Runs the launcher's command (ATL_INSTALL_COMMAND, ATL_UNINSTALL_COMMAND) with the caller as installer:
	 * { status (exit status as PackageInstaller.STATUS_*), last line on stderr or the exception } */
	private static String[] runLauncher(List<String> command, String installer) {
		try {
			ProcessBuilder pb = new ProcessBuilder(command);
			Map<String, String> env = pb.environment();
			env.put("ATL_INSTALLER_PACKAGE", installer);
			CharSequence label = null;
			try {
				label = appContext().getPackageManager().getApplicationInfo(installer, 0).loadLabel(appContext().getPackageManager());
			} catch (PackageManager.NameNotFoundException e) {
			}
			env.put("ATL_INSTALLER_LABEL", label != null ? label.toString() : installer);
			pb.redirectOutput(ProcessBuilder.Redirect.INHERIT);
			java.lang.Process p = pb.start();
			String lastLine = null;
			try (BufferedReader err = new BufferedReader(new InputStreamReader(p.getErrorStream()))) {
				String line;
				while ((line = err.readLine()) != null) {
					System.err.println(line);
					if (!line.trim().isEmpty())
						lastLine = line.trim();
				}
			}
			int exit = p.waitFor();
			int status = (exit >= STATUS_SUCCESS && exit <= STATUS_FAILURE_TIMEOUT) ? exit : STATUS_FAILURE;
			return new String[] {String.valueOf(status), lastLine};
		} catch (IOException | InterruptedException e) {
			return new String[] {String.valueOf(STATUS_FAILURE), e.toString()};
		}
	}

	private static List<String> launcherCommand(String variable, String packageName) {
		String command = System.getenv(variable);
		if (command == null || command.trim().isEmpty())
			return null;
		List<String> out = new ArrayList<>(Arrays.asList(command.trim().split("\\s+")));
		out.add(packageName);
		return out;
	}

	/* AOSP: PackageInstallerService.uninstall() through the system's UninstallerActivity, which asks the user.
	 * ATL hands the package to ATL_UNINSTALL_COMMAND (the launcher asks and uninstalls; exit status as for
	 * installs) and, like the system, tells the app with ACTION_PACKAGE_REMOVED. `done` gets the status. */
	private static void uninstallPackage(final String packageName, final java.util.function.IntConsumer done) {
		new Thread(new Runnable() {
			@Override
			public void run() {
				List<String> command = launcherCommand("ATL_UNINSTALL_COMMAND", packageName);
				final int status;
				if (command == null || !android.atl.ATLLoadedAppManager.isInstalled(packageName)) {
					Slog.w(TAG, "cannot uninstall " + packageName + (command == null ? ": no ATL_UNINSTALL_COMMAND" : ": not installed"));
					status = STATUS_FAILURE;
				} else {
					status = Integer.parseInt(runLauncher(command, ownPackage())[0]);
				}
				Slog.i(TAG, "uninstall " + packageName + ": status " + status);
				new Handler(Looper.getMainLooper()).post(new Runnable() {
					@Override
					public void run() {
						if (status == STATUS_SUCCESS) {
							Intent removed = new Intent(Intent.ACTION_PACKAGE_REMOVED, Uri.fromParts("package", packageName, null));
							removed.putExtra(Intent.EXTRA_REPLACING, false);
							appContext().sendBroadcast(removed);
						}
						done.accept(status);
					}
				});
			}
		}, "PackageInstaller-uninstall").start();
	}

	public void uninstall(final String packageName, final IntentSender statusReceiver) {
		uninstallPackage(packageName, new java.util.function.IntConsumer() {
			@Override
			public void accept(int status) {
				if (statusReceiver == null)
					return;
				Intent fillIn = new Intent();
				fillIn.putExtra(EXTRA_PACKAGE_NAME, packageName);
				fillIn.putExtra(EXTRA_STATUS, status);
				try {
					statusReceiver.sendIntent(appContext(), 0, fillIn, null, null);
				} catch (IntentSender.SendIntentException e) {
					Slog.w(TAG, "uninstall status not delivered: " + e);
				}
			}
		});
	}

	/* AOSP uninstall(VersionedPackage, ...): ATL has a single version of an installed package, so the version code is
	 * not compared and the flags (delete flags of the package manager) are not used */
	public void uninstall(VersionedPackage versionedPackage, int flags, IntentSender statusReceiver) {
		java.util.Objects.requireNonNull(versionedPackage, "versionedPackage cannot be null");
		uninstall(versionedPackage.getPackageName(), statusReceiver);
	}

	public void uninstall(VersionedPackage versionedPackage, IntentSender statusReceiver) {
		uninstall(versionedPackage, 0 /*flags*/, statusReceiver);
	}

	/* package:<name> and market: intents (AOSP: the system's UninstallerActivity and Settings' app info; the store
	 * app that has a filter for market:). None of them goes to the desktop's «Open with». Returns false for other
	 * intents; `result` (may be null) gets an activity result: RESULT_OK, RESULT_CANCELED, or 1
	 * (RESULT_FIRST_USER, failed) like UninstallerActivity with EXTRA_RETURN_RESULT. */
	public static boolean handlePackageIntent(Context context, Intent intent, final java.util.function.IntConsumer result) {
		Uri data = intent != null ? intent.getData() : null;
		if (intent != null && intent.getComponent() == null && Intent.ACTION_INSTALL_PACKAGE.equals(intent.getAction())) {
			String installer = context.getPackageName();
			boolean reportFailure = intent.getBooleanExtra(Intent.EXTRA_RETURN_RESULT, false);
			new Thread(() -> {
				int status = installUri(data, installer);
				if (result != null) {
					int code = status == STATUS_SUCCESS ? Activity.RESULT_OK :
					    status == STATUS_FAILURE_ABORTED || !reportFailure ? Activity.RESULT_CANCELED : Activity.RESULT_FIRST_USER;
					new Handler(Looper.getMainLooper()).post(() -> result.accept(code));
				}
			}, "PackageInstaller-install").start();
			return true;
		}
		if (data == null)
			return false;
		String action = intent.getAction();
		if ("package".equals(data.getScheme())) {
			String packageName = data.getSchemeSpecificPart();
			if (Intent.ACTION_DELETE.equals(action) || Intent.ACTION_UNINSTALL_PACKAGE.equals(action)) {
				uninstallPackage(packageName, new java.util.function.IntConsumer() {
					@Override
					public void accept(int status) {
						if (result != null)
							result.accept(status == STATUS_SUCCESS ? -1 : status == STATUS_FAILURE_ABORTED ? 0 : 1);
					}
				});
			} else if ("android.settings.APPLICATION_DETAILS_SETTINGS".equals(action)) {
				List<String> command = launcherCommand("ATL_APP_DETAILS_COMMAND", packageName);
				try {
					if (command != null)
						new ProcessBuilder(command).inheritIO().start();
				} catch (IOException e) {
					Slog.w(TAG, "cannot show the details of " + packageName + ": " + e);
				}
			} else {
				Slog.w(TAG, "not handled: " + intent);
			}
			return true;
		}
		if ("market".equals(data.getScheme())) {
			String store = marketApp(intent);
			if (store == null)
				throw new android.content.ActivityNotFoundException("No Activity found to handle " + intent);
			android.atl.ATLLoadedAppManager.startInstalledApp(context.getPackageName(), store, data.toString());
			return true;
		}
		return false;
	}

	/* the installed app (not the caller) with an activity whose filter takes the market: link, e.g. Aurora Store;
	 * of several, the one whose filter has the highest priority, as the resolver orders them (microG Companion's
	 * MarketIntentRedirect has priority -100, so a store comes first) */
	private static String marketApp(Intent intent) {
		String[] files = android.atl.ATLPaths.installed_apks_dir.list();
		if (files == null)
			return null;
		Arrays.sort(files);
		String best = null;
		int bestPriority = Integer.MIN_VALUE;
		for (String file : files) {
			if (!file.endsWith(".apk"))
				continue;
			String name = file.substring(0, file.length() - 4);
			if (name.equals(ownPackage()))
				continue;
			PackageParser.Package pkg = android.atl.ATLLoadedAppManager.getPackageFromPackageName(name);
			if (pkg == null)
				continue;
			for (PackageParser.Activity activity : pkg.activities)
				for (PackageParser.IntentInfo filter : activity.intents)
					if (filter.hasCategory(Intent.CATEGORY_DEFAULT) && filter.priority > bestPriority &&
					    filter.match(intent.getAction(), null, "market", intent.getData(), intent.getCategories(), TAG) > 0) {
						best = name;
						bestPriority = filter.priority;
					}
		}
		return best;
	}

	/* AOSP requestUnarchive(): PackageInstallerService checks the package: unknown -> NameNotFoundException (as
	 * ParcelableException), installed but not archived -> IOException; ATL has no archived packages */
	public void requestUnarchive(String packageName, IntentSender statusReceiver)
			throws java.io.IOException, PackageManager.NameNotFoundException {
		java.util.Objects.requireNonNull(packageName);
		java.util.Objects.requireNonNull(statusReceiver);
		appContext().getPackageManager().getPackageInfo(packageName, 0);
		throw new java.io.IOException("Package " + packageName + " is not archived");
	}

	// All handles for the same session share the set of outstanding writes.
	private static final class SessionOutput extends ParcelFileDescriptor.AutoCloseOutputStream {
		private final SessionState state;

		SessionOutput(SessionState state, File file) throws ErrnoException {
			super(new ParcelFileDescriptor(Os.open(file.getPath(), OsConstants.O_CREAT
			    | OsConstants.O_WRONLY | OsConstants.O_NOFOLLOW | OsConstants.O_CLOEXEC, 0600)));
			this.state = state;
		}

		void reserve(long size) throws IOException {
			StorageManager storage = new StorageManager();
			if (!storage.isAllocationSupported(getFD()))
				return;
			try {
				storage.allocateBytes(getFD(), size);
			} catch (IOException e) {
				// Some FUSE mounts support ordinary writes but cannot reserve
				// blocks. Keep the requested length and propagate real I/O errors.
				if (!(e.getCause() instanceof ErrnoException))
					throw e;
				int errno = ((ErrnoException)e.getCause()).errno;
				if (errno != OsConstants.EOPNOTSUPP && errno != OsConstants.ENOSYS)
					throw e;
				try {
					Os.ftruncate(getFD(), size);
				} catch (ErrnoException failure) {
					throw failure.rethrowAsIOException();
				}
			}
		}

		@Override public void close() throws IOException {
			try {
				super.close();
			} finally {
				synchronized (sSessions) {
					state.writers.remove(this);
				}
			}
		}
	}

	public static class Session implements java.io.Closeable {
		private final SessionState mState;

		private Session(SessionState state) {
			mState = state;
		}

		private File file(String name) {
			/* AOSP PackageInstallerSession.doWriteInternal(): only a plain file name */
			if (name == null || name.isEmpty() || name.contains("/") || name.equals(".") || name.equals(".."))
				throw new IllegalArgumentException("Invalid name: " + name);
			return new File(mState.stageDir, name);
		}

		private void assertOpen() {
			if (mState.sealed)
				throw new SecurityException("Session " + mState.sessionId + " is sealed");
			if (session(mState.sessionId) != mState)
				throw new SecurityException("Session " + mState.sessionId + " was abandoned");
		}

		public void setStagingProgress(float progress) {
			mState.progress = progress;
			final int sessionId = mState.sessionId;
			final float p = progress;
			notifyCallbacks(new CallbackCall() {
				public void call(SessionCallback cb) { cb.onProgressChanged(sessionId, p); }
			});
		}

		public OutputStream openWrite(String name, long offsetBytes, long lengthBytes) throws IOException {
			if (offsetBytes < 0 || lengthBytes < -1)
				throw new IllegalArgumentException();
			SessionOutput out;
			synchronized (sSessions) {
				assertOpen();
				try {
					out = new SessionOutput(mState, file(name));
				} catch (ErrnoException e) {
					throw e.rethrowAsIOException();
				}
				mState.writers.add(out);
			}
			try {
				// lengthBytes is the complete APK size, even for a resumed write.
				// Never hold the session registry lock while reserving space.
				if (lengthBytes > 0)
					out.reserve(lengthBytes);
				out.getChannel().position(offsetBytes);
				return out;
			} catch (IOException | RuntimeException e) {
				libcore.io.IoUtils.closeQuietly(out);
				throw e;
			}
		}

		public void fsync(OutputStream out) throws IOException {
			if (out instanceof FileOutputStream)
				((FileOutputStream)out).getFD().sync();
			else
				throw new IllegalArgumentException("Unrecognized stream");
		}

		public InputStream openRead(String name) throws IOException {
			return new FileInputStream(file(name));
		}

		public String[] getNames() throws IOException {
			String[] names = mState.stageDir.list();
			if (names == null)
				return new String[0];
			Arrays.sort(names);
			return names;
		}

		/* AOSP: only for MODE_INHERIT_EXISTING; ATL installs whole packages */
		public void removeSplit(String splitName) throws IOException {
			assertOpen();
			throw new IOException("Removing splits is not supported");
		}

		public void commit(IntentSender statusReceiver) {
			java.util.Objects.requireNonNull(statusReceiver, "statusReceiver");
			if (statusReceiver.getPendingIntent() != null && statusReceiver.getPendingIntent().isImmutable()
			    && ATLLoadedApp.getPrimaryApplication().pkg.applicationInfo.targetSdkVersion >= android.os.Build.VERSION_CODES.VANILLA_ICE_CREAM)
				throw new IllegalArgumentException("PackageInstaller requires a mutable status receiver");
			final SessionState state = mState;
			synchronized (sSessions) {
				assertOpen();
				if (!state.writers.isEmpty())
					throw new SecurityException();
				state.statusReceiver = statusReceiver;
				state.sealed = true;
			}
			final Intent confirm = new Intent(ACTION_CONFIRM_INSTALL);
			confirm.putExtra(EXTRA_SESSION_ID, state.sessionId);
			/* as from the system server, the status arrives after commit() has returned */
			new Handler(Looper.getMainLooper()).post(new Runnable() {
				@Override
				public void run() {
					if (session(state.sessionId) != state)
						return;
					if (!sendStatus(state, STATUS_PENDING_USER_ACTION, null, confirm) && removeSession(state))
						destroy(state, false);
				}
			});
		}

		public void abandon() {
			PackageInstaller.abandon(mState);
		}

		@Override
		public void close() {
			if (mState.active) {
				mState.active = false;
				final int sessionId = mState.sessionId;
				notifyCallbacks(new CallbackCall() {
					public void call(SessionCallback cb) { cb.onActiveChanged(sessionId, false); }
				});
			}
		}
	}

	public static class SessionParams {
		public static final int MODE_INVALID = -1;
		public static final int MODE_FULL_INSTALL = 1;
		public static final int MODE_INHERIT_EXISTING = 2;
		public static final int UID_UNKNOWN = -1;
		public static final int USER_ACTION_UNSPECIFIED = 0;
		public static final int USER_ACTION_REQUIRED = 1;
		public static final int USER_ACTION_NOT_REQUIRED = 2;
		public static final int PERMISSION_STATE_DEFAULT = 0;
		public static final int PERMISSION_STATE_GRANTED = 1;
		public static final int PERMISSION_STATE_DENIED = 2;
		public static final Set<String> RESTRICTED_PERMISSIONS_ALL = new ArraySet<>();

		public int mode = MODE_INVALID;
		public int installLocation = PackageInfo.INSTALL_LOCATION_INTERNAL_ONLY;
		public int installReason = PackageManager.INSTALL_REASON_UNKNOWN;
		public int installScenario = PackageManager.INSTALL_SCENARIO_DEFAULT;
		public long sizeBytes = -1;
		public String appPackageName;
		public Bitmap appIcon;
		public String appLabel;
		public Uri originatingUri;
		public int originatingUid = UID_UNKNOWN;
		public Uri referrerUri;
		public String installerPackageName;
		public int packageSource = PACKAGE_SOURCE_UNSPECIFIED;
		public int requireUserAction = USER_ACTION_UNSPECIFIED;
		public boolean requestUpdateOwnership;
		public boolean applicationEnabledSettingPersistent;
		public int installFlags = PackageManager.INSTALL_ALL_WHITELIST_RESTRICTED_PERMISSIONS;
		public boolean isMultiPackage;
		// Store installer requests for SessionInfo. ATL's launcher always asks for
		// confirmation and does not grant permissions on behalf of an installer.
		private final ArrayMap<String, Integer> mPermissionStates = new ArrayMap<>();
		public List<String> whitelistedRestrictedPermissions;
		public int autoRevokePermissionsMode = AppOpsManager.MODE_DEFAULT;

		public SessionParams(int mode) {
			this.mode = mode;
		}

		public SessionParams copy() {
			SessionParams p = new SessionParams(mode);
			p.installLocation = installLocation;
			p.installReason = installReason;
			p.installScenario = installScenario;
			p.sizeBytes = sizeBytes;
			p.appPackageName = appPackageName;
			p.appIcon = appIcon;
			p.appLabel = appLabel;
			p.originatingUri = originatingUri;
			p.originatingUid = originatingUid;
			p.referrerUri = referrerUri;
			p.installerPackageName = installerPackageName;
			p.packageSource = packageSource;
			p.requireUserAction = requireUserAction;
			p.requestUpdateOwnership = requestUpdateOwnership;
			p.applicationEnabledSettingPersistent = applicationEnabledSettingPersistent;
			p.installFlags = installFlags;
			p.isMultiPackage = isMultiPackage;
			p.mPermissionStates.putAll(mPermissionStates);
			p.whitelistedRestrictedPermissions = whitelistedRestrictedPermissions == null
			    ? null : new ArrayList<>(whitelistedRestrictedPermissions);
			p.autoRevokePermissionsMode = autoRevokePermissionsMode;
			return p;
		}

		public void setInstallLocation(int installLocation) { this.installLocation = installLocation; }
		public void setSize(long sizeBytes) { this.sizeBytes = sizeBytes; }
		public void setAppPackageName(String appPackageName) { this.appPackageName = appPackageName; }
		public void setAppIcon(Bitmap appIcon) { this.appIcon = appIcon; }
		public void setAppLabel(CharSequence appLabel) { this.appLabel = appLabel != null ? appLabel.toString() : null; }
		public void setOriginatingUri(Uri originatingUri) { this.originatingUri = originatingUri; }
		public void setOriginatingUid(int originatingUid) { this.originatingUid = originatingUid; }
		public void setReferrerUri(Uri referrerUri) { this.referrerUri = referrerUri; }
		public void setInstallReason(int installReason) { this.installReason = installReason; }
		public void setInstallerPackageName(String installerPackageName) { this.installerPackageName = installerPackageName; }
		public void setPackageSource(int packageSource) { this.packageSource = packageSource; }
		public void setRequireUserAction(int requireUserAction) {
			if (requireUserAction != USER_ACTION_UNSPECIFIED && requireUserAction != USER_ACTION_REQUIRED
			    && requireUserAction != USER_ACTION_NOT_REQUIRED)
				throw new IllegalArgumentException("requireUserAction set as invalid value of " + requireUserAction);
			this.requireUserAction = requireUserAction;
		}
		public void setRequestUpdateOwnership(boolean enable) { this.requestUpdateOwnership = enable; }
		public void setApplicationEnabledSettingPersistent() { this.applicationEnabledSettingPersistent = true; }
		public void setInstallScenario(int installScenario) { this.installScenario = installScenario; }
		public void setDontKillApp(boolean dontKillApp) {
			if (dontKillApp) installFlags |= PackageManager.INSTALL_DONT_KILL_APP;
			else installFlags &= ~PackageManager.INSTALL_DONT_KILL_APP;
		}
		@Deprecated
		public void setGrantedRuntimePermissions(String[] permissions) {
			if (permissions == null) {
				installFlags |= PackageManager.INSTALL_GRANT_ALL_REQUESTED_PERMISSIONS;
				mPermissionStates.clear();
			} else {
				installFlags &= ~PackageManager.INSTALL_GRANT_ALL_REQUESTED_PERMISSIONS;
				for (String permission : permissions)
					setPermissionState(permission, PERMISSION_STATE_GRANTED);
			}
		}
		public SessionParams setPermissionState(String name, int state) {
			if (name == null || name.isEmpty()) throw new IllegalArgumentException();
			switch (state) {
				case PERMISSION_STATE_DEFAULT:
					mPermissionStates.remove(name);
					break;
				case PERMISSION_STATE_GRANTED:
				case PERMISSION_STATE_DENIED:
					mPermissionStates.put(name, state);
					break;
				default:
					throw new IllegalArgumentException();
			}
			return this;
		}
		/** @hide */
		public ArrayMap<String, Integer> getPermissionStates() { return mPermissionStates; }
		/** @hide */
		public String[] getLegacyGrantedRuntimePermissions() {
			if ((installFlags & PackageManager.INSTALL_GRANT_ALL_REQUESTED_PERMISSIONS) != 0) return null;
			List<String> granted = new ArrayList<>();
			for (int i = 0; i < mPermissionStates.size(); i++)
				if (mPermissionStates.valueAt(i) == PERMISSION_STATE_GRANTED)
					granted.add(mPermissionStates.keyAt(i));
			return granted.toArray(new String[0]);
		}
		public void setWhitelistedRestrictedPermissions(Set<String> permissions) {
			if (permissions == RESTRICTED_PERMISSIONS_ALL) {
				installFlags |= PackageManager.INSTALL_ALL_WHITELIST_RESTRICTED_PERMISSIONS;
				whitelistedRestrictedPermissions = null;
			} else {
				installFlags &= ~PackageManager.INSTALL_ALL_WHITELIST_RESTRICTED_PERMISSIONS;
				whitelistedRestrictedPermissions = permissions == null ? null : new ArrayList<>(permissions);
			}
		}
		public void setAutoRevokePermissionsMode(boolean shouldAutoRevoke) {
			autoRevokePermissionsMode = shouldAutoRevoke ? AppOpsManager.MODE_ALLOWED : AppOpsManager.MODE_IGNORED;
		}
		public void setMultiPackage() { isMultiPackage = true; }
	}

	public static class SessionInfo {
		public static final int INVALID_ID = -1;

		public int sessionId;
		public String installerPackageName;
		public float progress;
		public boolean sealed;
		public boolean active;
		public int mode;
		public long sizeBytes;
		public String appPackageName;
		public Bitmap appIcon;
		public CharSequence appLabel;
		public int installLocation;
		public Uri originatingUri;
		public int originatingUid;
		public Uri referrerUri;
		public int installReason;
		public int installScenario;
		public int installFlags;
		public String[] grantedRuntimePermissions;
		public List<String> whitelistedRestrictedPermissions;
		public int autoRevokePermissionsMode = AppOpsManager.MODE_DEFAULT;
		public boolean isMultiPackage;
		public int packageSource;
		public int requireUserAction;
		public boolean isStaged;
		public int parentSessionId = INVALID_ID;
		public int[] childSessionIds = new int[0];
		public boolean isSessionApplied;
		public boolean isSessionReady;
		public boolean isSessionFailed;
		private int mSessionErrorCode;
		private String mSessionErrorMessage = "";

		@Deprecated public static final int STAGED_SESSION_NO_ERROR = 0;
		@Deprecated public static final int STAGED_SESSION_VERIFICATION_FAILED = 1;
		@Deprecated public static final int STAGED_SESSION_ACTIVATION_FAILED = 2;
		@Deprecated public static final int STAGED_SESSION_UNKNOWN = 3;
		@Deprecated public static final int STAGED_SESSION_CONFLICT = 4;

		public int getSessionId() { return sessionId; }
		public String getInstallerPackageName() { return installerPackageName; }
		public float getProgress() { return progress; }
		public boolean isActive() { return active; }
		public boolean isSealed() { return sealed; }
		public int getMode() { return mode; }
		public long getSize() { return sizeBytes; }
		public String getAppPackageName() { return appPackageName; }
		public Bitmap getAppIcon() { return appIcon; }
		public CharSequence getAppLabel() { return appLabel; }
		public int getInstallLocation() { return installLocation; }
		public Uri getOriginatingUri() { return originatingUri; }
		public int getOriginatingUid() { return originatingUid; }
		public Uri getReferrerUri() { return referrerUri; }
		public int getInstallReason() { return installReason; }
		public int getPackageSource() { return packageSource; }
		public boolean getDontKillApp() { return (installFlags & PackageManager.INSTALL_DONT_KILL_APP) != 0; }
		public String[] getGrantedRuntimePermissions() { return grantedRuntimePermissions; }
		public Set<String> getWhitelistedRestrictedPermissions() {
			if ((installFlags & PackageManager.INSTALL_ALL_WHITELIST_RESTRICTED_PERMISSIONS) != 0)
				return SessionParams.RESTRICTED_PERMISSIONS_ALL;
			return whitelistedRestrictedPermissions == null ? Collections.emptySet()
			    : new ArraySet<>(whitelistedRestrictedPermissions);
		}
		public int getAutoRevokePermissionsMode() { return autoRevokePermissionsMode; }
		public boolean isMultiPackage() { return isMultiPackage; }
		public boolean isStaged() { return isStaged; }
		public boolean isCommitted() { return sealed; }
		public boolean hasParentSessionId() { return parentSessionId != INVALID_ID; }
		public int getParentSessionId() { return parentSessionId; }
		public int[] getChildSessionIds() { return childSessionIds; }

		public boolean isStagedSessionActive() {
			return isStaged && isCommitted() && !isSessionApplied && !isSessionFailed && !hasParentSessionId();
		}
		private void checkSessionIsStaged() {
			if (!isStaged) {
				throw new IllegalStateException("Session is not marked as staged.");
			}
		}
		public boolean isStagedSessionApplied() { checkSessionIsStaged(); return isSessionApplied; }
		public boolean isStagedSessionReady() { checkSessionIsStaged(); return isSessionReady; }
		public boolean isStagedSessionFailed() { checkSessionIsStaged(); return isSessionFailed; }
		public int getStagedSessionErrorCode() { checkSessionIsStaged(); return mSessionErrorCode; }
		public String getStagedSessionErrorMessage() { checkSessionIsStaged(); return mSessionErrorMessage; }
		public void setSessionErrorCode(int errorCode, String errorMessage) {
			mSessionErrorCode = errorCode;
			mSessionErrorMessage = errorMessage;
		}
		public int getRequireUserAction() { return requireUserAction; }
		public int getUserActionRequired() { return requireUserAction; }
		public android.os.UserHandle getUser() { return Process.myUserHandle(); }
		public Intent createDetailsIntent() {
			return new Intent(ACTION_SESSION_DETAILS).putExtra(EXTRA_SESSION_ID, sessionId);
		}
	}

	public abstract static class SessionCallback {
		public abstract void onCreated(int sessionId);

		public abstract void onBadgingChanged(int sessionId);

		public abstract void onActiveChanged(int sessionId, boolean active);

		public abstract void onProgressChanged(int sessionId, float progress);

		public abstract void onFinished(int sessionId, boolean success);
	}
}
