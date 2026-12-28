// SPDX-License-Identifier: GPL-3.0-only
package android.app.admin;

import android.app.ActivityThread;
import android.app.AppOpsManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.pm.PackageManager;
import android.content.res.Resources;
import android.os.Bundle;
import android.os.UserHandle;
import android.provider.Telephony;
import android.telephony.SmsManager;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import junit.framework.TestCase;

import static android.app.admin.DevicePolicyManager.*;

public class DevicePolicyManagerTest extends TestCase {
    private static final String PACKAGE = "org.example.policy";
    private static final ComponentName RECEIVER = new ComponentName(PACKAGE, PACKAGE + ".Receiver");
    private static final ComponentName OTHER = new ComponentName("org.example.other", "Receiver");

    private final Set<String> features = new HashSet<>();
    private final Set<String> permissions = new HashSet<>();
    private static final String ADMIN = PackageManager.FEATURE_DEVICE_ADMIN;
    private static final String LOCK_SCREEN = "android.software.secure_lock_screen";
    private static final String QUERY = "android.permission.QUERY_ADMIN_POLICY";
    private DevicePolicyManager manager;

    @Override protected void setUp() {
        String library = System.getProperty("atl.activity.native");
        if (library != null)
            System.load(library);
        PackageManager packages = new PackageManager() {
            @Override public boolean hasSystemFeature(String name) {
                return features.contains(name);
            }
        };
        manager = new DevicePolicyManager(new ContextWrapper(null) {
            @Override public String getPackageName() { return PACKAGE; }
            @Override public PackageManager getPackageManager() { return packages; }
            @Override public Resources getResources() { return ActivityThread.currentApplication().getResources(); }
            @Override public int checkSelfPermission(String permission) {
                return permissions.contains(permission) ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
            }
        });
    }

    private interface Invocation { void call() throws Exception; }

    private static void expect(Class<? extends Exception> type, Invocation invocation) {
        try {
            invocation.call();
            fail("Expected " + type.getSimpleName());
        } catch (Exception actual) {
            if (!type.isInstance(actual))
                throw new AssertionError(actual);
        }
    }

    public void testRegistryUsesAppIdentity() {
        Context context = ActivityThread.currentApplication();
        DevicePolicyManager policy = context.getSystemService(DevicePolicyManager.class);
        assertNotNull(policy);
        assertSame(policy, context.getSystemService(Context.DEVICE_POLICY_SERVICE));
        assertTrue(policy.getDelegatedScopes(null, context.getPackageName()).isEmpty());
        assertFalse(policy.isCallerApplicationRestrictionsManagingPackage());
        String holder = policy.getDevicePolicyManagementRoleHolderPackage();
        assertTrue(holder == null || !holder.contains(":"));
    }

    public void testUnmanagedCallerCannotBecomeOwner() {
        int user = UserHandle.myUserId();
        assertTrue(manager.getActiveAdmins().isEmpty());
        assertFalse(manager.isAdminActive(RECEIVER));
        assertFalse(manager.isRemovingAdmin(RECEIVER, user));
        assertFalse(manager.isDeviceOwnerApp(PACKAGE));
        assertFalse(manager.isProfileOwnerApp(PACKAGE));
        manager.removeActiveAdmin(RECEIVER);
        expect(SecurityException.class, () -> manager.removeActiveAdmin(OTHER));
        expect(SecurityException.class, () -> manager.getActiveAdminsAsUser(user + 1));
        expect(IllegalArgumentException.class, () -> manager.isAdminActiveAsUser(RECEIVER, -1));
        expect(SecurityException.class, () -> manager.getParentProfileInstance(RECEIVER));
        expect(SecurityException.class, () -> manager.isActivePasswordSufficientForDeviceRequirement());
        assertFalse(manager.isProvisioningAllowed(ACTION_PROVISION_MANAGED_PROFILE));
        assertFalse(manager.isProvisioningAllowed(ACTION_PROVISION_MANAGED_DEVICE));
        expect(IllegalArgumentException.class, () -> manager.isProvisioningAllowed("invalid"));
    }

    public void testCallerPermissionsAndFeaturesAreCheckedPerCall() {
        expect(SecurityException.class, () -> manager.getPasswordComplexity());
        permissions.add("android.permission.REQUEST_PASSWORD_COMPLEXITY");
        assertEquals(PASSWORD_COMPLEXITY_NONE, manager.getPasswordComplexity());
        assertEquals(0, manager.getPasswordMaximumLength(PASSWORD_QUALITY_NUMERIC));
        assertFalse(manager.isDeviceIdAttestationSupported());
        assertFalse(manager.isUniqueDeviceAttestationSupported());
        features.add(LOCK_SCREEN);
        features.add("android.software.device_id_attestation");
        assertEquals(MAX_PASSWORD_LENGTH, manager.getPasswordMaximumLength(PASSWORD_QUALITY_NUMERIC));
        assertTrue(manager.isDeviceIdAttestationSupported());
        assertFalse(manager.isUniqueDeviceAttestationSupported());
        assertEquals(ENCRYPTION_STATUS_UNSUPPORTED, manager.getStorageEncryptionStatus());
        expect(SecurityException.class, () -> manager.getStorageEncryptionStatus(UserHandle.myUserId() + 1));
    }

