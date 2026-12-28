package android.provider;

import android.Manifest;
import android.app.AppOpsManager;
import android.content.ContentResolver;
import android.content.Context;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Process;
import android.util.AndroidException;
import android.util.Slog;

public class Settings {
	public static class NameValueTable implements BaseColumns {}

	public static final class Secure extends NameValueTable {

		public static final String LONG_PRESS_TIMEOUT = "long_press_timeout";
		public static final String MULTI_PRESS_TIMEOUT = "multi_press_timeout";
		public static final String KEY_REPEAT_TIMEOUT_MS = "key_repeat_timeout";
		public static final String KEY_REPEAT_DELAY_MS = "key_repeat_delay";
		public static final String SHOW_IME_WITH_HARD_KEYBOARD = "show_ime_with_hard_keyboard";
		public static final String ACCESSIBILITY_INTERACTIVE_UI_TIMEOUT_MS = "accessibility_interactive_ui_timeout_ms";
		public static final String ACCESSIBILITY_NON_INTERACTIVE_UI_TIMEOUT_MS = "accessibility_non_interactive_ui_timeout_ms";
		public static final String ODI_CAPTIONS_ENABLED = "odi_captions_enabled";
		public static final String ODI_CAPTIONS_VOLUME_UI_ENABLED = "odi_captions_volume_ui_enabled";
		public static final String ACCESSIBILITY_CAPTIONING_ENABLED = "accessibility_captioning_enabled";
		public static final String ACCESSIBILITY_CAPTIONING_LOCALE = "accessibility_captioning_locale";
		public static final String ACCESSIBILITY_CAPTIONING_PRESET = "accessibility_captioning_preset";
		public static final String ACCESSIBILITY_CAPTIONING_FONT_SCALE = "accessibility_captioning_font_scale";
		public static final String ACCESSIBILITY_CAPTIONING_FOREGROUND_COLOR = "accessibility_captioning_foreground_color";
		public static final String ACCESSIBILITY_CAPTIONING_BACKGROUND_COLOR = "accessibility_captioning_background_color";
		public static final String ACCESSIBILITY_CAPTIONING_EDGE_TYPE = "accessibility_captioning_edge_type";
		public static final String ACCESSIBILITY_CAPTIONING_EDGE_COLOR = "accessibility_captioning_edge_color";
		public static final String ACCESSIBILITY_CAPTIONING_WINDOW_COLOR = "accessibility_captioning_window_color";
		public static final String ACCESSIBILITY_CAPTIONING_TYPEFACE = "accessibility_captioning_typeface";

		/* AOSP putInt() -> putString(): the write needs android.permission.WRITE_SECURE_SETTINGS, which an app does not hold here (ATL has no
		 * settings provider to write to): SecurityException as for an app without it. The message text is not from
		 * the SettingsProvider source (not available). */
		public static boolean putInt(ContentResolver cr, String key, int value) {
			return putString(cr, key, Integer.toString(value));
		}

		public static boolean putString(ContentResolver cr, String key, String value) {
			throw new SecurityException("Permission denial: writing to settings requires " + "android.permission.WRITE_SECURE_SETTINGS");
		}
		public static final Uri CONTENT_URI = Uri.parse("content://settings/secure");

		public static Uri getUriFor(String name) {
			return Uri.withAppendedPath(CONTENT_URI, name);
		}

