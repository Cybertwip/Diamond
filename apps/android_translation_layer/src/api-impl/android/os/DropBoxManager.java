package android.os;

import android.app.ActivityThread;
import android.app.AppOpsManager;
import android.content.Context;
import android.content.pm.PackageManager;
import android.provider.Settings;
import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.util.ArrayDeque;
import java.util.Objects;
import java.io.ByteArrayInputStream;
import java.io.Closeable;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.zip.GZIPInputStream;

/**
 * AOSP DropBoxManager. ATL has no DropBoxManagerService: there is no stored entry to read, so
 * getNextEntry() returns null as documented for "no more entries".
 */
public class DropBoxManager {
	private static final String TAG = "DropBoxManager";

	public static final int IS_EMPTY = 1;
	public static final int IS_TEXT = 2;
	public static final int IS_GZIPPED = 4;
	private static final int HAS_BYTE_ARRAY = 8;

	public static final String ACTION_DROPBOX_ENTRY_ADDED = "android.intent.action.DROPBOX_ENTRY_ADDED";
	public static final String EXTRA_TAG = "tag";
	public static final String EXTRA_TIME = "time";
	public static final String EXTRA_DROPPED_COUNT = "android.os.extra.DROPPED_COUNT";

	/* AOSP DropBoxManager.Entry */
	public static class Entry implements Parcelable, Closeable {
		private final String mTag;
		private final long mTimeMillis;

		private final byte[] mData;
		private final ParcelFileDescriptor mFileDescriptor;
		private final int mFlags;

		public Entry(String tag, long millis) {
			if (tag == null)
				throw new NullPointerException("tag == null");

			mTag = tag;
			mTimeMillis = millis;
			mData = null;
			mFileDescriptor = null;
			mFlags = IS_EMPTY;
		}

		public Entry(String tag, long millis, String text) {
			if (tag == null)
				throw new NullPointerException("tag == null");
			if (text == null)
				throw new NullPointerException("text == null");

			mTag = tag;
			mTimeMillis = millis;
			mData = text.getBytes(StandardCharsets.UTF_8);
			mFileDescriptor = null;
			mFlags = IS_TEXT;
		}

		public Entry(String tag, long millis, byte[] data, int flags) {
			if (tag == null)
				throw new NullPointerException("tag == null");
			if (((flags & IS_EMPTY) != 0) != (data == null)) {
				throw new IllegalArgumentException("Bad flags: " + flags);
			}

			mTag = tag;
			mTimeMillis = millis;
			mData = data;
			mFileDescriptor = null;
			mFlags = flags;
		}

		public Entry(String tag, long millis, ParcelFileDescriptor data, int flags) {
			if (tag == null)
				throw new NullPointerException("tag == null");
			if (((flags & IS_EMPTY) != 0) != (data == null)) {
				throw new IllegalArgumentException("Bad flags: " + flags);
			}

			mTag = tag;
			mTimeMillis = millis;
			mData = null;
			mFileDescriptor = data;
			mFlags = flags;
		}

		public Entry(String tag, long millis, File data, int flags) throws IOException {
			if (tag == null)
				throw new NullPointerException("tag == null");
			if ((flags & IS_EMPTY) != 0)
				throw new IllegalArgumentException("Bad flags: " + flags);

			mTag = tag;
			mTimeMillis = millis;
			mData = null;
			mFileDescriptor = ParcelFileDescriptor.open(data, ParcelFileDescriptor.MODE_READ_ONLY);
			mFlags = flags;
		}

		public void close() {
			try {
				if (mFileDescriptor != null)
					mFileDescriptor.close();
			} catch (IOException e) {
			}
		}

		public String getTag() {
			return mTag;
		}

		public long getTimeMillis() {
			return mTimeMillis;
		}

		public int getFlags() {
			// getInputStream() decompresses.
			return mFlags & ~IS_GZIPPED;
		}

		public String getText(int maxBytes) {
			if ((mFlags & IS_TEXT) == 0)
				return null;
			if (mData != null && (mFlags & IS_GZIPPED) == 0)
				return new String(mData, 0, Math.min(maxBytes, mData.length), StandardCharsets.UTF_8);

			InputStream is = null;
			try {
				is = getInputStream();
				if (is == null)
					return null;
				byte[] buf = new byte[maxBytes];
				int readBytes = 0;
				int n = 0;
				while (n >= 0 && (readBytes += n) < maxBytes) {
					n = is.read(buf, readBytes, maxBytes - readBytes);
				}
				return new String(buf, 0, readBytes);
			} catch (IOException e) {
				return null;
			} finally {
				try {
					if (is != null)
						is.close();
				} catch (IOException e) {
				}
			}
		}

		public InputStream getInputStream() throws IOException {
			InputStream is;
			if (mData != null) {
				is = new ByteArrayInputStream(mData);
			} else if (mFileDescriptor != null) {
				is = new ParcelFileDescriptor.AutoCloseInputStream(mFileDescriptor);
			} else {
				return null;
			}
			return (mFlags & IS_GZIPPED) != 0 ? new GZIPInputStream(new BufferedInputStream(is)) : is;
		}

		public static final Parcelable.Creator<Entry> CREATOR = new Parcelable.Creator<Entry>() {
			public Entry[] newArray(int size) {
				return new Entry[size];
			}

			public Entry createFromParcel(Parcel in) {
				String tag = in.readString();
				long millis = in.readLong();
				int flags = in.readInt();
				if ((flags & HAS_BYTE_ARRAY) != 0) {
					return new Entry(tag, millis, in.createByteArray(), flags & ~HAS_BYTE_ARRAY);
				} else {
					ParcelFileDescriptor pfd = in.readFileDescriptor();
					return new Entry(tag, millis, pfd, flags);
				}
			}
		};

