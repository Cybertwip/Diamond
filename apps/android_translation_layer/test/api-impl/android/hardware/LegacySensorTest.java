// SPDX-License-Identifier: GPL-3.0-only
package android.hardware;

import static android.hardware.SensorManager.*;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import junit.framework.TestCase;

@SuppressWarnings("deprecation")
public class LegacySensorTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
	}

	private static final class Platform extends SensorManager {
		final Sensor acceleration = new Sensor(Sensor.TYPE_ACCELEROMETER);
		final Sensor compass = new Sensor(Sensor.TYPE_MAGNETIC_FIELD);
		final Sensor orientation = new Sensor(Sensor.TYPE_ORIENTATION);
		final Map<Sensor, SensorEventListener> registrations = new LinkedHashMap<>();
		int rate;
		@Override public List<Sensor> getSensorList(int type) {
			return Arrays.asList(acceleration, compass, orientation);
		}
		@Override public Sensor getDefaultSensor(int type) {
			for (Sensor sensor : getSensorList(Sensor.TYPE_ALL))
				if (sensor.getType() == type)
					return sensor;
			return null;
		}
		@Override public boolean registerListener(SensorEventListener listener, Sensor sensor, int interval) {
			rate = interval;
			assertNull(registrations.put(sensor, listener));
			return true;
		}
		@Override public void unregisterListener(SensorEventListener listener, Sensor sensor) {
			assertSame(listener, registrations.remove(sensor));
		}
	}

	private static final class Observer implements SensorListener {
		final List<Integer> ids = new ArrayList<>();
		final List<float[]> values = new ArrayList<>();
		int accuracy;
		@Override public void onAccuracyChanged(int sensor, int value) { accuracy = value; }
		@Override public void onSensorChanged(int sensor, float[] data) {
			ids.add(sensor);
			values.add(data.clone());
		}
	}

	public void testLegacyMaskAndAxisConversion() {
		Platform platform = new Platform();
		Observer observer = new Observer();
		assertFalse(platform.registerListener(observer, SENSOR_TEMPERATURE));
		assertFalse(platform.registerListener(observer, SENSOR_ACCELEROMETER, -2));
		assertTrue(platform.registerListener(observer, SENSOR_ACCELEROMETER | SENSOR_MAGNETIC_FIELD));
		assertEquals(SENSOR_DELAY_NORMAL, platform.rate);
		assertTrue(platform.registerListener(observer, SENSOR_ACCELEROMETER));
		assertEquals(2, platform.registrations.size());
		SensorEventListener bridge = platform.registrations.get(platform.acceleration);
		bridge.onAccuracyChanged(platform.acceleration, SENSOR_STATUS_ACCURACY_MEDIUM);
		assertEquals(SENSOR_STATUS_ACCURACY_MEDIUM, observer.accuracy);
		bridge.onSensorChanged(new SensorEvent(new float[]{1, 2, 3}, platform.acceleration));
		platform.unregisterListener(observer, SENSOR_ACCELEROMETER);
		bridge.onSensorChanged(new SensorEvent(new float[]{1, 2, 3}, platform.acceleration));
		bridge.onSensorChanged(new SensorEvent(new float[]{4, 5, 6}, platform.compass));
		assertEquals(Arrays.asList(SENSOR_ACCELEROMETER, SENSOR_MAGNETIC_FIELD), observer.ids);
		assertEquals(-1f, observer.values.get(0)[RAW_DATA_X], 0f);
		assertEquals(-3f, observer.values.get(0)[RAW_DATA_Z], 0f);
		assertEquals(-5f, observer.values.get(1)[RAW_DATA_Y], 0f);
		assertEquals(6f, observer.values.get(1)[RAW_DATA_Z], 0f);
		platform.unregisterListener(observer);
		assertTrue(platform.registrations.isEmpty());
	}

	public void testOrientationUsesSharedSensorAndWrapsNorth() {
		Platform platform = new Platform();
		Observer observer = new Observer();
		assertTrue(platform.registerListener(observer, SENSOR_ORIENTATION_RAW, SENSOR_DELAY_GAME));
		assertTrue(platform.registerListener(observer, SENSOR_ORIENTATION));
		assertEquals(1, platform.registrations.size());
		assertEquals(SENSOR_DELAY_GAME, platform.rate);
		SensorEventListener listener = platform.registrations.get(platform.orientation);
		for (int i = 0; i < 4; i++) {
			SensorEvent event = new SensorEvent(new float[]{(358 + i) % 360, 2, 3}, platform.orientation);
			event.timestamp = 20000000L * i;
			listener.onSensorChanged(event);
		}
		assertEquals(8, observer.ids.size());
		assertEquals(SENSOR_ORIENTATION_RAW, observer.ids.get(0).intValue());
		assertEquals(SENSOR_ORIENTATION, observer.ids.get(1).intValue());
		assertEquals(-3f, observer.values.get(0)[RAW_DATA_Z], 0f);
		float azimuth = observer.values.get(7)[0];
		assertTrue(azimuth >= 0 && azimuth < 360);
		platform.unregisterListener(observer, SENSOR_ORIENTATION);
		assertEquals(1, platform.registrations.size());
		listener.onSensorChanged(new SensorEvent(new float[]{15, 0, 0}, platform.orientation));
		assertEquals(9, observer.ids.size());
		assertEquals(SENSOR_ORIENTATION_RAW, observer.ids.get(8).intValue());
		platform.unregisterListener(observer);
		assertTrue(platform.registrations.isEmpty());
	}
}
