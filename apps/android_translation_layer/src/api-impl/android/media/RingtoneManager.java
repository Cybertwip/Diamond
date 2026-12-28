package android.media;

import android.app.Activity;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.provider.Settings;
import android.provider.MediaStore;
import android.content.res.AssetFileDescriptor;
import java.io.FileNotFoundException;
import java.util.ArrayList;

/* ATLMediaContentProvider indexes ringtone, alarm and notification directories.
 * Use the same base URI and row ID for listing, lookup and playback. */
public class RingtoneManager {
	public static final int TYPE_RINGTONE = 1;
	public static final int TYPE_NOTIFICATION = 2;
	public static final int TYPE_ALARM = 4;
	public static final int TYPE_ALL = TYPE_RINGTONE | TYPE_NOTIFICATION | TYPE_ALARM;

	/* AOSP RingtoneManager: the ringtone picker action and its extras */
	public static final String ACTION_RINGTONE_PICKER = "android.intent.action.RINGTONE_PICKER";
	public static final String EXTRA_RINGTONE_SHOW_DEFAULT = "android.intent.extra.ringtone.SHOW_DEFAULT";
	public static final String EXTRA_RINGTONE_SHOW_SILENT = "android.intent.extra.ringtone.SHOW_SILENT";
	public static final String EXTRA_RINGTONE_EXISTING_URI = "android.intent.extra.ringtone.EXISTING_URI";
	public static final String EXTRA_RINGTONE_DEFAULT_URI = "android.intent.extra.ringtone.DEFAULT_URI";
	public static final String EXTRA_RINGTONE_TYPE = "android.intent.extra.ringtone.TYPE";
	public static final String EXTRA_RINGTONE_TITLE = "android.intent.extra.ringtone.TITLE";
	public static final String EXTRA_RINGTONE_AUDIO_ATTRIBUTES_FLAGS = "android.intent.extra.ringtone.AUDIO_ATTRIBUTES_FLAGS";
	public static final String EXTRA_RINGTONE_PICKED_URI = "android.intent.extra.ringtone.PICKED_URI";

	public static final int ID_COLUMN_INDEX = 0;
	public static final int TITLE_COLUMN_INDEX = 1;
	public static final int URI_COLUMN_INDEX = 2;

	/* AOSP INTERNAL_COLUMNS/MEDIA_COLUMNS */
	private static final String[] COLUMNS = {"_id", "title", "uri", "title_key"};
	private static final String[] PROJECTION = {"_id", "title", "title_key"};

	private final Context mContext;
	private int mType = TYPE_RINGTONE;
	private Cursor mCursor;
	private boolean mStopPreviousRingtone = true;
	private Ringtone mPreviousRingtone;

	public RingtoneManager(Activity activity) {
		this((Context)activity);
	}

	public RingtoneManager(Context context) {
		mContext = context;
	}

	/* AOSP setType(): only before the ringtones are queried */
	public void setType(int type) {
		if (mCursor != null)
			throw new IllegalStateException("Setting filter columns should be done before querying for ringtones.");
		mType = type;
	}

	/* AOSP inferStreamType() */
	public int inferStreamType() {
		switch (mType) {
			case TYPE_ALARM:
				return /*AudioManager.STREAM_ALARM*/ 4;
			case TYPE_NOTIFICATION:
				return /*AudioManager.STREAM_NOTIFICATION*/ 5;
			default:
				return /*AudioManager.STREAM_RING*/ 2;
		}
	}

	public void setStopPreviousRingtone(boolean stopPreviousRingtone) {
		mStopPreviousRingtone = stopPreviousRingtone;
	}

	public boolean getStopPreviousRingtone() {
		return mStopPreviousRingtone;
	}

	public void stopPreviousRingtone() {
		if (mPreviousRingtone != null)
			mPreviousRingtone.stop();
	}

	private void addRows(ArrayList<Object[]> rows, Uri collection, String selection) {
		try (Cursor cursor = mContext.getContentResolver().query(collection, PROJECTION, selection, null, "title_key")) {
			if (cursor == null) return;
			while (cursor.moveToNext()) {
				rows.add(new Object[]{cursor.getLong(0), cursor.getString(1), collection.toString(), cursor.getString(2)});
			}
		} catch (SecurityException denied) {
			// The other collection may still be accessible.
		}
	}