		public int describeContents() {
			return mFileDescriptor != null ? Parcelable.CONTENTS_FILE_DESCRIPTOR : 0;
		}

		public void writeToParcel(Parcel out, int flags) {
			out.writeString(mTag);
			out.writeLong(mTimeMillis);
			if (mFileDescriptor != null) {
				out.writeInt(mFlags & ~HAS_BYTE_ARRAY); // Clear bit just to be safe
				out.writeFileDescriptor(mFileDescriptor.getFileDescriptor());
			} else {
				out.writeInt(mFlags | HAS_BYTE_ARRAY);
				out.writeByteArray(mData);
			}
		}
	}

	// Bounded, process-local storage. Reading it is guarded even for entries the caller submitted.
	private static final int MAX_BYTES = 10 * 1024 * 1024;
	private static final int MAX_ENTRIES = 1000;
	private static final Store store = new Store();

	static final class Store {
		private final ArrayDeque<Entry> entries = new ArrayDeque<>();
		private int bytes;
		private long timestamp;

		synchronized void add(String tag, byte[] data, int flags) {
			int length = data == null ? 0 : data.length;
			while (entries.size() >= MAX_ENTRIES || bytes > MAX_BYTES - length) {
				Entry old = entries.removeFirst();
				if (old.mData != null) bytes -= old.mData.length;
			}
			timestamp = Math.max(System.currentTimeMillis(), timestamp + 1);
			entries.addLast(data == null ? new Entry(tag, timestamp)
			    : new Entry(tag, timestamp, data.clone(), flags));
			bytes += length;
		}

		synchronized Entry next(String tag, long after) {
			for (Entry entry : entries) {
				if (entry.mTimeMillis > after && (tag == null || tag.equals(entry.mTag))) {
					return new Entry(entry.mTag, entry.mTimeMillis,
					    entry.mData == null ? null : entry.mData.clone(), entry.mFlags);
				}
			}
			return null;
		}
	}

	public DropBoxManager() {}

	// Android 16 DropBoxManagerService checks PEEK_DROPBOX_DATA first, then the
	// target-specific read permission and the usage-stats AppOp.
	static boolean canRead(Context context) {
		if (context.checkSelfPermission("android.permission.PEEK_DROPBOX_DATA") == PackageManager.PERMISSION_GRANTED)
			return true;
		int target = context.getApplicationInfo().targetSdkVersion;
		String permission = target >= 35 ? "android.permission.READ_DROPBOX_DATA" : "android.permission.READ_LOGS";
		if (context.checkSelfPermission(permission) != PackageManager.PERMISSION_GRANTED)
			throw new SecurityException("Requires " + permission);
		AppOpsManager ops = context.getSystemService(AppOpsManager.class);
		int mode = ops == null ? AppOpsManager.MODE_DEFAULT : ops.noteOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS,
		    Process.myUid(), context.getOpPackageName(), context.getAttributionTag(), null);
		if (mode == AppOpsManager.MODE_DEFAULT) {
			if (context.checkSelfPermission("android.permission.PACKAGE_USAGE_STATS") != PackageManager.PERMISSION_GRANTED)
				throw new SecurityException("Requires android.permission.PACKAGE_USAGE_STATS");
			return true;
		}
		return mode == AppOpsManager.MODE_ALLOWED;
	}

	public Entry getNextEntry(String tag, long msec) {
		Context context = ActivityThread.currentApplication();
		try {
			return canRead(context) ? store.next(tag, msec) : null;
		} catch (SecurityException denied) {
			if (context.getApplicationInfo().targetSdkVersion >= 28) throw denied;
			return null;
		}
	}

	public void addText(String tag, String data) {
		addData(tag, data.getBytes(StandardCharsets.UTF_8), IS_TEXT);
	}

	private boolean accept(String tag, int flags) {
		Objects.requireNonNull(tag);
		if ((flags & IS_EMPTY) != 0) throw new IllegalArgumentException("Cannot add an empty entry");
		return isTagEnabled(tag);
	}

	public void addData(String tag, byte[] data, int flags) {
		Objects.requireNonNull(data, "data == null");
		if (accept(tag, flags)) store.add(tag, data.length > MAX_BYTES ? null : data, flags);
	}

	public void addFile(String tag, File file, int flags) throws IOException {
		try (InputStream input = new java.io.FileInputStream(Objects.requireNonNull(file))) {
			if (!accept(tag, flags)) return;
			ByteArrayOutputStream output = new ByteArrayOutputStream();
			byte[] buffer = new byte[8192];
			for (int n; (n = input.read(buffer)) != -1;) {
				if (output.size() + n > MAX_BYTES) {
					store.add(tag, null, flags);
					return;
				}
				output.write(buffer, 0, n);
			}
			store.add(tag, output.toByteArray(), flags);
		}
	}

	static boolean tagEnabled(String tag, String setting) {
		if ("data_app_wtf".equals(tag) || "system_app_wtf".equals(tag) || "system_server_wtf".equals(tag))
			return "enabled".equals(setting);
		return !"disabled".equals(setting);
	}

	public boolean isTagEnabled(String tag) {
		String value = Settings.Global.getString(ActivityThread.currentApplication().getContentResolver(), "dropbox:" + tag);
		return tagEnabled(tag, value);
	}
}