    public void testOnlyOwnDelegationIsReadable() {
        assertTrue(manager.getDelegatedScopes(null, PACKAGE).isEmpty());
        assertFalse(manager.isCallerApplicationRestrictionsManagingPackage());
        expect(SecurityException.class, () -> manager.getDelegatedScopes(null, OTHER.getPackageName()));
        expect(SecurityException.class, () -> manager.getDelegatedScopes(RECEIVER, PACKAGE));
        expect(IllegalArgumentException.class, () -> manager.getDelegatePackages(RECEIVER, "invalid"));
        expect(SecurityException.class, () -> manager.getDelegatePackages(RECEIVER, DELEGATION_NETWORK_LOGGING));
        expect(SecurityException.class, () -> manager.setDelegatedScopes(RECEIVER, PACKAGE,
                Collections.singletonList(DELEGATION_PERMISSION_GRANT)));
        expect(NullPointerException.class, () -> manager.setDelegatedScopes(RECEIVER, PACKAGE,
                Collections.singletonList(null)));
        assertTrue(manager.getDelegatedScopes(null, PACKAGE).isEmpty());
    }

    public void testMutableRestrictionsAreIndependent() {
        Bundle first = manager.getUserRestrictions(RECEIVER);
        first.putBoolean("no_config_wifi", true);
        assertTrue(manager.getUserRestrictions(RECEIVER).isEmpty());
        assertTrue(manager.getUserRestrictionsGlobally().isEmpty());
        assertNull(manager.createAdminSupportIntent("no_config_wifi"));
        expect(NullPointerException.class, () -> manager.createAdminSupportIntent(null));
        expect(SecurityException.class, () -> manager.addUserRestriction(RECEIVER, "no_config_wifi"));
        expect(SecurityException.class, () -> manager.addUserRestrictionGlobally("no_config_wifi"));
        expect(SecurityException.class, () -> manager.setApplicationRestrictions(null, PACKAGE, first));
        expect(SecurityException.class, () -> manager.getApplicationRestrictions(RECEIVER, PACKAGE));
    }

    public void testFeatureAbsentDefaultsAndIndependentSets() {
        manager.getAffiliationIds(RECEIVER).add("id");
        manager.getCrossProfilePackages(RECEIVER).add(PACKAGE);
        manager.getCrossProfileCalendarPackages(RECEIVER).add(PACKAGE);
        assertTrue(manager.getAffiliationIds(RECEIVER).isEmpty());
        assertTrue(manager.getCrossProfilePackages(RECEIVER).isEmpty());
        assertTrue(manager.getCrossProfileCalendarPackages(RECEIVER).isEmpty());
        assertEquals("", manager.getEnrollmentSpecificId());
        assertNull(manager.getTrustAgentConfiguration(RECEIVER, OTHER));
        assertFalse(manager.getBluetoothContactSharingDisabled(RECEIVER));
        assertTrue(manager.isBackupServiceEnabled(RECEIVER));
        assertTrue(manager.isSafeOperation(OPERATION_SAFETY_REASON_DRIVING_DISTRACTION));
        assertEquals(DEFAULT_STRONG_AUTH_TIMEOUT_MS, manager.getRequiredStrongAuthTimeout(null));
    }

    public void testLockAndWipeArgumentsBeforePermissionChecks() {
        expect(NullPointerException.class, () -> manager.wipeData(0, null));
        expect(IllegalArgumentException.class, () -> manager.wipeData(WIPE_SILENTLY, "reason"));
        expect(IllegalArgumentException.class, () -> manager.wipeData(0, ""));
        expect(SecurityException.class, () -> manager.wipeData(0, "reason"));
        expect(SecurityException.class, () -> manager.wipeDevice(0));
        expect(SecurityException.class, () -> manager.lockNow());
        expect(SecurityException.class, () -> manager.reboot(RECEIVER));
        expect(IllegalArgumentException.class, () -> manager.setLockTaskFeatures(RECEIVER, LOCK_TASK_FEATURE_OVERVIEW));
        expect(IllegalArgumentException.class, () -> manager.setLockTaskFeatures(RECEIVER, LOCK_TASK_FEATURE_NOTIFICATIONS));
        expect(SecurityException.class, () -> manager.setLockTaskFeatures(RECEIVER,
                LOCK_TASK_FEATURE_HOME | LOCK_TASK_FEATURE_OVERVIEW));
        assertFalse(manager.isLockTaskPermitted(PACKAGE));
    }