		// ATL has no settings provider. A launcher can pass UI preferences as
		// -Datl.settings.secure.<android key>=<value>. Never interpret these as permissions.
		public static String getString(ContentResolver cr, String key) {
			switch (key) {
				case "android_id":
					return "_totally_an_androidID";
				case "advertising_id":
					return "";
				case "limit_ad_tracking":
				case "user_setup_complete":
					return "1";
				case "tv_input_hidden_inputs":
				case "tv_input_custom_labels":
				case LONG_PRESS_TIMEOUT:
				case MULTI_PRESS_TIMEOUT:
				case KEY_REPEAT_TIMEOUT_MS:
				case KEY_REPEAT_DELAY_MS:
				case SHOW_IME_WITH_HARD_KEYBOARD:
				case ACCESSIBILITY_INTERACTIVE_UI_TIMEOUT_MS:
				case ACCESSIBILITY_NON_INTERACTIVE_UI_TIMEOUT_MS:
				case ODI_CAPTIONS_ENABLED:
				case ODI_CAPTIONS_VOLUME_UI_ENABLED:
				case ACCESSIBILITY_CAPTIONING_ENABLED:
				case ACCESSIBILITY_CAPTIONING_LOCALE:
				case ACCESSIBILITY_CAPTIONING_PRESET:
				case ACCESSIBILITY_CAPTIONING_FONT_SCALE:
				case ACCESSIBILITY_CAPTIONING_FOREGROUND_COLOR:
				case ACCESSIBILITY_CAPTIONING_BACKGROUND_COLOR:
				case ACCESSIBILITY_CAPTIONING_EDGE_TYPE:
				case ACCESSIBILITY_CAPTIONING_EDGE_COLOR:
				case ACCESSIBILITY_CAPTIONING_WINDOW_COLOR:
				case ACCESSIBILITY_CAPTIONING_TYPEFACE:
					return java.lang.System.getProperty("atl.settings.secure." + key);
				default:
					return null;
			}
		}

		protected static Integer getIntOrNull(ContentResolver cr, String key) {
			String value = getString(cr, key);
			if (value == null)
				return null;
			try {
				return Integer.valueOf(value);
			} catch (NumberFormatException ignored) {
				return null;
			}
		}

		public static int getInt(ContentResolver cr, String key) throws SettingNotFoundException {
			Integer value = getIntOrNull(cr, key);
			if (value == null)
				throw new SettingNotFoundException(key);
			return value;
		}

		public static int getInt(ContentResolver cr, String key, int def) {
			Integer value = getIntOrNull(cr, key);
			return value != null ? value : def;
		}

		public static long getLong(ContentResolver cr, String key) throws SettingNotFoundException {
			String value = getString(cr, key);
			if (value != null) {
				try {
					return Long.parseLong(value);
				} catch (NumberFormatException ignored) {}
			}
			throw new SettingNotFoundException(key);
		}

		public static long getLong(ContentResolver cr, String key, long def) {
			String value = getString(cr, key);
			if (value != null) {
				try {
					return Long.parseLong(value);
				} catch (NumberFormatException ignored) {}
			}
			return def;
		}

		protected static Float getFloatOrNull(ContentResolver cr, String key) {
			String value = getString(cr, key);
			if (value == null)
				return null;
			try {
				return Float.valueOf(value);
			} catch (NumberFormatException ignored) {
				return null;
			}
		}

		public static float getFloat(ContentResolver cr, String key) throws SettingNotFoundException {
			Float value = getFloatOrNull(cr, key);
			if (value == null)
				throw new SettingNotFoundException(key);
			return value;
		}

		public static float getFloat(ContentResolver cr, String key, float def) {
			Float value = getFloatOrNull(cr, key);
			return value != null ? value : def;
		}
	}

	public static final class System extends NameValueTable {

		/* AOSP getLong(): the value as long, SettingNotFoundException when the setting does not exist */
		public static long getLong(ContentResolver cr, String key) throws SettingNotFoundException {
			Integer output = getIntOrNull(cr, key);
			if (output == null)
				throw new SettingNotFoundException(key);
			return output.longValue();
		}

		public static long getLong(ContentResolver cr, String key, long def) {
			Integer output = getIntOrNull(cr, key);
			return output != null ? output.longValue() : def;
		}

