// SPDX-License-Identifier: GPL-3.0-only
package android.os;

import java.io.File;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

public class PowerStateTest extends TestCase {
	public void testScreenLockAndAlertsAreIndependent() {
		DiamondState dark = DiamondState.decode(1, 14);
		assertFalse(dark.interactive());
		assertTrue(dark.locked());
		assertTrue(dark.secure());
		assertTrue(dark.alerts());
		DiamondState peek = DiamondState.decode(1, 7);
		assertTrue(peek.interactive());
		assertTrue(peek.locked());
		assertTrue(peek.secure());
		assertFalse(peek.alerts());
		assertFalse(DiamondState.decode(1, 13).locked());
		assertFalse(DiamondState.decode(1, 3).secure());
		assertFalse(DiamondState.decode(2, 15).secure());
		assertFalse(DiamondState.decode(1, -1).locked());
	}

	public void testProfileIdentity() {
		UserManager manager = new UserManager();
		UserHandle current = Process.myUserHandle();
		UserHandle other = new UserHandle(current.getIdentifier() + 1);
		assertTrue(manager.isUserUnlocked());
		assertTrue(manager.isUserRunning(current));
		assertFalse(manager.isUserRunningOrStopping(other));
		assertFalse(manager.isUserUnlocked(other));
		assertEquals(-1L, manager.getSerialNumberForUser(other));
		assertNull(manager.getUserForSerialNumber(-1));
		assertEquals(current, manager.getUserForSerialNumber(manager.getSerialNumberForUser(current)));
		assertEquals(Arrays.asList(current), manager.getUserProfiles());
		assertEquals(1, manager.getUserCount());
		assertFalse(manager.hasUserRestriction(UserManager.DISALLOW_INSTALL_APPS));
		assertFalse(manager.isProfile());
		assertTrue(manager.getUserName().length() > 0);
	}

