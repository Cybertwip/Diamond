package android.util;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.IOException;
import java.io.Reader;
import java.util.Arrays;
import java.util.HashMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/* AOSP android.util.EventLog: binary events for the "events" log buffer. ATL has no logd, so the events go to
 * the log as text (tag number and values), and there is no event-log-tags file to name the tags. */
public class EventLog {
	private static final String TAG = "EventLog";

	private EventLog() {}

	private static int write(int tag, String value) {
		String line = tag + " " + value;
		Log.i(TAG, line);
		return line.length();
	}

	public static int writeEvent(int tag, int value) {
		return write(tag, String.valueOf(value));
	}

	public static int writeEvent(int tag, long value) {
		return write(tag, String.valueOf(value));
	}

	public static int writeEvent(int tag, float value) {
		return write(tag, String.valueOf(value));
	}

	public static int writeEvent(int tag, String str) {
		return write(tag, String.valueOf(str));
	}

	public static int writeEvent(int tag, Object... list) {
		return write(tag, Arrays.deepToString(list));
	}

	/* the name of an event tag, from /system/etc/event-log-tags on Android: none here */
	static final class Tags {
		final HashMap<String, Integer> codes = new HashMap<>();
		final HashMap<Integer, String> names = new HashMap<>();

		void read(Reader source) throws IOException {
			Pattern definition = Pattern.compile("^\\s*(\\d+)\\s+(\\w+)\\s*(\\(.*\\))?\\s*$");
			BufferedReader lines = new BufferedReader(source);
			for (String line; (line = lines.readLine()) != null;) {
				Matcher match = definition.matcher(line);
				if (!match.matches()) continue;
				try {
					int code = Integer.parseInt(match.group(1));
					String name = match.group(2);
					codes.put(name, code);
					names.put(code, name);
				} catch (NumberFormatException ignored) {}
			}
		}
	}

	private static final class SystemTags {
		static final Tags tags = new Tags();
		static {
			File file = new File(android.os.Environment.getRootDirectory(), "etc/event-log-tags");
			try (Reader reader = new FileReader(file)) {
				tags.read(reader);
			} catch (IOException ignored) {
				// Unknown names and codes use the Android fallbacks when there is no system tag file.
			}
		}
	}

	public static String getTagName(int tag) {
		return SystemTags.tags.names.get(tag);
	}

	public static int getTagCode(String name) {
		Integer code = SystemTags.tags.codes.get(name);
		return code == null ? -1 : code;
	}
}
