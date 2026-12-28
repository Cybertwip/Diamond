// SPDX-License-Identifier: GPL-3.0-only
package android.app.admin;

import android.app.ActivityThread;
import android.content.ComponentName;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.UserHandle;
import java.util.Collections;
import java.util.HashSet;
import java.util.Set;
import junit.framework.TestCase;

import static android.app.admin.DevicePolicyManager.*;

public class DevicePolicyManagerTest extends TestCase {
    private static final String PACKAGE = "org.example.policy";
    private static final ComponentName RECEIVER = new ComponentName(PACKAGE, PACKAGE + ".Receiver");
    private static final ComponentName OTHER = new ComponentName("org.example.other", "Receiver");

    private final Set<String> features = new HashSet<>();
    private boolean complexityGranted;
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
            @Override public int checkSelfPermission(String permission) {
                return complexityGranted && "android.permission.REQUEST_PASSWORD_COMPLEXITY".equals(permission)
                        ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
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
        complexityGranted = true;
        assertEquals(PASSWORD_COMPLEXITY_NONE, manager.getPasswordComplexity());
        assertEquals(0, manager.getPasswordMaximumLength(PASSWORD_QUALITY_NUMERIC));
        assertFalse(manager.isDeviceIdAttestationSupported());
        assertFalse(manager.isUniqueDeviceAttestationSupported());
        features.add("android.software.secure_lock_screen");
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
}