	public Cursor getCursor() {
		if (mCursor != null && !mCursor.isClosed()) return mCursor;
		ArrayList<String> filters = new ArrayList<>();
		if ((mType & TYPE_RINGTONE) != 0) filters.add("is_ringtone=1");
		if ((mType & TYPE_NOTIFICATION) != 0) filters.add("is_notification=1");
		if ((mType & TYPE_ALARM) != 0) filters.add("is_alarm=1");
		ArrayList<Object[]> rows = new ArrayList<>();
		if (!filters.isEmpty()) {
			String selection = "(" + String.join(" OR ", filters) + ")";
			addRows(rows, MediaStore.Audio.Media.INTERNAL_CONTENT_URI, selection);
			addRows(rows, MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, selection);
			rows.sort((a, b) -> String.valueOf(a[3]).compareToIgnoreCase(String.valueOf(b[3])));
		}
		MatrixCursor cursor = new MatrixCursor(COLUMNS, rows.size());
		for (Object[] row : rows) cursor.addRow(row);
		return mCursor = cursor;
	}

	public Ringtone getRingtone(int position) {
		if (mStopPreviousRingtone && mPreviousRingtone != null)
			mPreviousRingtone.stop();
		mPreviousRingtone = getRingtone(mContext, getRingtoneUri(position), inferStreamType());
		return mPreviousRingtone;
	}

	/* AOSP getRingtoneUri(): null when the cursor has no such row */
	public Uri getRingtoneUri(int position) {
		if (!getCursor().moveToPosition(position))
			return null;
		return Uri.parse(mCursor.getString(URI_COLUMN_INDEX) + "/" + mCursor.getLong(ID_COLUMN_INDEX));
	}

	/* AOSP getRingtonePosition(): -1 for a URI not in the list */
	public int getRingtonePosition(Uri ringtoneUri) {
		if (ringtoneUri == null)
			return -1;
		Cursor cursor = getCursor();
		cursor.moveToPosition(-1);
		while (cursor.moveToNext()) {
			if (ringtoneUri.equals(Uri.parse(cursor.getString(URI_COLUMN_INDEX) + "/" + cursor.getLong(ID_COLUMN_INDEX))))
				return cursor.getPosition();
		}
		return -1;
	}

	public static Ringtone getRingtone(Context context, Uri uri) {
		return getRingtone(context, uri, -1);
	}

	private static Ringtone getRingtone(Context context, Uri uri, int streamType) {
		if (uri == null) return null;
		Ringtone r = new Ringtone(context, true);
		if (streamType >= 0)
			r.setStreamType(streamType);
		r.setUri(uri);
		return r.createLocalMediaPlayer() ? r : null;
	}

	/* AOSP getDefaultUri(): the symbolic Settings.System.DEFAULT_*_URI of the type, null for another type */
	public static Uri getDefaultUri(int type) {
		if ((type & TYPE_RINGTONE) != 0)
			return Uri.parse("content://settings/system/ringtone");
		else if ((type & TYPE_NOTIFICATION) != 0)
			return Uri.parse("content://settings/system/notification_sound");
		else if ((type & TYPE_ALARM) != 0)
			return Uri.parse("content://settings/system/alarm_alert");
		return null;
	}

	/* AOSP getDefaultType(): the type of a Settings.System default URI, -1 otherwise */
	public static int getDefaultType(Uri defaultRingtoneUri) {
		if (defaultRingtoneUri == null)
			return -1;
		String s = defaultRingtoneUri.toString();
		if (s.equals("content://settings/system/ringtone"))
			return TYPE_RINGTONE;
		if (s.equals("content://settings/system/notification_sound"))
			return TYPE_NOTIFICATION;
		if (s.equals("content://settings/system/alarm_alert"))
			return TYPE_ALARM;
		return -1;
	}

