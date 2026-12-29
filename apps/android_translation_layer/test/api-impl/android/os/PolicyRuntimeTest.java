// SPDX-License-Identifier: GPL-3.0-only
package android.os;

import android.Manifest;
import android.app.ActivityThread;
import android.app.AppOpsManager;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.os.strictmode.CustomViolation;
import android.os.strictmode.IncorrectContextUseViolation;
import android.os.strictmode.Violation;
import android.provider.Settings;
import java.io.File;
import java.lang.reflect.Constructor;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.Set;
import junit.framework.TestCase;

public class PolicyRuntimeTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
	}

	private static class Caller extends ContextWrapper {
		final Set<String> granted = new HashSet<>();
		final ApplicationInfo info = new ApplicationInfo();
		int mode = AppOpsManager.MODE_DEFAULT;
		String op;
		Caller() { super(null); }
		@Override public ApplicationInfo getApplicationInfo() { return info; }
		@Override public String getOpPackageName() { return "org.example.policy"; }
		@Override public int checkSelfPermission(String permission) {
			return granted.contains(permission) ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
		}
		@Override public int checkCallingOrSelfPermission(String permission) { return checkSelfPermission(permission); }
		@Override public Object getSystemService(String name) {
			return new AppOpsManager() {
				@Override public int checkOpNoThrow(String operation, int uid, String pkg) {
					assertEquals(Process.myUid(), uid);
					assertEquals(getOpPackageName(), pkg);
					op = operation;
					return mode;
				}
			};
		}
	}

	private static void denied(Runnable request) {
		try { request.run(); fail(); } catch (SecurityException expected) {}
	}

	public void testSettingsAppOpsAndPermissionFallback() {
		Caller caller = new Caller();
		assertFalse(Settings.canDrawOverlays(caller));
		assertEquals(AppOpsManager.OPSTR_SYSTEM_ALERT_WINDOW, caller.op);
		assertFalse(Settings.System.canWrite(caller));
		assertEquals(AppOpsManager.OPSTR_WRITE_SETTINGS, caller.op);
		caller.granted.add(Manifest.permission.WRITE_SETTINGS);
		assertTrue(Settings.System.canWrite(caller));
		assertFalse(Settings.canDrawOverlays(caller));
		caller.mode = AppOpsManager.MODE_IGNORED;
		assertFalse(Settings.System.canWrite(caller));
		caller.granted.add("android.permission.SYSTEM_APPLICATION_OVERLAY");
		assertTrue(Settings.canDrawOverlays(caller));
		caller.granted.clear();
		caller.mode = AppOpsManager.MODE_ALLOWED;
		assertTrue(Settings.canDrawOverlays(caller));
		assertTrue(Settings.System.canWrite(caller));
		assertEquals("1.0", Settings.System.getString(null, "font_scale"));
		assertEquals("0", Settings.System.getString(null, "accelerometer_rotation"));
		assertNull(Settings.System.getString(null, "org.example.unset"));
	}

	public void testSerialAndBackportBitmap() {
		Caller caller = new Caller();
		caller.info.targetSdkVersion = 28;
		denied(() -> Build.getSerialForCaller(caller));
		caller.granted.add(Manifest.permission.READ_PHONE_STATE);
		assertEquals(Build.UNKNOWN, Build.getSerialForCaller(caller));
		caller.info.targetSdkVersion = 29;
		denied(() -> Build.getSerialForCaller(caller));
		caller.granted.add(Manifest.permission.READ_PRIVILEGED_PHONE_STATE);
		assertEquals(Build.UNKNOWN, Build.getSerialForCaller(caller));
		assertEquals(Build.UNKNOWN, Build.SERIAL);
		assertEquals(Build.BACKPORTED_FIX_STATUS_FIXED, Build.backportedFixStatus(63, "-9223372036854775808"));
		assertEquals(Build.BACKPORTED_FIX_STATUS_FIXED, Build.backportedFixStatus(64, "0,1"));
		assertEquals(Build.BACKPORTED_FIX_STATUS_UNKNOWN, Build.backportedFixStatus(65, "0,1"));
		assertEquals(Build.BACKPORTED_FIX_STATUS_UNKNOWN, Build.backportedFixStatus(0, "-1"));
		assertEquals(Build.BACKPORTED_FIX_STATUS_UNKNOWN, Build.backportedFixStatus(63, "invalid"));
		assertEquals(Build.BACKPORTED_FIX_STATUS_UNKNOWN, Build.getBackportedFixStatus(1024));
		assertNull(Build.getRadioVersion());
	}

	public void testStrictModeThreadCallbackAndRestoration() {
		StrictMode.ThreadPolicy old = StrictMode.getThreadPolicy();
		try {
			ArrayList<Violation> calls = new ArrayList<>();
			StrictMode.setThreadPolicy(new StrictMode.ThreadPolicy.Builder()
					.detectCustomSlowCalls().penaltyListener(Runnable::run, violation -> {
						calls.add(violation);
						StrictMode.noteSlowCall("recursive");
					}).build());
			StrictMode.noteSlowCall("first");
			StrictMode.noteSlowCall("second");
			assertEquals(2, calls.size());
			assertTrue(calls.get(0) instanceof CustomViolation);
			assertEquals("second", calls.get(1).getMessage());
			StrictMode.setThreadPolicy(new StrictMode.ThreadPolicy.Builder(StrictMode.getThreadPolicy())
					.permitCustomSlowCalls().build());
			StrictMode.noteSlowCall("ignored");
			assertEquals(2, calls.size());
			StrictMode.setThreadPolicy(new StrictMode.ThreadPolicy.Builder()
					.detectCustomSlowCalls().penaltyDeath().build());
			try {
				StrictMode.noteSlowCall("fatal");
				fail();
			} catch (RuntimeException expected) {
				assertTrue(expected.getCause() instanceof CustomViolation);
			}
		} finally {
			StrictMode.setThreadPolicy(old);
		}
	}

	public void testConfigurationContextViolation() {
		Context app = ActivityThread.currentApplication();
		Context config = app.createConfigurationContext(new Configuration());
		assertTrue(config.isConfigurationContext());
		assertTrue(new ContextWrapper(config).isConfigurationContext());
		assertTrue(config.createDeviceProtectedStorageContext().isConfigurationContext());
		StrictMode.VmPolicy old = StrictMode.getVmPolicy();
		try {
			ArrayList<Violation> calls = new ArrayList<>();
			StrictMode.setVmPolicy(new StrictMode.VmPolicy.Builder().detectIncorrectContextUse()
					.penaltyListener(Runnable::run, calls::add).build());
			StrictMode.assertConfigurationContext(config, "valid");
			assertTrue(calls.isEmpty());
			StrictMode.assertConfigurationContext(new ContextWrapper(null), "unscoped");
			assertEquals(1, calls.size());
			assertTrue(calls.get(0) instanceof IncorrectContextUseViolation);
			assertTrue(calls.get(0).getCause() instanceof IllegalAccessException);
		} finally {
			StrictMode.setVmPolicy(old);
		}
	}

	public void testFullUserAndProfileQueries() {
		Caller caller = new Caller();
		UserManager users = new UserManager(caller);
		int other = UserHandle.myUserId() + 1;
		assertFalse(users.isGuestUser());
		assertFalse(users.isDemoUser());
		assertFalse(users.isRestrictedProfile());
		assertFalse(users.isManagedProfile());
		assertFalse(users.isCommunalProfile());
		assertFalse(UserManager.isHeadlessSystemUserMode());
		assertFalse(UserManager.supportsMultipleUsers());
		denied(() -> users.isManagedProfile(other));
		caller.granted.add("android.permission.QUERY_USERS");
		assertFalse(users.isManagedProfile(other));
		assertFalse(users.isQuietModeEnabled(Process.myUserHandle()));
		try { users.isQuietModeEnabled(null); fail(); } catch (NullPointerException expected) {}
	}

	public void testUnprivilegedHardwareAndPowerQueries() {
		PowerManager power = new PowerManager();
		assertFalse(power.isSustainedPerformanceModeSupported());
		assertFalse(power.isPowerSaveMode());
		assertFalse(power.isDeviceIdleMode());
		assertFalse(power.isDeviceLightIdleMode());
		assertFalse(power.isLowPowerStandbyEnabled());
		assertFalse(power.isBatteryDischargePredictionPersonalized());
		assertEquals(PowerManager.LOCATION_MODE_NO_CHANGE, power.getLocationPowerSaveMode());
		power.userActivity(SystemClock.uptimeMillis(), false);
		assertFalse(WorkSource.isChainedBatteryAttributionEnabled(ActivityThread.currentApplication()));
		BatteryManager battery = new BatteryManager();
		assertNull(battery.getStringProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY));
		denied(() -> battery.getStringProperty(BatteryManager.BATTERY_PROPERTY_SERIAL_NUMBER));
		denied(() -> battery.getLongProperty(BatteryManager.BATTERY_PROPERTY_MANUFACTURING_DATE));
		denied(() -> new BugreportManager(new Caller()).cancelBugreport());
	}

	public void testNoMotorOrFrequencyControl() {
		Vibrator absent = new Vibrator(-1);
		assertFalse(absent.hasVibrator());
		assertEquals(-1, absent.getId());
		assertTrue(absent.areAllPrimitivesSupported());
		assertFalse(absent.areAllPrimitivesSupported(1, 2));
		assertFalse(absent.hasAmplitudeControl());
		assertFalse(absent.areEnvelopeEffectsSupported());
		assertNull(absent.getFrequencyProfile());
		assertTrue(Float.isNaN(absent.getResonantFrequency()));
		assertTrue(Float.isNaN(absent.getQFactor()));
		NullVibrator missing = new NullVibrator();
		assertEquals(-1, missing.getId());
		missing.vibrate(5);
		missing.vibrate(VibrationEffect.createOneShot(1, 50));
		try { missing.vibrate(new long[] {0, 1}, 2); fail(); } catch (ArrayIndexOutOfBoundsException expected) {}
	}

	public void testBundleFlagsAndWrappedDescriptors() throws Exception {
		Bundle value = new Bundle();
		assertFalse(value.isParcelled());
		assertNull(Bundle.setDefusable(null, true));
		assertSame(value, Bundle.setDefusable(value, true));
		Bundle copy = value.deepCopy();
		Bundle.setDefusable(value, false);
		assertEquals(0, value.mFlags & BaseBundle.FLAG_DEFUSABLE);
		assertEquals(BaseBundle.FLAG_DEFUSABLE, copy.mFlags & BaseBundle.FLAG_DEFUSABLE);
		try (ParcelFileDescriptor fd = new ParcelFileDescriptor(new java.io.FileDescriptor()) {
			@Override public int describeContents() { return 0; }
		}) {
			assertEquals(0, new ParcelFileDescriptor(fd).describeContents());
		}
	}

	public void testUnsupportedHintSessionValidation() throws Exception {
		Constructor<PerformanceHintManager> factory = PerformanceHintManager.class.getDeclaredConstructor();
		factory.setAccessible(true);
		PerformanceHintManager hints = factory.newInstance();
		assertEquals(-1L, hints.getPreferredUpdateRateNanos());
		assertNull(hints.createHintSession(new int[]{1}, 1));
		Constructor<PerformanceHintManager.Session> constructor = PerformanceHintManager.Session.class.getDeclaredConstructor();
		constructor.setAccessible(true);
		PerformanceHintManager.Session session = constructor.newInstance();
		session.setPreferPowerEfficiency(true);
		try { session.updateTargetWorkDuration(0); fail(); } catch (IllegalArgumentException expected) {}
		try { session.reportActualWorkDuration(-1); fail(); } catch (IllegalArgumentException expected) {}
		session.close();
		session.setThreads(null);
		session.close();
		assertEquals(0, new WorkDuration().describeContents());
	}

	public void testEnvironmentDirectories() {
		assertEquals(0, Process.getExclusiveCores().length);
		String root = System.getenv("ANDROID_ROOT");
		String storage = System.getenv("ANDROID_STORAGE");
		assertEquals(new File(root == null ? "/system" : root), Environment.getRootDirectory());
		assertEquals(new File(storage == null ? "/storage" : storage), Environment.getStorageDirectory());
		assertFalse(android.os.storage.StorageManager.isFileEncrypted());
	}
}