    public void testUsersAndProfilesNeverReportSuccess() {
        UserHandle user = android.os.Process.myUserHandle();
        expect(IllegalArgumentException.class, () -> manager.createAndManageUser(RECEIVER, "name", OTHER, null, 0));
        expect(SecurityException.class, () -> manager.createAndManageUser(RECEIVER, "name", RECEIVER, null, 0));
        expect(NullPointerException.class, () -> manager.stopUser(RECEIVER, null));
        expect(SecurityException.class, () -> manager.stopUser(RECEIVER, user));
        expect(SecurityException.class, () -> manager.startUserInBackground(RECEIVER, user));
        expect(SecurityException.class, () -> manager.logoutUser(RECEIVER));
        expect(SecurityException.class, () -> manager.switchUser(RECEIVER, null));
        expect(IllegalArgumentException.class, () -> manager.setManagedProfileMaximumTimeOff(RECEIVER, -1));
        expect(SecurityException.class, () -> manager.setManagedProfileMaximumTimeOff(RECEIVER, 0));
        expect(SecurityException.class, () -> manager.setPersonalAppsSuspended(RECEIVER, true));
        expect(SecurityException.class, () -> manager.getCrossProfileWidgetProviders(RECEIVER));
    }

    public void testPackageAndPermissionChangesNeedAuthority() {
        expect(SecurityException.class, () -> manager.installExistingPackage(null, PACKAGE));
        expect(SecurityException.class, () -> manager.setApplicationHidden(RECEIVER, PACKAGE, true));
        expect(SecurityException.class, () -> manager.setPackagesSuspended(null, new String[]{PACKAGE}, true));
        expect(SecurityException.class, () -> manager.setUninstallBlocked(null, PACKAGE, true));
        expect(SecurityException.class, () -> manager.setPermissionPolicy(RECEIVER, PERMISSION_POLICY_AUTO_GRANT));
        expect(SecurityException.class, () -> manager.setPermissionGrantState(null, PACKAGE,
                "android.permission.CAMERA", PERMISSION_GRANT_STATE_GRANTED));
        assertEquals(PERMISSION_POLICY_PROMPT, manager.getPermissionPolicy(null));
        assertFalse(manager.isUninstallBlocked(null, PACKAGE));
    }

    public void testNetworkAndHardwarePolicies() {
        assertEquals(PRIVATE_DNS_SET_ERROR_FAILURE_SETTING, manager.setGlobalPrivateDnsModeOpportunistic(RECEIVER));
        assertEquals(PRIVATE_DNS_SET_ERROR_FAILURE_SETTING,
                manager.setGlobalPrivateDnsModeSpecifiedHost(RECEIVER, "dns.example"));
        expect(NullPointerException.class, () -> manager.setGlobalPrivateDnsModeSpecifiedHost(RECEIVER, null));
        expect(SecurityException.class, () -> manager.setAlwaysOnVpnPackage(RECEIVER, PACKAGE, true));
        expect(SecurityException.class, () -> manager.getWifiMacAddress(RECEIVER));
        expect(SecurityException.class, () -> manager.setUsbDataSignalingEnabled(false));
        assertTrue(manager.isUsbDataSignalingEnabled());
        assertFalse(manager.isCommonCriteriaModeEnabled(null));
        expect(SecurityException.class, () -> manager.isCommonCriteriaModeEnabled(RECEIVER));
        expect(IllegalArgumentException.class, () -> manager.setMtePolicy(-1));
        expect(UnsupportedOperationException.class, () -> manager.setMtePolicy(MTE_ENABLED));
    }

    public void testCredentialsNeverExposeDelegatedAccess() {
        expect(IllegalArgumentException.class, () -> manager.grantKeyPairToApp(RECEIVER, "", PACKAGE));
        expect(IllegalArgumentException.class, () -> manager.grantKeyPairToWifiAuth(""));
        expect(SecurityException.class, () -> manager.grantKeyPairToApp(null, "alias", PACKAGE));
        expect(SecurityException.class, () -> manager.getInstalledCaCerts(null));
        expect(SecurityException.class, () -> manager.getKeyPairGrants("alias"));
        expect(SecurityException.class, () -> manager.hasKeyPair("alias"));
        expect(SecurityException.class, () -> manager.removeKeyPair(RECEIVER, "alias"));
    }

    public void testManagementPermissionAndOtpRedaction() {
        expect(SecurityException.class, () -> manager.isDeviceManaged());
        permissions.add("android.permission.MANAGE_USERS");
        assertFalse(manager.isDeviceManaged());
        permissions.clear();
        permissions.add("android.permission.MANAGE_PROFILE_AND_DEVICE_OWNERS");
        assertFalse(manager.isDeviceManaged());
        permissions.clear();

        PackageManager packages = new PackageManager() {
            @Override public int checkPermission(String permission, String packageName) {
                return PERMISSION_DENIED;
            }

            @Override public int getPackageUid(String name, int flags) throws NameNotFoundException {
                throw new NameNotFoundException(name);
            }
        };
        AppOpsManager ops = new AppOpsManager() {
            @Override public int checkOpNoThrow(String op, int uid, String packageName) {
                return MODE_IGNORED;
            }
        };
        Context context = new ContextWrapper(null) {
            @Override public PackageManager getPackageManager() { return packages; }
            @Override public String getSystemServiceName(Class<?> type) { return type.getName(); }
            @Override public Object getSystemService(String name) {
                if (DevicePolicyManager.class.getName().equals(name))
                    return manager;
                if (AppOpsManager.class.getName().equals(name))
                    return ops;
                return null;
            }
        };
        assertTrue(Telephony.Sms.isOtpRedactionEnabled(context));
        assertFalse(SmsManager.isAppTrustedForSmsOtp(context, OTHER.getPackageName(), 10001));
    }

