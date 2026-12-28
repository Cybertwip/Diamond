package android.os;

import java.util.ArrayList;
import java.util.concurrent.Executor;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

public final class PowerManager {
	// Locks are process-local. Diamond owns suspend and the lock screen, so a guest
	// never has to create a thread per acquire or write to a system power node.
	private static final class Timeouts {
		static final ScheduledThreadPoolExecutor scheduler = new ScheduledThreadPoolExecutor(1, task -> {
			Thread t = new Thread(task, "WakeLock");
			t.setDaemon(true);
			return t;
		});
		static {
			scheduler.setRemoveOnCancelPolicy(true);
			scheduler.setKeepAliveTime(30, TimeUnit.SECONDS);
			scheduler.allowCoreThreadTimeOut(true);
		}
	}

	public final class WakeLock {
		private boolean held;
		private boolean refCounted = true;
		private int internalCount, externalCount;
		private final ArrayList<Expiry> timeouts = new ArrayList<>();
		private WakeLockStateListener listener;
		private Executor executor;
		private WorkSource workSource;

		private final class Expiry implements Runnable {
			ScheduledFuture<?> future;
			public void run() {
				Runnable notify;
				synchronized (WakeLock.this) {
					if (!timeouts.remove(this)) return;
					notify = releaseLocked(true);
				}
				if (notify != null) notify.run();
			}
		}

		private void cancelTimeouts() {
			for (Expiry expiry : timeouts) expiry.future.cancel(false);
			timeouts.clear();
		}

		private Runnable change(boolean enabled) {
			if (held == enabled) return null;
			held = enabled;
			WakeLockStateListener target = listener;
			Executor dispatch = executor;
			return target == null ? null : () -> dispatch.execute(() -> target.onStateChanged(enabled));
		}

		public synchronized void setReferenceCounted(boolean value) {
			refCounted = value;
		}

		public void acquire() { acquireInternal(false, 0); }
		public void acquire(long timeout) { acquireInternal(true, timeout); }

		private void acquireInternal(boolean timed, long timeout) {
			Runnable notify;
			synchronized (this) {
				if (!refCounted || internalCount == 0) cancelTimeouts();
				internalCount++;
				externalCount++;
				notify = change(true);
				if (timed) {
					Expiry expiry = new Expiry();
					expiry.future = Timeouts.scheduler.schedule(expiry, timeout, TimeUnit.MILLISECONDS);
					timeouts.add(expiry);
				}
			}
			if (notify != null) notify.run();
		}

		public void release() { release(0); }

		private Runnable releaseLocked(boolean timedOut) {
			if (!timedOut && refCounted && externalCount == 0)
				throw new RuntimeException("WakeLock under-locked");
			if (!timedOut && externalCount > 0) externalCount--;
			if (internalCount > 0) internalCount--;
			if (refCounted && internalCount > 0) return null;
			cancelTimeouts();
			return change(false);
		}

		public void release(int flags) {
			Runnable notify;
			synchronized (this) { notify = releaseLocked(false); }
			if (notify != null) notify.run();
		}

		public synchronized boolean isHeld() { return held; }

		public synchronized void setWorkSource(WorkSource ws) {
			workSource = ws == null || ws.isEmpty() ? null : new WorkSource(ws);
		}

		public synchronized void setStateListener(Executor executor, WakeLockStateListener listener) {
			this.executor = java.util.Objects.requireNonNull(executor, "executor cannot be null");
			this.listener = listener;
		}
	}

	/* AOSP PowerManager.WakeLockStateListener */
	public interface WakeLockStateListener {
		void onStateChanged(boolean enabled);
	}

	public WakeLock newWakeLock(int levelAndFlags, String tag) {
		switch (levelAndFlags & 0xffff) {
		case PARTIAL_WAKE_LOCK:
		case SCREEN_DIM_WAKE_LOCK:
		case SCREEN_BRIGHT_WAKE_LOCK:
		case FULL_WAKE_LOCK:
		case PROXIMITY_SCREEN_OFF_WAKE_LOCK:
		case 0x40: // DOZE_WAKE_LOCK
		case 0x80: // DRAW_WAKE_LOCK
			break;
		default:
			throw new IllegalArgumentException("Must specify a valid wake lock level.");
		}
		if (tag == null) throw new IllegalArgumentException("The tag must not be null.");
		return new WakeLock();
	}

	public void goToSleep(long time) {
		// This requires DEVICE_POWER permission which is only possible for system processes. Any normal application gets a SecurityException.
		throw new SecurityException();
	}