		/* AOSP putInt() -> putString(): the write needs android.permission.WRITE_SETTINGS, which an app does not hold here (ATL has no
		 * settings provider to write to): SecurityException as for an app without it. The message text is not from
		 * the SettingsProvider source (not available). */
		public static boolean putInt(ContentResolver cr, String key, int value) {
			return putString(cr, key, Integer.toString(value));
		}

		public static boolean putString(ContentResolver cr, String key, String value) {
			throw new SecurityException("Permission denial: writing to settings requires " + "android.permission.WRITE_SETTINGS");
		}
		public static String getString(ContentResolver cr, String key) {
			if ("font_scale".equals(key))
				return String.valueOf(getFloatOrNull(cr, key));
			Integer value = getIntOrNull(cr, key);
			return value == null ? null : value.toString();
		}

		private final static String TAG = "Settings$System";

		public static boolean canWrite(Context context) {
			return allowed(context, AppOpsManager.OPSTR_WRITE_SETTINGS, Manifest.permission.WRITE_SETTINGS);
		}
		public static final Uri CONTENT_URI = Uri.parse("content://settings/system");

		public static final Uri DEFAULT_NOTIFICATION_URI = getUriFor("notification_sound");

		public static final Uri DEFAULT_RINGTONE_URI = getUriFor("ringtone");
		public static final String ALARM_ALERT = "alarm_alert";
		public static final Uri DEFAULT_ALARM_ALERT_URI = getUriFor(ALARM_ALERT);

		public static Uri getUriFor(String name) {
			return Uri.withAppendedPath(CONTENT_URI, name);
		}

		protected static Integer getIntOrNull(ContentResolver cr, String key) {
			switch (key) {
				case "accelerometer_rotation":
					return 0; // degrees? no clue
				case "always_finish_activities":
					return 0; // we certainly don't aggressively kill activities :P
				default:
					Slog.w(TAG, "!!!! getInt: unknown key: >" + key + "<");
					return null;
			}
		}

		public static int getInt(ContentResolver content_resolver, String key) {
			Integer output = getIntOrNull(content_resolver, key);
			if (output != null) {
				return output.intValue();
			} else {
				return -1; // NOTE: should actually throw a Settings$SettingNotFoundException
			}
		}

		public static int getInt(ContentResolver content_resolver, String key, int def) {
			Integer output = getIntOrNull(content_resolver, key);
			if (output != null) {
				return output.intValue();
			} else {
				return def;
			}
		}

		protected static Float getFloatOrNull(ContentResolver cr, String key) {
			switch (key) {
				case "font_scale":
					return 1f;
				default:
					Slog.w(TAG, "!!!! getFloat: unknown key: >" + key + "<");
					return null;
			}
		}

		public static float getFloat(ContentResolver cr, String key) {
			Float output = getFloatOrNull(cr, key);
			if (output != null) {
				return output.floatValue();
			} else {
				return 0.0f; // NOTE: should actually throw a Settings$SettingNotFoundException
			}
		}

		public static float getFloat(ContentResolver cr, String key, float def) {
			Float output = getFloatOrNull(cr, key);
			if (output != null) {
				return output.floatValue();
			} else {
				return def;
			}
		}
	}

	public static final class Global extends NameValueTable {
		public static final String DEVICE_DEMO_MODE = "device_demo_mode";

		/* AOSP getLong(): the value as long, SettingNotFoundException when the setting does not exist */
		public static long getLong(ContentResolver cr, String key) throws SettingNotFoundException {
			Integer output = getIntOrNull(cr, key);
			if (output == null)
				throw new SettingNotFoundException(key);
			return output.longValue();
		}

		public static long getLong(ContentResolver cr, String key, long def) {
			Integer output = getIntOrNull(cr, key);
			return output != null ? output.longValue() : def;
		}

		/* AOSP putInt() -> putString(): the write needs android.permission.WRITE_SECURE_SETTINGS, which an app does not hold here (ATL has no
		 * settings provider to write to): SecurityException as for an app without it. The message text is not from
		 * the SettingsProvider source (not available). */
		public static boolean putInt(ContentResolver cr, String key, int value) {
			return putString(cr, key, Integer.toString(value));
		}

