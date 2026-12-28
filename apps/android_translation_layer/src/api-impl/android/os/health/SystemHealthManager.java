package android.os.health;

import android.os.Parcel;
import android.system.Os;
import android.system.OsConstants;
import java.io.BufferedReader;
import java.io.FileReader;
import java.io.IOException;

public class SystemHealthManager {
	// UidHealthStats keys. ATL can measure CPU time for this process, but has no
	// battery attribution for the remaining Linux processes sharing its host UID.
	private static final int USER_CPU_TIME_MS = 10062;
	private static final int SYSTEM_CPU_TIME_MS = 10063;

	static long[] cpuMillis(String stat, long ticks) {
		if (stat == null || ticks <= 0) return null;
		// comm may contain whitespace or parentheses. Field 3 follows the last ')'.
		int end = stat.lastIndexOf(')');
		if (end < 0) return null;
		String[] fields = stat.substring(end + 1).trim().split("\\s+");
		if (fields.length < 13) return null;
		try {
			return new long[]{Long.parseLong(fields[11]) * 1000 / ticks, Long.parseLong(fields[12]) * 1000 / ticks};
		} catch (NumberFormatException badRecord) {
			return null;
		}
	}

	public HealthStats takeMyUidSnapshot() {
		long[] times;
		try (BufferedReader reader = new BufferedReader(new FileReader("/proc/self/stat"))) {
			times = cpuMillis(reader.readLine(), Os.sysconf(OsConstants._SC_CLK_TCK));
		} catch (IOException | SecurityException unavailable) {
			return null;
		}
		if (times == null) return null;
		Parcel snapshot = Parcel.obtain();
		try {
			snapshot.writeString("UidHealthStats");
			snapshot.writeInt(0); // timers
			snapshot.writeInt(2);
			snapshot.writeInt(USER_CPU_TIME_MS);
			snapshot.writeLong(times[0]);
			snapshot.writeInt(SYSTEM_CPU_TIME_MS);
			snapshot.writeLong(times[1]);
			snapshot.writeInt(0); // nested stats
			snapshot.writeInt(0); // named timers
			snapshot.writeInt(0); // named measurements
			snapshot.setDataPosition(0);
			return new HealthStats(snapshot);
		} finally {
			snapshot.recycle();
		}
	}
}