	public void userActivity(long dummy, boolean dummy2) {}

	/* AOSP PowerManager wake lock levels and flags (public API values) */
	public static final int PARTIAL_WAKE_LOCK = 0x00000001;
	public static final int SCREEN_DIM_WAKE_LOCK = 0x00000006;
	public static final int SCREEN_BRIGHT_WAKE_LOCK = 0x0000000a;
	public static final int FULL_WAKE_LOCK = 0x1a;
	public static final int PROXIMITY_SCREEN_OFF_WAKE_LOCK = 0x00000020;
	public static final int ACQUIRE_CAUSES_WAKEUP = 0x10000000;
	public static final int ON_AFTER_RELEASE = 0x20000000;
	public static final int RELEASE_FLAG_WAIT_FOR_NO_PROXIMITY = 1 << 0;

	/* AOSP PowerManager thermal API (THERMAL_STATUS_* = Temperature.THROTTLING_*). ATL has no ThermalManagerService:
	 * the status is NONE (a device that is not throttled), the headroom is NaN as documented for a device without
	 * the HAL ("NaN if not supported"), listeners are kept but never called, and the sustained performance mode
	 * is off (config_sustainedPerformanceModeSupported is false in AOSP's config.xml) */
	public static final int THERMAL_STATUS_NONE = 0;
	public static final int THERMAL_STATUS_LIGHT = 1;
	public static final int THERMAL_STATUS_MODERATE = 2;
	public static final int THERMAL_STATUS_SEVERE = 3;
	public static final int THERMAL_STATUS_CRITICAL = 4;
	public static final int THERMAL_STATUS_EMERGENCY = 5;
	public static final int THERMAL_STATUS_SHUTDOWN = 6;

	public interface OnThermalStatusChangedListener {
		void onThermalStatusChanged(int status);
	}

	private final java.util.Map<OnThermalStatusChangedListener, java.util.concurrent.Executor> mThermalListeners = new java.util.HashMap<>();

	public int getCurrentThermalStatus() {
		return THERMAL_STATUS_NONE;
	}

	public void addThermalStatusListener(OnThermalStatusChangedListener listener) {
		java.util.Objects.requireNonNull(listener, "listener cannot be null");
		addThermalStatusListener(Runnable::run, listener);
	}

	public void addThermalStatusListener(java.util.concurrent.Executor executor, OnThermalStatusChangedListener listener) {
		java.util.Objects.requireNonNull(listener, "listener cannot be null");
		java.util.Objects.requireNonNull(executor, "executor cannot be null");
		synchronized (mThermalListeners) {
			if (mThermalListeners.containsKey(listener))
				throw new IllegalArgumentException("Listener already registered: " + listener);
			mThermalListeners.put(listener, executor);
		}
	}

	public void removeThermalStatusListener(OnThermalStatusChangedListener listener) {
		java.util.Objects.requireNonNull(listener, "listener cannot be null");
		synchronized (mThermalListeners) {
			if (mThermalListeners.remove(listener) == null)
				throw new IllegalArgumentException("Listener was not added");
		}
	}

	public float getThermalHeadroom(int forecastSeconds) {
		return Float.NaN;
	}

	public boolean isSustainedPerformanceModeSupported() {
		return false;
	}

	public static final int LOCATION_MODE_NO_CHANGE = 0;
	public static final int LOCATION_MODE_GPS_DISABLED_WHEN_SCREEN_OFF = 1;
	public static final int LOCATION_MODE_ALL_DISABLED_WHEN_SCREEN_OFF = 2;
	public static final int LOCATION_MODE_FOREGROUND_ONLY = 3;
	public static final int LOCATION_MODE_THROTTLE_REQUESTS_WHEN_SCREEN_OFF = 4;

	/* AOSP getLocationPowerSaveMode(): without battery saver (isPowerSaveMode() is false) nothing changes */
	public int getLocationPowerSaveMode() {
		return LOCATION_MODE_NO_CHANGE;
	}

	public boolean isPowerSaveMode() {
		return false;
	}

	public boolean isScreenOn() {
		return isInteractive();
	}

	public boolean isIgnoringBatteryOptimizations(String packageName) {
		return !isPowerSaveMode() && !isDeviceIdleMode();
	}

	public boolean isDeviceIdleMode() {
		return false;
	}

