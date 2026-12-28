package android.os;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.provider.Settings;

import java.util.ArrayList;
import java.util.List;

/*
 * A desktop session is one user: the owner of the device, no managed profile, no guest, not a demo
 * device, nothing restricted (AOSP UserManager's answers for a single-user device).
 */
public class UserManager {
	public static final String DISALLOW_MODIFY_ACCOUNTS = "no_modify_accounts";
	public static final String DISALLOW_INSTALL_APPS = "no_install_apps";
	public static final String DISALLOW_INSTALL_UNKNOWN_SOURCES = "no_install_unknown_sources";
	public static final String DISALLOW_CONFIG_WIFI = "no_config_wifi";
	public static final String DISALLOW_SHARE_LOCATION = "no_share_location";
	public static final String DISALLOW_OUTGOING_CALLS = "no_outgoing_calls";
	public static final String DISALLOW_SMS = "no_sms";

	/* AOSP UserManager.get(Context) */
	public static UserManager get(android.content.Context context) {
		return (UserManager) context.getSystemService(android.content.Context.USER_SERVICE);
	}

	public static final int QUIET_MODE_DISABLE_ONLY_IF_CREDENTIAL_NOT_REQUIRED = 0x1;

	/* AOSP UserManager: extras of the ACTION_CREATE_USER intent */
	private static final String ACTION_CREATE_USER = "android.os.action.CREATE_USER";
	public static final String EXTRA_USER_NAME = "android.os.extra.USER_NAME";
	public static final String EXTRA_USER_ACCOUNT_NAME = "android.os.extra.USER_ACCOUNT_NAME";
	public static final String EXTRA_USER_ACCOUNT_TYPE = "android.os.extra.USER_ACCOUNT_TYPE";
	public static final String EXTRA_USER_ACCOUNT_OPTIONS = "android.os.extra.USER_ACCOUNT_OPTIONS";

	/* AOSP UserManager.UserOperationException: the failure of a user operation (the system's add/remove user calls) */
	public static class UserOperationException extends RuntimeException {
		private final int mUserOperationResult;

		public UserOperationException(String message, int userOperationResult) {
			super(message);
			mUserOperationResult = userOperationResult;
		}

		public int getUserOperationResult() {
			return mUserOperationResult;
		}
	}

	private final Context context;
	private final UserHandle owner;

	public UserManager() {
		this(null);
	}

	/** @hide */
	public UserManager(Context context) {
		this.context = context;
		owner = Process.myUserHandle();
	}

	// The profile is mounted before ART starts. Screen locking does not unmount its data.
	public boolean isUserUnlocked() {
		return isUserUnlocked(owner);
	}
	public boolean isUserUnlocked(UserHandle user) {
		return isUserRunning(user);
	}
	public boolean isUserRunning(UserHandle user) {
		return owner.equals(java.util.Objects.requireNonNull(user));
	}
	public boolean isUserRunningOrStopping(UserHandle user) {
		return isUserRunning(user);
	}
	public static boolean supportsMultipleUsers() {
		android.content.res.Resources resources = android.content.res.Resources.getSystem();
		return !Build.ID.startsWith("JVP")
		    && SystemProperties.getInt("fw.max_users", resources.getInteger(
		            com.android.internal.R.integer.config_multiuserMaximumUsers)) > 1
		    && SystemProperties.getBoolean("fw.show_multiuserui", resources.getBoolean(
		            com.android.internal.R.bool.config_enableMultiUserUI));
	}

	public long getSerialNumberForUser(UserHandle user) {
		return isUserRunning(user) ? 0L : -1L;
	}

	public UserHandle getUserForSerialNumber(long serialNumber) {
		return serialNumber == 0 ? owner : null;
	}

	public boolean isDemoUser() { return false; }
	public static boolean isDeviceInDemoMode(Context context) {
		return Settings.Global.getInt(context.getContentResolver(), Settings.Global.DEVICE_DEMO_MODE, 0) > 0;
	}
	public boolean isGuestUser() { return false; }
	public boolean isSystemUser() { return owner.equals(UserHandle.OWNER); }
	public boolean isAdminUser() { return isSystemUser() && !isRestrictedProfile(); }
	public boolean isUserAGoat() {
		if (context == null || context.getApplicationInfo().targetSdkVersion >= Build.VERSION_CODES.R)
			return false;
		try {
			return context.getPackageManager().getApplicationInfo("com.coffeestainstudios.goatsimulator", 0).enabled;
		} catch (PackageManager.NameNotFoundException absent) {
			return false;
		}
	}
	public boolean isManagedProfile() { return isManagedProfile(owner.getIdentifier()); }
	public boolean isManagedProfile(int userId) {
		// Every different user is outside the caller's profile group in ATL.
		if (userId != owner.getIdentifier() && !canQueryUsers())
			throw new SecurityException(android.Manifest.permission.INTERACT_ACROSS_USERS);
		return false;
	}