    public void testNoOwnerNoHardwarePolicies() {
        assertFalse(manager.isDeviceOwnerApp(null));
        assertFalse(manager.isProfileOwnerApp(null));
        assertFalse(manager.isAffiliatedUser());
        assertFalse(manager.isOrganizationOwnedDeviceWithManagedProfile());
        assertFalse(manager.isLogoutEnabled());
        assertFalse(manager.canAdminGrantSensorsPermissions());
        assertFalse(manager.canUsbDataSignalingBeDisabled());
        assertTrue(manager.isUsbDataSignalingEnabled());
        assertFalse(isMtePolicyEnforced());
        assertFalse(manager.getAutoTimeRequired());
        assertEquals(WIFI_SECURITY_OPEN, manager.getMinimumRequiredWifiSecurityLevel());
        assertEquals(PERMISSION_POLICY_PROMPT, manager.getPermissionPolicy(RECEIVER));
        assertFalse(manager.isUninstallBlocked(RECEIVER, PACKAGE));
        assertTrue(manager.isSafeOperation(OPERATION_SAFETY_REASON_DRIVING_DISTRACTION));
    }

    public void testLockTaskFrameworkAndVendorExemptions() {
        Resources base = ActivityThread.currentApplication().getResources();
        Resources resources = new Resources(base.getAssets(), base.getDisplayMetrics(), base.getConfiguration()) {
            @Override public String[] getStringArray(int id) {
                if (id == com.android.internal.R.array.policy_exempt_apps)
                    return new String[] {PACKAGE};
                if (id == com.android.internal.R.array.vendor_policy_exempt_apps)
                    return new String[] {OTHER.getPackageName()};
                throw new AssertionError(id);
            }
        };
        DevicePolicyManager policy = new DevicePolicyManager(new ContextWrapper(null) {
            @Override public Resources getResources() { return resources; }
        });
        assertTrue(policy.isLockTaskPermitted(PACKAGE));
        assertTrue(policy.isLockTaskPermitted(OTHER.getPackageName()));
        assertFalse(policy.isLockTaskPermitted(PACKAGE + ".suffix"));
        assertFalse(policy.isLockTaskPermitted(null));
    }

    public void testModernPoliciesRequireTheirOwnGrantEvenWithoutAdminFeature() {
        String functions = "android.permission.MANAGE_DEVICE_POLICY_APP_FUNCTIONS";
        String protection = "android.permission.MANAGE_DEVICE_POLICY_CONTENT_PROTECTION";
        expect(SecurityException.class, () -> manager.getAppFunctionsPolicy());
        expect(SecurityException.class, () -> manager.getContentProtectionPolicy(null));
        permissions.add(QUERY);
        assertEquals(APP_FUNCTIONS_NOT_CONTROLLED_BY_POLICY, manager.getAppFunctionsPolicy());
        assertEquals(CONTENT_PROTECTION_DISABLED, manager.getContentProtectionPolicy(null));
        expect(SecurityException.class, () -> manager.setAppFunctionsPolicy(APP_FUNCTIONS_DISABLED));
        expect(SecurityException.class, () -> manager.setContentProtectionPolicy(null, CONTENT_PROTECTION_ENABLED));
        permissions.clear();
        permissions.add(functions);
        manager.setAppFunctionsPolicy(APP_FUNCTIONS_DISABLED_CROSS_PROFILE);
        assertEquals(APP_FUNCTIONS_DISABLED_CROSS_PROFILE, manager.getAppFunctionsPolicy());
        expect(SecurityException.class, () -> manager.getContentProtectionPolicy(null));
        permissions.add(protection);
        expect(SecurityException.class, () -> manager.setContentProtectionPolicy(RECEIVER, CONTENT_PROTECTION_ENABLED));
        expect(SecurityException.class, () -> manager.getContentProtectionPolicy(RECEIVER));
        manager.setContentProtectionPolicy(null, CONTENT_PROTECTION_ENABLED);
        permissions.clear();
        expect(SecurityException.class, () -> manager.getContentProtectionPolicy(null));
        expect(SecurityException.class, () -> manager.setAppFunctionsPolicy(APP_FUNCTIONS_DISABLED));
        permissions.add(QUERY);
        assertEquals(CONTENT_PROTECTION_ENABLED, manager.getContentProtectionPolicy(null));
        assertEquals(APP_FUNCTIONS_DISABLED_CROSS_PROFILE, manager.getAppFunctionsPolicy());
        permissions.add(functions);
        permissions.add(protection);
        manager.setAppFunctionsPolicy(APP_FUNCTIONS_NOT_CONTROLLED_BY_POLICY);
        manager.setContentProtectionPolicy(null, CONTENT_PROTECTION_DISABLED);
        assertEquals(APP_FUNCTIONS_NOT_CONTROLLED_BY_POLICY, manager.getAppFunctionsPolicy());
        assertEquals(CONTENT_PROTECTION_DISABLED, manager.getContentProtectionPolicy(null));
    }

