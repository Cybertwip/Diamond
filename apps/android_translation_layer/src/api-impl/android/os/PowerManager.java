package android.os;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.Map;
import java.util.Objects;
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

	private static final class SystemSensors {
		static final ThermalState instance = new ThermalState(new java.io.File("/sys/class/thermal"));
	}

	private static final class ThermalDispatch {
		// Never let an app's direct executor delay wake lock expirations.
		static final ScheduledThreadPoolExecutor timer = new ScheduledThreadPoolExecutor(1, task -> {
			Thread thread = new Thread(task, "ThermalMonitor");
			thread.setDaemon(true);
			return thread;
		});
		static {
			timer.setRemoveOnCancelPolicy(true);
			timer.setKeepAliveTime(15, TimeUnit.SECONDS);
			timer.allowCoreThreadTimeOut(true);
		}
	}

	private final ThermalState thermal;
	private final Map<OnThermalStatusChangedListener, Subscription> statuses = new HashMap<>();
	private final Map<OnThermalHeadroomChangedListener, Subscription> headrooms = new HashMap<>();
	private ScheduledFuture<?> watcher;
	private ThermalState.Sample lastDelivery;

	public PowerManager() { this(SystemSensors.instance); }
	PowerManager(ThermalState thermal) { this.thermal = thermal; }

	private static final class Subscription {
		final Executor executor;
		volatile boolean active = true;
		Subscription(Executor executor) { this.executor = Objects.requireNonNull(executor); }
		void dispatch(Runnable callback) {
			try {
				executor.execute(() -> { if (active) callback.run(); });
			} catch (RuntimeException e) {
				android.util.Log.w("PowerManager", "Thermal listener failed", e);
			}
		}
	}

	private ThermalState.Sample reading() { return thermal.sample(SystemClock.elapsedRealtime()); }

	private <T> void subscribe(Map<T, Subscription> listeners, T listener, Executor executor,
	                         java.util.function.Consumer<ThermalState.Sample> initial) {
		Objects.requireNonNull(listener);
		Subscription sub = new Subscription(executor);
		ThermalState.Sample sample;
		synchronized (statuses) {
			if (listeners.containsKey(listener)) throw new IllegalArgumentException("Listener already registered");
			listeners.put(listener, sub);
			sample = reading();
			if (watcher == null) {
				lastDelivery = sample;
				watcher = ThermalDispatch.timer.scheduleWithFixedDelay(this::poll, 2, 2, TimeUnit.SECONDS);
			}
		}
		sub.dispatch(() -> initial.accept(sample));
	}

	private <T> void unsubscribe(Map<T, Subscription> listeners, T listener) {
		synchronized (statuses) {
			Subscription sub = listeners.remove(Objects.requireNonNull(listener));
			if (sub == null) throw new IllegalArgumentException("Listener was not added");
			sub.active = false;
			if (statuses.isEmpty() && headrooms.isEmpty()) {
				watcher.cancel(false);
				watcher = null;
			}
		}
	}

	private void poll() {
		ThermalState.Sample next = reading();
		Map<OnThermalStatusChangedListener, Subscription> changed = null;
		Map<OnThermalHeadroomChangedListener, Subscription> levels = null;
		synchronized (statuses) {
			if (watcher == null || next.time <= lastDelivery.time) return;
			if (lastDelivery.status != next.status && !statuses.isEmpty()) changed = new HashMap<>(statuses);
			if (!headrooms.isEmpty() && (Float.compare(lastDelivery.headroom, next.headroom) != 0
			    || Float.compare(lastDelivery.forecast(10), next.forecast(10)) != 0)) levels = new HashMap<>(headrooms);
			lastDelivery = next;
		}
		if (changed != null)
			changed.forEach((listener, sub) -> sub.dispatch(() -> listener.onThermalStatusChanged(next.status)));
		if (levels != null)
			levels.forEach((listener, sub) -> sub.dispatch(() -> deliverHeadroom(listener, next)));
	}

	private static void deliverHeadroom(OnThermalHeadroomChangedListener listener, ThermalState.Sample sample) {
		if (!Float.isNaN(sample.headroom))
			listener.onThermalHeadroomChanged(sample.headroom, sample.forecast(10), 10, sample.thresholds());
	}

	public int getCurrentThermalStatus() { return reading().status; }

	public void addThermalStatusListener(OnThermalStatusChangedListener listener) {
		addThermalStatusListener(new HandlerExecutor(new Handler(Looper.getMainLooper())), listener);
	}

	public void addThermalStatusListener(Executor executor, OnThermalStatusChangedListener listener) {
		subscribe(statuses, listener, executor, sample -> listener.onThermalStatusChanged(sample.status));
	}

	public void removeThermalStatusListener(OnThermalStatusChangedListener listener) {
		unsubscribe(statuses, listener);
	}

	private long lastHeadroom = -1;
	public synchronized float getThermalHeadroom(int forecastSeconds) {
		long now = SystemClock.elapsedRealtime();
		if (lastHeadroom >= 0 && now - lastHeadroom < 500) return Float.NaN;
		float result = thermal.sample(now).forecast(forecastSeconds);
		if (!Float.isNaN(result)) lastHeadroom = now;
		return result;
	}

	public boolean isSustainedPerformanceModeSupported() {
		return android.content.res.Resources.getSystem().getBoolean(
				com.android.internal.R.bool.config_sustainedPerformanceModeSupported);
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
		return new PowerWhitelistManager().isWhitelisted(packageName, true);
	}

	public boolean isDeviceIdleMode() {
		return false;
	}

	/* AOSP PowerManager.isDeviceLightIdleMode asks the power manager service; ATL has none and
	 * never enters doze, which is what the service reports for an active device. */
	public boolean isDeviceLightIdleMode() {
		return false;
	}

	public boolean isLowPowerStandbyEnabled() {
		android.content.res.Resources resources = android.content.res.Resources.getSystem();
		return resources.getBoolean(com.android.internal.R.bool.config_lowPowerStandbySupported)
		    && resources.getBoolean(com.android.internal.R.bool.config_lowPowerStandbyEnabledByDefault);
	}

	public boolean isInteractive() {
		return DiamondState.read().interactive();
	}

	public boolean isWakeLockLevelSupported(int level) {
		// Runtime standby keeps guest CPU work running but has no host display lock control.
		return level == PARTIAL_WAKE_LOCK;
	}

	public interface OnThermalHeadroomChangedListener {
		void onThermalHeadroomChanged(float headroom, float forecastHeadroom, int forecastSeconds,
		                              java.util.Map<Integer, Float> thresholds);
	}

	public void addThermalHeadroomListener(OnThermalHeadroomChangedListener listener) {
		addThermalHeadroomListener(new HandlerExecutor(new Handler(Looper.getMainLooper())), listener);
	}

	public void addThermalHeadroomListener(Executor executor, OnThermalHeadroomChangedListener listener) {
		subscribe(headrooms, listener, executor, sample -> deliverHeadroom(listener, sample));
	}

	public void removeThermalHeadroomListener(OnThermalHeadroomChangedListener listener) {
		unsubscribe(headrooms, listener);
	}

	public Map<Integer, Float> getThermalHeadroomThresholds() { return reading().thresholds(); }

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