		public static boolean putString(ContentResolver cr, String key, String value) {
			throw new SecurityException("Permission denial: writing to settings requires " + "android.permission.WRITE_SECURE_SETTINGS");
		}
		private final static String TAG = "Settings$Global";
		public static final Uri CONTENT_URI = Uri.parse("content://settings/global");
		public static final String ADB_WIFI_ENABLED = "adb_wifi_enabled";

		public static Uri getUriFor(String name) {
			return Uri.withAppendedPath(CONTENT_URI, name);
		}

		public static String getString(ContentResolver cr, String key) {
			switch (key) {
				default:
					Slog.w(TAG, "!!!! getString: unknown key: >" + key + "<");
					return "STRING_FROM_SETTINGS_GLOBAL_WITH_KEY_" + key;
			}
		}

		protected static Integer getIntOrNull(ContentResolver content_resolver, String key) {
			switch (key) {
				case DEVICE_DEMO_MODE:
					return android.os.SystemProperties.getInt("ro.boot.retaildemo", 0);
				default:
					Slog.w(TAG, "!!!! getInt: unknown key: >" + key + "<");
					return null;
			}
		}

		public static int getInt(ContentResolver content_resolver, String key) {
			Integer output = getIntOrNull(content_resolver, key);
			if (output != null) {
				return output.intValue();
			} else {
				return -1; // NOTE: should actually throw a Settings$SettingNotFoundException
			}
		}

		public static int getInt(ContentResolver content_resolver, String key, int def) {
			Integer output = getIntOrNull(content_resolver, key);
			if (output != null) {
				return output.intValue();
			} else {
				return def;
			}
		}

		protected static Float getFloatOrNull(ContentResolver cr, String key) {
			switch (key) {
				case "animator_duration_scale":
					return 1.f;
				default:
					Slog.w(TAG, "!!!! getFloat: unknown key: >" + key + "<");
					return null;
			}
		}

		public static float getFloat(ContentResolver cr, String key) {
			Float output = getFloatOrNull(cr, key);
			if (output != null) {
				return output.floatValue();
			} else {
				return 0.0f; // NOTE: should actually throw a Settings$SettingNotFoundException
			}
		}

		public static float getFloat(ContentResolver cr, String key, float def) {
			Float output = getFloatOrNull(cr, key);
			if (output != null) {
				return output.floatValue();
			} else {
				return def;
			}
		}
	}

	public static class SettingNotFoundException extends AndroidException {
		public SettingNotFoundException() {}

		public SettingNotFoundException(String msg) {
			super(msg);
		}
	}

	private static boolean allowed(Context context, String op, String permission) {
		String pkg = context.getOpPackageName();
		if (pkg == null)
			return false;
		AppOpsManager ops = (AppOpsManager) context.getSystemService(Context.APP_OPS_SERVICE);
		if (ops == null)
			return false;
		int mode = ops.checkOpNoThrow(op, Process.myUid(), pkg);
		return mode == AppOpsManager.MODE_ALLOWED || (mode == AppOpsManager.MODE_DEFAULT
				&& context.checkCallingOrSelfPermission(permission) == PackageManager.PERMISSION_GRANTED);
	}

	public static boolean canDrawOverlays(Context context) {
		return allowed(context, AppOpsManager.OPSTR_SYSTEM_ALERT_WINDOW, Manifest.permission.SYSTEM_ALERT_WINDOW)
				|| context.checkSelfPermission("android.permission.SYSTEM_APPLICATION_OVERLAY")
						== PackageManager.PERMISSION_GRANTED;
	}

	/* AOSP Settings.ACTION_APPLICATION_DETAILS_SETTINGS */
	public static final String ACTION_APPLICATION_DETAILS_SETTINGS = "android.settings.APPLICATION_DETAILS_SETTINGS";
}