    public void testInactiveReceiversAndAggregatePasswordQueries() {
        assertEquals(0, manager.getPasswordMinimumLength(OTHER));
        assertEquals(0, manager.getPasswordHistoryLength(OTHER));
        assertEquals(PASSWORD_QUALITY_UNSPECIFIED, manager.getPasswordQuality(OTHER));
        assertTrue(manager.isActivePasswordSufficient());
        assertEquals(0L, manager.getMaximumTimeToLock(OTHER));
        assertEquals(0, manager.getKeyguardDisabledFeatures(OTHER));
        assertFalse(manager.getCameraDisabled(OTHER));
        assertFalse(manager.getStorageEncryption(OTHER));
        features.add(ADMIN);
        assertEquals(0, manager.getPasswordMinimumLength(null));
        assertEquals(PASSWORD_QUALITY_UNSPECIFIED, manager.getPasswordQuality(RECEIVER));
        assertEquals(0L, manager.getMaximumTimeToLock(RECEIVER));
        assertEquals(0, manager.getKeyguardDisabledFeatures(RECEIVER));
        assertFalse(manager.getCameraDisabled(null));
        assertFalse(manager.getStorageEncryption(null));
        expect(SecurityException.class, () -> manager.getCameraDisabled(RECEIVER));
        expect(SecurityException.class, () -> manager.getStorageEncryption(RECEIVER));
        expect(SecurityException.class, () -> manager.isActivePasswordSufficient());
        expect(SecurityException.class, () -> manager.getPasswordMinimumLength(RECEIVER));
        expect(SecurityException.class, () -> manager.getPasswordMinimumLetters(RECEIVER));
        expect(SecurityException.class, () -> manager.getPasswordMinimumUpperCase(RECEIVER));
        expect(SecurityException.class, () -> manager.getPasswordMinimumLowerCase(RECEIVER));
        expect(SecurityException.class, () -> manager.getPasswordMinimumSymbols(RECEIVER));
        expect(SecurityException.class, () -> manager.getPasswordMinimumNumeric(RECEIVER));
        expect(SecurityException.class, () -> manager.getPasswordMinimumNonLetter(RECEIVER));
        expect(SecurityException.class, () -> manager.getPasswordQuality(OTHER));
        expect(SecurityException.class, () -> manager.getMaximumTimeToLock(OTHER));
        assertEquals(0, manager.getMaximumFailedPasswordsForWipe(OTHER));
        assertEquals(0, manager.getPasswordHistoryLength(RECEIVER));
        features.add(LOCK_SCREEN);
        expect(SecurityException.class, () -> manager.getMaximumFailedPasswordsForWipe(OTHER));
        expect(SecurityException.class, () -> manager.getPasswordHistoryLength(RECEIVER));
        expect(SecurityException.class, () -> manager.getPasswordExpiration(RECEIVER));
        expect(SecurityException.class, () -> manager.getPasswordExpirationTimeout(RECEIVER));
        permissions.add(QUERY);
        assertEquals(0, manager.getMaximumFailedPasswordsForWipe(OTHER));
        assertEquals(0L, manager.getMaximumTimeToLock(OTHER));
        assertEquals(PASSWORD_QUALITY_UNSPECIFIED, manager.getPasswordQuality(OTHER));
        expect(SecurityException.class, () -> manager.getKeyguardDisabledFeatures(OTHER));
        expect(SecurityException.class, () -> manager.getPasswordMinimumLength(OTHER));
    }