	public void testTimeoutReacquisitionAndBalancedRelease() throws Exception {
		PowerManager manager = new PowerManager();
		PowerManager.WakeLock lock = manager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "test");
		LinkedBlockingQueue<Boolean> events = new LinkedBlockingQueue<>();
		lock.setStateListener(Runnable::run, events::add);
		lock.acquire(40);
		lock.release();
		lock.acquire();
		assertEquals(Boolean.TRUE, events.poll());
		assertEquals(Boolean.FALSE, events.poll());
		assertEquals(Boolean.TRUE, events.poll());
		assertNull(events.poll(100, TimeUnit.MILLISECONDS));
		assertTrue(lock.isHeld());
		lock.acquire();
		lock.release();
		assertTrue(lock.isHeld());
		lock.release();
		assertEquals(Boolean.FALSE, events.poll());
		lock.acquire(10);
		assertEquals(Boolean.TRUE, events.poll());
		assertEquals(Boolean.FALSE, events.poll(5, TimeUnit.SECONDS));
		lock.release(); // timeout consumed the internal count only
		assertFalse(lock.isHeld());
		try { lock.release(); fail(); } catch (RuntimeException expected) {}
	}

	public void testNonCountingLockRenews() throws Exception {
		PowerManager manager = new PowerManager();
		try { manager.newWakeLock(0, "test"); fail(); } catch (IllegalArgumentException expected) {}
		try { manager.newWakeLock(PowerManager.FULL_WAKE_LOCK, null); fail(); } catch (IllegalArgumentException expected) {}
		PowerManager.WakeLock lock = manager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "test");
		lock.setReferenceCounted(false);
		lock.acquire(60);
		lock.acquire();
		Thread.sleep(120);
		assertTrue(lock.isHeld());
		lock.release();
		assertFalse(lock.isHeld());
	}

	private static void put(File dir, String key, String value) throws Exception {
		Files.write(new File(dir, key).toPath(), (value + "\n").getBytes("UTF-8"));
	}

	public void testThermalSensorsAndStatusDelivery() throws Exception {
		File root = Files.createTempDirectory("thermal").toFile();
		File zone = new File(root, "thermal_zone0");
		try {
			assertTrue(zone.mkdir());
			put(zone, "type", "cpu");
			put(zone, "trip_point_0_type", "passive");
			put(zone, "trip_point_0_temp", "35000");
			put(zone, "trip_point_1_type", "hot");
			put(zone, "trip_point_1_temp", "50000");
			put(zone, "temp", "38000");
			ThermalState sensors = new ThermalState(root);
			assertEquals(PowerManager.THERMAL_STATUS_LIGHT, sensors.sample(0).status);
			assertTrue(Float.isNaN(sensors.sample(0).forecast(0)));
			assertTrue(sensors.sample(0).thresholds().isEmpty());
			put(zone, "type", "skin");
			assertEquals(0.6f, sensors.sample(30000).forecast(10), 0.001f);
			put(zone, "temp", "39000");
			assertEquals(0.6f, sensors.sample(30005).forecast(0), 0.001f);
			sensors.sample(31000);
			put(zone, "temp", "40000");
			assertEquals(1.0f, sensors.sample(32000).forecast(10), 0.001f);
			put(zone, "temp", "unavailable");
			assertTrue(Float.isNaN(sensors.sample(33000).forecast(0)));
			put(zone, "temp", "50000");
			PowerManager manager = new PowerManager(new ThermalState(root));
			assertEquals(1f, manager.getThermalHeadroom(0), 0f);
			LinkedBlockingQueue<Integer> statuses = new LinkedBlockingQueue<>();
			PowerManager.OnThermalStatusChangedListener listener = statuses::add;
			manager.addThermalStatusListener(Runnable::run, listener);
			try {
				assertEquals(Integer.valueOf(PowerManager.THERMAL_STATUS_SEVERE), statuses.poll());
				try { manager.addThermalStatusListener(Runnable::run, listener); fail(); }
				catch (IllegalArgumentException expected) {}
				put(zone, "temp", "27000");
				assertEquals(Integer.valueOf(PowerManager.THERMAL_STATUS_NONE), statuses.poll(8, TimeUnit.SECONDS));
			} finally { manager.removeThermalStatusListener(listener); }
		} finally {
			for (File entry : zone.listFiles()) entry.delete();
			zone.delete();
			root.delete();
		}
	}

	public void testOnlySystemSupplyAndLinuxUnits() throws Exception {
		File root = Files.createTempDirectory("power").toFile();
		File pad = new File(root, "controller"), bat = new File(root, "BAT0");
		try {
			assertTrue(pad.mkdir());
			put(pad, "type", "Battery");
			put(pad, "scope", "Device");
			assertFalse(BatteryManager.sample(root).present);
			assertTrue(bat.mkdir());
			put(bat, "scope", "System");
			put(bat, "type", "Battery");
			put(bat, "status", "Discharging");
			put(bat, "capacity", "68");
			put(bat, "current_now", "-62000");
			put(bat, "energy_now", "5123000");
			put(bat, "voltage_now", "3945000");
			put(bat, "time_to_empty_now", "657");
			put(bat, "time_to_full_now", "430");
			BatteryManager.State state = BatteryManager.sample(root);
			assertTrue(state.present);
			assertEquals(68, state.level);
			assertEquals(-62000L, state.current);
			assertEquals(Long.MIN_VALUE, state.average);
			assertEquals(5123000000L, state.energy);
			assertEquals(3945, state.voltage);
			assertEquals(657000L, state.timeToEmpty);
			assertEquals(-1L, state.timeToFull);
			put(bat, "status", "Charging");
			put(bat, "energy_now", "9223372036854775807");
			state = BatteryManager.sample(root);
			assertEquals(430000L, state.timeToFull);
			assertEquals(-1L, state.timeToEmpty);
			assertEquals(Long.MIN_VALUE, state.energy);
		} finally {
			for (File dir : root.listFiles()) {
				for (File item : dir.listFiles()) item.delete();
				dir.delete();
			}
			root.delete();
		}
	}
}
