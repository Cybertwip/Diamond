// SPDX-License-Identifier: GPL-3.0-only
package android.os;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Locale;
import java.util.Map;
import static android.os.PowerManager.*;

/** Read-only translation of kernel thermal trip points. A CPU temperature
 * alone cannot answer a question about the temperature of the enclosure. */
final class ThermalState {
	private static final int UNKNOWN = Integer.MIN_VALUE;
	private static final int WINDOW_MILLI_C = 30000;
	private final File root;
	private final ArrayList<Zone> zones = new ArrayList<>();
	private long scanned = -1;
	private Sample latest;

	ThermalState(File root) { this.root = root; }

	static final class Sample {
		final long time;
		final int status;
		final float headroom;
		final float slope;

		Sample(long time, int status, float headroom, float slope) {
			this.time = time;
			this.status = status;
			this.headroom = headroom;
			this.slope = slope;
		}

		float forecast(int seconds) {
			return seconds < 0 || seconds > 60 ? Float.NaN : Math.max(0f, headroom + slope * seconds);
		}

		Map<Integer, Float> thresholds() {
			return Float.isNaN(headroom) ? Collections.emptyMap() : Collections.singletonMap(THERMAL_STATUS_SEVERE, 1f);
		}
	}

	private static String read(File directory, String field) {
		try {
			return new String(Files.readAllBytes(new File(directory, field).toPath()), StandardCharsets.US_ASCII).trim();
		} catch (IOException | SecurityException unavailable) {
			return "";
		}
	}

	private static int temperature(File directory, String field) {
		try {
			int value = Integer.parseInt(read(directory, field));
			return value < -50000 || value > 250000 ? UNKNOWN : value;
		} catch (NumberFormatException invalid) {
			return UNKNOWN;
		}
	}

	private static final class Zone {
		final File dir;
		final boolean skin;
		int passive = Integer.MAX_VALUE, hot = Integer.MAX_VALUE, critical = Integer.MAX_VALUE;

		Zone(File dir) {
			this.dir = dir;
			String type = read(dir, "type").toLowerCase(Locale.ROOT);
			skin = type.contains("skin") || type.contains("surface");
			String[] fields = dir.list();
			if (fields == null) return;
			for (String field : fields) {
				if (!field.startsWith("trip_point_") || !field.endsWith("_type")) continue;
				int trip = temperature(dir, field.substring(0, field.length() - 4) + "temp");
				if (trip <= 0) continue;
				switch (read(dir, field)) {
				case "passive": passive = Math.min(passive, trip); break;
				case "hot": hot = Math.min(hot, trip); break;
				case "critical": critical = Math.min(critical, trip); break;
				}
			}
		}

		int status(int temp) {
			// Linux passive cooling starts throttling. Active fan trips alone say
			// nothing about throttling, so only the hot trip maps to severe.
			if (temp >= critical) return THERMAL_STATUS_CRITICAL;
			if (temp >= hot) return THERMAL_STATUS_SEVERE;
			if (temp >= passive) return THERMAL_STATUS_LIGHT;
			return THERMAL_STATUS_NONE;
		}
	}

	// At most one sysfs temperature read per zone each second, even if an app
	// queries status every frame. Pick up new sensors and trip edits occasionally.
	synchronized Sample sample(long now) {
		if (latest != null && now - latest.time < 1000) return latest;
		if (scanned < 0 || now - scanned >= 30000) {
			zones.clear();
			scanned = now;
			try {
				File[] entries = root.listFiles();
				if (entries != null) for (File entry : entries) {
					if (entry.getName().startsWith("thermal_zone")) zones.add(new Zone(entry));
				}
			} catch (SecurityException denied) {
				zones.clear();
			}
		}
		float headroom = Float.NaN;
		int status = THERMAL_STATUS_NONE;
		for (Zone zone : zones) {
			int temp = temperature(zone.dir, "temp");
			if (temp == UNKNOWN) continue;
			status = Math.max(status, zone.status(temp));
			if (zone.skin && zone.hot < Integer.MAX_VALUE) {
				float level = Math.max(0f, 1f + (temp - zone.hot) / (float)WINDOW_MILLI_C);
				if (Float.isNaN(headroom) || level > headroom) headroom = level;
			}
		}
		return latest = new Sample(now, status, headroom, updateTrend(now, headroom));
	}

	// Fit a line to recent readings. Discard history after a gap or missing data.
	private final long[] times = new long[6];
	private final float[] levels = new float[times.length];
	private int count, next;

	private float updateTrend(long now, float level) {
		if (latest == null || now - latest.time > 5000 || Float.isNaN(level)) count = next = 0;
		if (Float.isNaN(level)) return 0;
		times[next] = now;
		levels[next] = level;
		next = (next + 1) % times.length;
		if (count < times.length) count++;
		if (count < 3) return 0;
		double x = 0, y = 0, xx = 0, xy = 0;
		for (int i = 0; i < count; i++) {
			double t = (times[i] - now) / 1000.0;
			x += t;
			y += levels[i];
			xx += t * t;
			xy += t * levels[i];
		}
		return (float)((count * xy - x * y) / (count * xx - x * x));
	}
}