	/* AOSP PowerManager.isDeviceLightIdleMode asks the power manager service; ATL has none and
	 * never enters doze, which is what the service reports for an active device. */
	public boolean isDeviceLightIdleMode() {
		return false;
	}

	/* AOSP PowerManager.isLowPowerStandbyEnabled: low power standby is off by default on Android. */
	public boolean isLowPowerStandbyEnabled() {
		return false;
	}

	public boolean isInteractive() {
		return DiamondState.read().interactive();
	}

	public boolean isWakeLockLevelSupported(int level) {
		// Runtime standby keeps guest CPU work running but has no host display lock control.
		return level == PARTIAL_WAKE_LOCK;
	}

	/* AOSP PowerManager.OnThermalHeadroomChangedListener; like the thermal status listeners the listeners are kept
	 * and never called (no ThermalManagerService, never throttled) */
	public interface OnThermalHeadroomChangedListener {
		void onThermalHeadroomChanged(float headroom, float forecastHeadroom, int forecastSeconds,
		                              java.util.Map<Integer, Float> thresholds);
	}

	private final java.util.Map<OnThermalHeadroomChangedListener, java.util.concurrent.Executor> mThermalHeadroomListeners =
	    new java.util.HashMap<>();

	public void addThermalHeadroomListener(OnThermalHeadroomChangedListener listener) {
		java.util.Objects.requireNonNull(listener, "Thermal headroom listener cannot be null");
		addThermalHeadroomListener(Runnable::run, listener);
	}

	public void addThermalHeadroomListener(java.util.concurrent.Executor executor, OnThermalHeadroomChangedListener listener) {
		java.util.Objects.requireNonNull(listener, "Thermal headroom listener cannot be null");
		java.util.Objects.requireNonNull(executor, "Executor cannot be null");
		synchronized (mThermalHeadroomListeners) {
			if (mThermalHeadroomListeners.containsKey(listener))
				throw new IllegalArgumentException("Thermal headroom listener already registered: " + listener);
			mThermalHeadroomListeners.put(listener, executor);
		}
	}

	public void removeThermalHeadroomListener(OnThermalHeadroomChangedListener listener) {
		java.util.Objects.requireNonNull(listener, "Thermal headroom listener cannot be null");
		synchronized (mThermalHeadroomListeners) {
			if (mThermalHeadroomListeners.remove(listener) == null)
				throw new IllegalArgumentException("Thermal headroom listener was not added");
		}
	}

	/* AOSP getThermalHeadroomThresholds(): the map holds a status only if the manufacturer defined a threshold
	 * for it (convertThresholdsToMap() drops NaN); without sensors there is none */
	public java.util.Map<Integer, Float> getThermalHeadroomThresholds() {
		return new android.util.ArrayMap<>();
	}

	/* AOSP getBatteryDischargePrediction(): null "if the device is powered, charging, or an error was
	 * encountered"; a device without battery is powered */
	public java.time.Duration getBatteryDischargePrediction() {
		long remaining = BatteryManager.state().timeToEmpty;
		return remaining > 0 ? java.time.Duration.ofMillis(remaining) : null;
	}

	public boolean isBatteryDischargePredictionPersonalized() {
		return false;
	}

	/* AOSP isExemptFromLowPowerStandby()/isAllowedInLowPowerStandby(): true "if Low Power Standby is disabled",
	 * which is the default (see isLowPowerStandbyEnabled()) */
	public boolean isExemptFromLowPowerStandby() {
		return !isLowPowerStandbyEnabled();
	}

	public boolean isAllowedInLowPowerStandby(int reason) {
		return !isLowPowerStandbyEnabled();
	}

	public boolean isAllowedInLowPowerStandby(String feature) {
		return !isLowPowerStandbyEnabled();
	}

	/* AOSP PowerManager.isRebootingUserspaceSupportedImpl() is false */
	public static boolean isRebootingUserspaceSupportedImpl() {
		return false;
	}

	public boolean isRebootingUserspaceSupported() {
		return isRebootingUserspaceSupportedImpl();
	}

	public static final String REBOOT_USERSPACE = "userspace";

	/* AOSP reboot(): the userspace check, then PowerManagerService.reboot() needs the REBOOT permission, which a
	 * normal application does not hold (SecurityException, as for goToSleep() above) */
	public void reboot(String reason) {
		if (REBOOT_USERSPACE.equals(reason) && !isRebootingUserspaceSupported()) {
			throw new UnsupportedOperationException("Attempted userspace reboot on a device that doesn't support it");
		}
		throw new SecurityException();
	}
}