    public void testCredentialGuardsAndArgumentOrder() {
        assertFalse(manager.resetPassword("1234", 0));
        assertEquals(0, manager.getCurrentFailedPasswordAttempts());
        assertEquals(PASSWORD_COMPLEXITY_NONE, manager.getRequiredPasswordComplexity());
        manager.setRequiredPasswordComplexity(-1);
        manager.setTrustAgentConfiguration(null, null, null);
        assertTrue(manager.isUsingUnifiedPassword(RECEIVER));
        features.add(ADMIN);
        assertFalse(manager.setResetPasswordToken(null, null));
        assertFalse(manager.clearResetPasswordToken(null));
        assertFalse(manager.resetPasswordWithToken(null, null, null, 0));
        assertFalse(manager.isResetPasswordTokenActive(null));
        assertEquals(0L, manager.getRequiredStrongAuthTimeout(null));
        manager.setRequiredStrongAuthTimeout(RECEIVER, -1);
        expect(SecurityException.class, () -> manager.getRequiredStrongAuthTimeout(RECEIVER));
        expect(SecurityException.class, () -> manager.isUsingUnifiedPassword(RECEIVER));
        expect(SecurityException.class, () -> manager.getRequiredPasswordComplexity());
        expect(IllegalArgumentException.class, () -> manager.setRequiredPasswordComplexity(-1));
        expect(SecurityException.class, () -> manager.setRequiredPasswordComplexity(PASSWORD_COMPLEXITY_HIGH));
        features.add(LOCK_SCREEN);
        assertEquals(DEFAULT_STRONG_AUTH_TIMEOUT_MS, manager.getRequiredStrongAuthTimeout(null));
        expect(IllegalArgumentException.class, () -> manager.setRequiredStrongAuthTimeout(RECEIVER, -1));
        expect(SecurityException.class, () -> manager.setRequiredStrongAuthTimeout(RECEIVER, 1));
        expect(IllegalArgumentException.class, () -> manager.setResetPasswordToken(RECEIVER, null));
        expect(IllegalArgumentException.class, () -> manager.setResetPasswordToken(RECEIVER, new byte[31]));
        expect(SecurityException.class, () -> manager.setResetPasswordToken(RECEIVER, new byte[32]));
        expect(SecurityException.class, () -> manager.clearResetPasswordToken(RECEIVER));
        expect(SecurityException.class, () -> manager.isResetPasswordTokenActive(RECEIVER));
        expect(NullPointerException.class, () -> manager.resetPasswordWithToken(RECEIVER, "", null, 0));
        expect(SecurityException.class, () -> manager.resetPasswordWithToken(RECEIVER, "", new byte[32], 0));
        expect(NullPointerException.class, () -> manager.getTrustAgentConfiguration(RECEIVER, null));
        expect(NullPointerException.class, () -> manager.setTrustAgentConfiguration(RECEIVER, null, null));
        expect(SecurityException.class, () -> manager.setTrustAgentConfiguration(RECEIVER, OTHER, null));
        assertNull(manager.getTrustAgentConfiguration(null, OTHER));
        features.remove(ADMIN);
        expect(SecurityException.class, () -> manager.resetPassword(null, 0));
        expect(SecurityException.class, () -> manager.getCurrentFailedPasswordAttempts());
        permissions.add("android.permission.ACCESS_KEYGUARD_SECURE_STORAGE");
        assertEquals(0, manager.getCurrentFailedPasswordAttempts());
    }

    public void testProfileEnrollmentAndMessagesDoNotCreateAnOwner() {
        manager.clearProfileOwner(RECEIVER);
        manager.setProfileEnabled(RECEIVER);
        manager.transferOwnership(null, null, null);
        manager.setOrganizationColor(RECEIVER, 1);
        manager.setOrganizationName(RECEIVER, PACKAGE);
        manager.setOrganizationId(PACKAGE);
        manager.setDeviceOwnerLockScreenInfo(RECEIVER, PACKAGE);
        manager.setShortSupportMessage(RECEIVER, PACKAGE);
        manager.setLongSupportMessage(RECEIVER, PACKAGE);
        manager.setStartUserSessionMessage(RECEIVER, PACKAGE);
        manager.setEndUserSessionMessage(RECEIVER, PACKAGE);
        manager.setLogoutEnabled(RECEIVER, true);
        manager.setBackupServiceEnabled(RECEIVER, false);
        assertEquals(0xff00796b, manager.getOrganizationColor(RECEIVER));
        assertNull(manager.getOrganizationName(RECEIVER));
        assertEquals("", manager.getEnrollmentSpecificId());
        assertNull(manager.getShortSupportMessage(RECEIVER));
        assertNull(manager.getLongSupportMessage(RECEIVER));
        assertNull(manager.getStartUserSessionMessage(RECEIVER));
        assertNull(manager.getEndUserSessionMessage(RECEIVER));
        assertTrue(manager.getBindDeviceAdminTargetUsers(RECEIVER).isEmpty());
        assertTrue(manager.isBackupServiceEnabled(RECEIVER));
        assertFalse(manager.requestBugreport(RECEIVER));
        assertFalse(manager.isLogoutEnabled());
        features.add(ADMIN);
        expect(NullPointerException.class, () -> manager.transferOwnership(RECEIVER, null, null));
        expect(IllegalArgumentException.class, () -> manager.transferOwnership(RECEIVER, RECEIVER, null));
        expect(IllegalArgumentException.class, () -> manager.transferOwnership(RECEIVER,
                new ComponentName(PACKAGE, "OtherReceiver"), null));
        expect(SecurityException.class, () -> manager.transferOwnership(RECEIVER, OTHER, null));
        expect(SecurityException.class, () -> manager.clearProfileOwner(RECEIVER));
        expect(SecurityException.class, () -> manager.setProfileEnabled(RECEIVER));
        expect(SecurityException.class, () -> manager.getOrganizationColor(RECEIVER));
        expect(SecurityException.class, () -> manager.setOrganizationId(PACKAGE));
        expect(SecurityException.class, () -> manager.getEnrollmentSpecificId());
        expect(SecurityException.class, () -> manager.getBindDeviceAdminTargetUsers(RECEIVER));
        expect(SecurityException.class, () -> manager.getShortSupportMessage(RECEIVER));
        expect(SecurityException.class, () -> manager.setEndUserSessionMessage(RECEIVER, PACKAGE));
        expect(SecurityException.class, () -> manager.isBackupServiceEnabled(RECEIVER));
        expect(SecurityException.class, () -> manager.requestBugreport(RECEIVER));
    }