	/* AOSP isDefault(): getDefaultType() != -1 */
	public static boolean isDefault(Uri ringtoneUri) {
		return getDefaultType(ringtoneUri) != -1;
	}

	/* AOSP getSettingForType() */
	private static String getSettingForType(int type) {
		if ((type & TYPE_RINGTONE) != 0)
			return "ringtone";
		else if ((type & TYPE_NOTIFICATION) != 0)
			return "notification_sound";
		else if ((type & TYPE_ALARM) != 0)
			return "alarm_alert";
		return null;
	}

	/* AOSP getActualDefaultRingtoneUri(): the Settings.System value of the type, null when unset */
	public static Uri getActualDefaultRingtoneUri(Context context, int type) {
		String setting = getSettingForType(type);
		if (setting == null)
			return null;
		String uriString = Settings.System.getString(context.getContentResolver(), setting);
		return uriString != null ? Uri.parse(uriString) : null;
	}

	public static void setActualDefaultRingtoneUri(Context context, int type, Uri uri) {
		String setting = getSettingForType(type);
		if (setting == null) return;
		if (uri != null) {
			String mime = context.getContentResolver().getType(uri);
			if (mime == null || !(mime.startsWith("audio/") || mime.startsWith("video/")
			    || mime.equals("application/ogg") || mime.equals("application/x-flac") || mime.equals("application/mp4")))
				return;
		}
		// Preserve Settings' WRITE_SETTINGS gate, including when choosing silence.
		Settings.System.putString(context.getContentResolver(), setting, uri == null ? null : uri.toString());
	}

	@Deprecated public boolean getIncludeDrm() { return false; }
	@Deprecated public void setIncludeDrm(boolean include) {
		if (include) android.util.Log.w("RingtoneManager", "setIncludeDrm no longer supported");
	}

	public static Uri getValidRingtoneUri(Context context) {
		for (Uri uri : new Uri[]{MediaStore.Audio.Media.INTERNAL_CONTENT_URI, MediaStore.Audio.Media.EXTERNAL_CONTENT_URI}) {
			try (Cursor cursor = context.getContentResolver().query(uri, new String[]{"_id"}, "is_ringtone=1", null, "title_key")) {
				if (cursor != null && cursor.moveToFirst())
					return android.content.ContentUris.withAppendedId(uri, cursor.getLong(0));
			} catch (SecurityException denied) {
				// One volume may still be accessible.
			}
		}
		return null;
	}

	public boolean hasHapticChannels(int position) {
		Uri uri = getRingtoneUri(position);
		return uri != null && hasHapticChannels(mContext, uri);
	}

	public static boolean hasHapticChannels(Context context, Uri uri) {
		java.util.Objects.requireNonNull(uri);
		MediaExtractor extractor = new MediaExtractor();
		try {
			extractor.setDataSource(context, uri, null);
			for (int i = 0; i < extractor.getTrackCount(); i++)
				if (extractor.getTrackFormat(i).getInteger(MediaFormat.KEY_HAPTIC_CHANNEL_COUNT, 0) > 0)
					return true;
			return false;
		} catch (java.io.IOException | SecurityException | IllegalArgumentException unavailable) {
			return false;
		} finally {
			extractor.release();
		}
	}

	@Deprecated public static boolean hasHapticChannels(Uri uri) {
		return hasHapticChannels(android.app.ActivityThread.currentApplication(), uri);
	}

	public static AssetFileDescriptor openDefaultRingtoneUri(Context context, Uri uri) throws FileNotFoundException {
		int type = getDefaultType(uri);
		if (type == -1) return null;
		Uri cache = Settings.System.getUriFor(getSettingForType(type) + "_cache");
		AssetFileDescriptor cached;
		try {
			cached = context.getContentResolver().openAssetFileDescriptor(cache, "r");
			if (cached != null) return cached;
		} catch (FileNotFoundException missing) {
			// A desktop install may have a media provider but no settings cache provider.
		}
		Uri actual = getActualDefaultRingtoneUri(context, type);
		return actual == null || isDefault(actual) ? null : context.getContentResolver().openAssetFileDescriptor(actual, "r");
	}
}