	private boolean canQueryUsers() {
		Context caller = context != null ? context : android.app.ActivityThread.currentApplication();
		return caller.checkSelfPermission(android.Manifest.permission.MANAGE_USERS) == PackageManager.PERMISSION_GRANTED
		    || caller.checkSelfPermission("android.permission.QUERY_USERS") == PackageManager.PERMISSION_GRANTED
		    || caller.checkSelfPermission(android.Manifest.permission.INTERACT_ACROSS_USERS) == PackageManager.PERMISSION_GRANTED
		    || caller.checkSelfPermission(android.Manifest.permission.INTERACT_ACROSS_USERS_FULL) == PackageManager.PERMISSION_GRANTED;
	}
	public boolean isProfile() { return isManagedProfile() || isCommunalProfile(); }
	public boolean isRestrictedProfile() { return false; }
	public boolean isLinkedUser() { return isRestrictedProfile(); }
	public boolean isQuietModeEnabled(UserHandle userHandle) {
		// A null handle is rejected before the service looks for a profile.
		java.util.Objects.requireNonNull(userHandle);
		return false;
	}
	public boolean isUserForeground() { return isUserRunning(owner) && !isHeadlessSystemUserMode(); }
	public boolean hasUserRestriction(String restrictionKey) { return getUserRestrictions().getBoolean(restrictionKey); }
	public Bundle getUserRestrictions() { return new Bundle(); }
	public Bundle getUserRestrictions(UserHandle userHandle) { return getUserRestrictions(); }
	public String getUserName() {
		android.content.res.Resources res = context != null ? context.getResources() : android.content.res.Resources.getSystem();
		return res.getString(com.android.internal.R.string.owner_name);
	}
	public int getUserCount() { return getUserProfiles().size(); }
	public List<UserHandle> getUserProfiles() {
		List<UserHandle> profiles = new ArrayList<>(1);
		profiles.add(owner);
		return profiles;
	}

	/* AOSP UserManager.createUserCreationIntent() */
	public static Intent createUserCreationIntent(String userName, String accountName, String accountType,
			PersistableBundle accountOptions) {
		Intent intent = new Intent(ACTION_CREATE_USER);
		if (userName != null) {
			intent.putExtra(EXTRA_USER_NAME, userName);
		}
		if (accountName != null && accountType == null) {
			throw new IllegalArgumentException("accountType must be specified if accountName is specified");
		}
		if (accountName != null) {
			intent.putExtra(EXTRA_USER_ACCOUNT_NAME, accountName);
		}
		if (accountType != null) {
			intent.putExtra(EXTRA_USER_ACCOUNT_TYPE, accountType);
		}
		if (accountOptions != null) {
			intent.putExtra(EXTRA_USER_ACCOUNT_OPTIONS, accountOptions);
		}
		return intent;
	}

	/* AOSP getApplicationRestrictions(): "an empty Bundle if there are no saved restrictions"; nobody saves any here */
	public Bundle getApplicationRestrictions(String packageName) {
		return new Bundle();
	}

	/* ATL does not record when the user was created; 0 as UserInfo.creationTime of a user without a time */
	public long getUserCreationTime(UserHandle userHandle) {
		if (!isUserRunning(userHandle)) throw new SecurityException();
		return 0;
	}

	public static boolean isHeadlessSystemUserMode() {
		return false;
	}

	public boolean isCommunalProfile() {
		return false;
	}

	/* the one user is in the foreground and an admin (isUserForeground(), isAdminUser()) */
	public boolean isForegroundUserAdmin() {
		return isUserForeground() && isAdminUser();
	}

	/* AOSP: an app without MANAGE_USERS/MODIFY_QUIET_MODE that is not the default launcher gets a SecurityException;
	 * ATL has no managed profile to switch either */
	public boolean requestQuietModeEnabled(boolean enableQuietMode, UserHandle userHandle) {
		throw new SecurityException("Can't modify quiet mode, caller is neither foreground default launcher nor has"
				+ " MANAGE_USERS/MODIFY_QUIET_MODE permission");
	}

	public boolean requestQuietModeEnabled(boolean enableQuietMode, UserHandle userHandle, int flags) {
		return requestQuietModeEnabled(enableQuietMode, userHandle);
	}

	/* AOSP: "The restrictions PIN functionality is no longer provided by the system ... always returns false" */
	@Deprecated
	public boolean setRestrictionsChallenge(String newPin) {
		return false;
	}

	/* AOSP: the system sets restrictions only for apps with MANAGE_USERS */
	@Deprecated
	public void setUserRestriction(String key, boolean value) {
		throw new SecurityException("You need MANAGE_USERS permission to: change user restriction");
	}

	/* AOSP: "This method is no longer supported" */
	@Deprecated
	public void setUserRestrictions(Bundle restrictions) {
		throw new UnsupportedOperationException("This method is no longer supported");
	}

	@Deprecated
	public void setUserRestrictions(Bundle restrictions, UserHandle userHandle) {
		throw new UnsupportedOperationException("This method is no longer supported");
	}
}