    public void testRestrictionsAndNullablePolicyLists() {
        List<String> apps = new ArrayList<>(Collections.singletonList(PACKAGE));
        manager.setAccountManagementDisabled(RECEIVER, PACKAGE, true);
        manager.setBluetoothContactSharingDisabled(RECEIVER, true);
        manager.setCrossProfileCalendarPackages(RECEIVER, null);
        manager.setCrossProfileCallerIdDisabled(RECEIVER, true);
        manager.setCrossProfileContactsSearchDisabled(RECEIVER, true);
        manager.setKeepUninstalledPackages(null, null);
        manager.setScreenCaptureDisabled(RECEIVER, true);
        assertFalse(manager.getScreenCaptureDisabled(RECEIVER));
        assertFalse(manager.getBluetoothContactSharingDisabled(RECEIVER));
        assertFalse(manager.getCrossProfileCallerIdDisabled(RECEIVER));
        assertFalse(manager.getCrossProfileContactsSearchDisabled(RECEIVER));
        assertNull(manager.getKeepUninstalledPackages(RECEIVER));
        assertFalse(manager.setPermittedAccessibilityServices(RECEIVER, apps));
        assertFalse(manager.setPermittedCrossProfileNotificationListeners(RECEIVER, apps));
        assertFalse(manager.setPermittedInputMethods(RECEIVER, apps));
        assertNull(manager.getPermittedAccessibilityServices(RECEIVER));
        assertNull(manager.getPermittedCrossProfileNotificationListeners(RECEIVER));
        assertNull(manager.getPermittedInputMethods(RECEIVER));
        features.add(ADMIN);
        expect(SecurityException.class, () -> manager.setCrossProfileCalendarPackages(RECEIVER, null));
        expect(SecurityException.class, () -> manager.setPermittedAccessibilityServices(RECEIVER, apps));
        expect(SecurityException.class, () -> manager.getPermittedCrossProfileNotificationListeners(RECEIVER));
        expect(NullPointerException.class, () -> manager.setKeepUninstalledPackages(null, null));
        expect(SecurityException.class, () -> manager.setKeepUninstalledPackages(null, apps));
        expect(SecurityException.class, () -> manager.getKeepUninstalledPackages(null));
        expect(SecurityException.class, () -> manager.getScreenCaptureDisabled(RECEIVER));
        expect(SecurityException.class, () -> manager.setScreenCaptureDisabled(null, true));
        expect(SecurityException.class, () -> manager.setAccountManagementDisabled(null, PACKAGE, true));
        expect(SecurityException.class, () -> manager.setPermittedInputMethods(null, apps));
        permissions.add("android.permission.MANAGE_DEVICE_POLICY_INPUT_METHODS");
        assertTrue(manager.setPermittedInputMethods(null, apps));
        apps.clear();
        assertEquals(Collections.singletonList(PACKAGE), manager.getPermittedInputMethods(null));
        manager.getPermittedInputMethods(null).clear();
        assertEquals(1, manager.getPermittedInputMethods(null).size());
        assertTrue(manager.setPermittedInputMethods(null, null));
        assertNull(manager.getPermittedInputMethods(null));
        permissions.add("android.permission.MANAGE_DEVICE_POLICY_ACCOUNT_MANAGEMENT");
        manager.setAccountManagementDisabled(null, PACKAGE, true);
        assertEquals(PACKAGE, manager.getAccountTypesWithManagementDisabled()[0]);
        manager.setAccountManagementDisabled(null, PACKAGE, false);
        assertEquals(0, manager.getAccountTypesWithManagementDisabled().length);
    }

    public void testTimePolicyFeatureBeforeValidation() {
        manager.setAutoTimePolicy(-1);
        manager.setAutoTimeZonePolicy(-1);
        manager.setAutoTimeEnabled(RECEIVER, true);
        manager.setAutoTimeZoneEnabled(RECEIVER, true);
        manager.setAutoTimeRequired(RECEIVER, true);
        assertEquals(AUTO_TIME_NOT_CONTROLLED_BY_POLICY, manager.getAutoTimePolicy());
        assertEquals(AUTO_TIME_ZONE_NOT_CONTROLLED_BY_POLICY, manager.getAutoTimeZonePolicy());
        assertFalse(manager.getAutoTimeEnabled(RECEIVER));
        assertFalse(manager.getAutoTimeZoneEnabled(RECEIVER));
        assertFalse(manager.getAutoTimeRequired());
        features.add(ADMIN);
        expect(IllegalArgumentException.class, () -> manager.setAutoTimePolicy(-1));
        expect(SecurityException.class, () -> manager.setAutoTimeZonePolicy(-1));
        expect(SecurityException.class, () -> manager.setAutoTimeEnabled(null, true));
        expect(SecurityException.class, () -> manager.setAutoTimeZoneEnabled(null, true));
        expect(SecurityException.class, () -> manager.getAutoTimePolicy());
        expect(SecurityException.class, () -> manager.getAutoTimeZonePolicy());
        permissions.add("android.permission.SET_TIME");
        assertEquals(AUTO_TIME_NOT_CONTROLLED_BY_POLICY, manager.getAutoTimePolicy());
        expect(SecurityException.class, () -> manager.getAutoTimeZonePolicy());
    }

    public void testTelephonyRequiresBothFeatures() {
        features.add(ADMIN);
        manager.setDefaultDialerApplication(PACKAGE);
        manager.setOverrideApnsEnabled(RECEIVER, true);
        assertFalse(manager.isOverrideApnEnabled(RECEIVER));
        assertFalse(manager.removeOverrideApn(RECEIVER, 1));
        features.add(PackageManager.FEATURE_TELEPHONY);
        expect(SecurityException.class, () -> manager.setDefaultDialerApplication(PACKAGE));
        expect(SecurityException.class, () -> manager.setOverrideApnsEnabled(RECEIVER, true));
        expect(SecurityException.class, () -> manager.removeOverrideApn(RECEIVER, 1));
        expect(SecurityException.class, () -> manager.isOverrideApnEnabled(RECEIVER));
        features.remove(ADMIN);
        assertFalse(manager.removeOverrideApn(RECEIVER, 1));
    }

    public void testNetworkingAndDelegates() {
        manager.setConfiguredNetworksLockdownState(RECEIVER, true);
        manager.setNetworkLoggingEnabled(null, true);
        manager.setSecurityLoggingEnabled(null, true);
        manager.setPreferentialNetworkServiceEnabled(true);
        manager.setNearbyAppStreamingPolicy(NEARBY_STREAMING_DISABLED);
        manager.setNearbyNotificationStreamingPolicy(NEARBY_STREAMING_DISABLED);
        assertFalse(manager.hasLockdownAdminConfiguredNetworks(RECEIVER));
        assertFalse(manager.isNetworkLoggingEnabled(null));
        assertFalse(manager.isSecurityLoggingEnabled(null));
        assertFalse(manager.isPreferentialNetworkServiceEnabled());
        assertEquals(NEARBY_STREAMING_NOT_CONTROLLED_BY_POLICY, manager.getNearbyAppStreamingPolicy());
        assertEquals(NEARBY_STREAMING_NOT_CONTROLLED_BY_POLICY, manager.getNearbyNotificationStreamingPolicy());
        assertEquals(PRIVATE_DNS_MODE_UNKNOWN, manager.getGlobalPrivateDnsMode(RECEIVER));
        assertNull(manager.getGlobalPrivateDnsHost(RECEIVER));
        assertFalse(manager.installCaCert(RECEIVER, new byte[0]));
        manager.uninstallAllUserCaCerts(null);
        manager.uninstallCaCert(RECEIVER, new byte[0]);
        expect(NullPointerException.class, () -> manager.uninstallCaCert(RECEIVER, null));
        features.add(ADMIN);
        expect(SecurityException.class, () -> manager.setGlobalPrivateDnsModeOpportunistic(RECEIVER));
        expect(SecurityException.class, () -> manager.getGlobalPrivateDnsHost(RECEIVER));
        expect(SecurityException.class, () -> manager.isNetworkLoggingEnabled(null));
        expect(SecurityException.class, () -> manager.setNetworkLoggingEnabled(null, true));
        expect(SecurityException.class, () -> manager.isSecurityLoggingEnabled(null));
        expect(SecurityException.class, () -> manager.isPreferentialNetworkServiceEnabled());
        expect(SecurityException.class, () -> manager.setPreferentialNetworkServiceEnabled(true));
        expect(SecurityException.class, () -> manager.getNearbyAppStreamingPolicy());
        expect(SecurityException.class, () -> manager.installCaCert(null, new byte[0]));
        expect(SecurityException.class, () -> manager.uninstallAllUserCaCerts(null));
        manager.uninstallCaCert(RECEIVER, new byte[0]);
        permissions.add("android.permission.READ_NEARBY_STREAMING_POLICY");
        permissions.add("android.permission.MANAGE_USERS");
        assertEquals(NEARBY_STREAMING_NOT_CONTROLLED_BY_POLICY, manager.getNearbyAppStreamingPolicy());
        assertFalse(manager.isNetworkLoggingEnabled(null));
        expect(SecurityException.class, () -> manager.setNetworkLoggingEnabled(null, true));
        expect(SecurityException.class, () -> manager.isNetworkLoggingEnabled(RECEIVER));
    }
}
