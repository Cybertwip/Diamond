/*
 * Copyright (C) 2010 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.app;

import android.content.SharedPreferences;
import android.system.ErrnoException;
// import android.os.FileUtils;
import android.os.Handler;
import android.os.Looper;
import android.system.Os;
import android.system.StructStat;
import android.util.Log;
import android.util.Slog;
// import com.google.android.collect.Maps;
import com.android.internal.util.XmlUtils;
import dalvik.system.BlockGuard;
import java.io.BufferedInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.WeakHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import libcore.io.IoUtils;
import org.xmlpull.v1.XmlPullParserException;

public final class SharedPreferencesImpl implements SharedPreferences {
	private static final String TAG = "SharedPreferencesImpl";
	private static final boolean DEBUG = false;

	// Lock ordering rules:
	//  - acquire SharedPreferencesImpl.this before EditorImpl.this

	private final File mFile;
	private final File mBackupFile;
	private final int mMode;

	private Map<String, Object> mMap;    // guarded by 'this'
	private int mDiskWritesInFlight = 0; // guarded by 'this'
	private boolean mLoaded = false;     // guarded by 'this'
	private long mStatTimestamp;         // guarded by 'this'
	private long mStatSize;              // guarded by 'this'

	private final boolean notifyOnClear;
	// Publish a barrier after scheduling each edit. Activity stop waits only
	// for work that was already queued, even if another thread keeps editing.
	private static final ExecutorService writer = Executors.newSingleThreadExecutor(task -> {
		Thread thread = new Thread(task, "SharedPreferences-write");
		thread.setDaemon(true);
		return thread;
	});
	private static volatile CountDownLatch lastWrite;

	static void awaitPendingWrites() {
		CountDownLatch pending = lastWrite;
		if (pending == null) return;
		boolean interrupted = false;
		for (;;) {
			try {
				pending.await();
				break;
			} catch (InterruptedException e) {
				interrupted = true;
			}
		}
		if (interrupted) Thread.currentThread().interrupt();
	}

	private static final Object mContent = new Object();
	private final WeakHashMap<OnSharedPreferenceChangeListener, Object> mListeners =
	    new WeakHashMap<OnSharedPreferenceChangeListener, Object>();

	public SharedPreferencesImpl(File file, int mode) {
		this(file, mode, android.graphics.Compatibility.getTargetSdkVersion());
	}

	SharedPreferencesImpl(File file, int mode, int targetSdk) {
		notifyOnClear = targetSdk >= 30;
		mFile = file;
		mBackupFile = makeBackupFile(file);
		mMode = mode;
		mLoaded = false;
		mMap = null;
		startLoadFromDisk();
	}

	private void startLoadFromDisk() {
		synchronized (this) {
			mLoaded = false;
		}
		new Thread("SharedPreferencesImpl-load") {
			public void run() {
				synchronized (SharedPreferencesImpl.this) {
					loadFromDiskLocked();
				}
			}
		}.start();
	}

	private void loadFromDiskLocked() {
		if (mLoaded) {
			return;
		}
		if (mBackupFile.exists()) {
			mFile.delete();
			mBackupFile.renameTo(mFile);
		}
		// Debugging
		if (mFile.exists() && !mFile.canRead()) {
			Slog.w(TAG, "Attempt to read preferences file " + mFile + " without permission");
		}
		Map map = null;
		StructStat stat = null;
		try {
			stat = Os.stat(mFile.getPath());
			if (mFile.canRead()) {
				BufferedInputStream str = null;
				try {
					str = new BufferedInputStream(
					    new FileInputStream(mFile), 16 * 1024);
					map = XmlUtils.readMapXml(str);
				} catch (XmlPullParserException e) {
					Slog.w(TAG, "getSharedPreferences", e);
				} catch (FileNotFoundException e) {
					Slog.w(TAG, "getSharedPreferences", e);
				} catch (IOException e) {
					Slog.w(TAG, "getSharedPreferences", e);
				} finally {
					IoUtils.closeQuietly(str);
				}
			}
		} catch (ErrnoException e) {
		}
		mLoaded = true;
		if (map != null) {
			mMap = map;
			mStatTimestamp = stat.st_mtime;
			mStatSize = stat.st_size;
		} else {
			mMap = new HashMap<String, Object>();
		}
		notifyAll();
	}

	private static File makeBackupFile(File prefsFile) {
		return new File(prefsFile.getPath() + ".bak");
	}

	void startReloadIfChangedUnexpectedly() {
		synchronized (this) {
			// TODO: wait for any pending writes to disk?
			if (!hasFileChangedUnexpectedly()) {
				return;
			}
			startLoadFromDisk();
		}
	}

	// Has the file changed out from under us?  i.e. writes that
	// we didn't instigate.
	private boolean hasFileChangedUnexpectedly() {
		synchronized (this) {
			if (mDiskWritesInFlight > 0) {
				// If we know we caused it, it's not unexpected.
				if (DEBUG)
					Slog.d(TAG, "disk write in flight, not unexpected.");
				return false;
			}
		}
		final StructStat stat;
		try {
			/*
			 * Metadata operations don't usually count as a block guard
			 * violation, but we explicitly want this one.
			 */
			BlockGuard.getThreadPolicy().onReadFromDisk();
			stat = Os.stat(mFile.getPath());
		} catch (ErrnoException e) {
			return true;
		}
		synchronized (this) {
			return mStatTimestamp != stat.st_mtime || mStatSize != stat.st_size;
		}
	}

	public void registerOnSharedPreferenceChangeListener(OnSharedPreferenceChangeListener listener) {
		synchronized (this) {
			mListeners.put(listener, mContent);
		}
	}

	public void unregisterOnSharedPreferenceChangeListener(OnSharedPreferenceChangeListener listener) {
		synchronized (this) {
			mListeners.remove(listener);
		}
	}

	private void awaitLoadedLocked() {
		if (!mLoaded) {
			// Raise an explicit StrictMode onReadFromDisk for this
			// thread, since the real read will be in a different
			// thread and otherwise ignored by StrictMode.
			BlockGuard.getThreadPolicy().onReadFromDisk();
		}
		while (!mLoaded) {
			try {
				wait();
			} catch (InterruptedException unused) {
			}
		}
	}

	public Map<String, ?> getAll() {
		if (Log.isLoggable(TAG, Log.VERBOSE))
			Slog.v(TAG, "\n\n...> getAll()\n\n");
		synchronized (this) {
			awaitLoadedLocked();
			// noinspection unchecked
			return new HashMap<String, Object>(mMap);
		}
	}

	public String getString(String key, String defValue) {
		synchronized (this) {
			awaitLoadedLocked();
			String v = (String)mMap.get(key);
			return v != null ? v : defValue;
		}
	}

	public Set<String> getStringSet(String key, Set<String> defValues) {
		synchronized (this) {
			awaitLoadedLocked();
			Set<String> v = (Set<String>)mMap.get(key);
			return v != null ? v : defValues;
		}
	}

	public int getInt(String key, int defValue) {
		synchronized (this) {
			awaitLoadedLocked();
			Integer v = (Integer)mMap.get(key);
			return v != null ? v : defValue;
		}
	}
	public long getLong(String key, long defValue) {
		synchronized (this) {
			awaitLoadedLocked();
			Long v = (Long)mMap.get(key);
			return v != null ? v : defValue;
		}
	}
	public float getFloat(String key, float defValue) {
		synchronized (this) {
			awaitLoadedLocked();
			Float v = (Float)mMap.get(key);
			return v != null ? v : defValue;
		}
	}
	public boolean getBoolean(String key, boolean defValue) {
		synchronized (this) {
			if (Log.isLoggable(TAG, Log.VERBOSE))
				Slog.v(TAG, "android.app.SharedPreferencesImpl.getBoolean(" + key + ", " + defValue + ")");
			awaitLoadedLocked();
			Boolean v = (Boolean)mMap.get(key);
			return v != null ? v : defValue;
		}
	}

	public boolean contains(String key) {
		synchronized (this) {
			awaitLoadedLocked();
			return mMap.containsKey(key);
		}
	}

	public Editor edit() {
		// TODO: remove the need to call awaitLoadedLocked() when
		// requesting an editor.  will require some work on the
		// Editor, but then we should be able to do:
		//
		//      context.getSharedPreferences(..).edit().putString(..).apply()
		//
		// ... all without blocking.
		synchronized (this) {
			awaitLoadedLocked();
		}

		return new EditorImpl();
	}

	// Return value from EditorImpl#commitToMemory()
	private static class MemoryCommitResult {
		public boolean cleared;
		public boolean changesMade;                             // any keys different?
		public List<String> keysModified;                       // may be null
		public Set<OnSharedPreferenceChangeListener> listeners; // may be null
		public Map<?, ?> mapToWriteToDisk;
		public final CountDownLatch writtenToDiskLatch = new CountDownLatch(1);
		public volatile boolean writeToDiskResult = false;

		public void setDiskWriteResult(boolean result) {
			writeToDiskResult = result;
			writtenToDiskLatch.countDown();
		}
	}

	public final class EditorImpl implements Editor {
		private final Map<String, Object> mModified = new HashMap<>();
		private boolean mClear = false;

		public Editor putString(String key, String value) {
			synchronized (this) {
				mModified.put(key, value);
				return this;
			}
		}
		public Editor putStringSet(String key, Set<String> values) {
			synchronized (this) {
				mModified.put(key,
				              (values == null) ? null : new HashSet<String>(values));
				return this;
			}
		}
		public Editor putInt(String key, int value) {
			synchronized (this) {
				mModified.put(key, value);
				return this;
			}
		}
		public Editor putLong(String key, long value) {
			synchronized (this) {
				mModified.put(key, value);
				return this;
			}
		}
		public Editor putFloat(String key, float value) {
			synchronized (this) {
				mModified.put(key, value);
				return this;
			}
		}
		public Editor putBoolean(String key, boolean value) {
			synchronized (this) {
				mModified.put(key, value);
				return this;
			}
		}

		public Editor remove(String key) {
			synchronized (this) {
				mModified.put(key, this);
				return this;
			}
		}

		public Editor clear() {
			synchronized (this) {
				mClear = true;
				return this;
			}
		}

		public void apply() {
			notifyListeners(commitToMemory());
		}

		private MemoryCommitResult commitToMemory() {
			MemoryCommitResult mcr = new MemoryCommitResult();
			synchronized (SharedPreferencesImpl.this) {
				// We optimistically don't make a deep copy until
				// a memory commit comes in when we're already
				// writing to disk.
				if (mDiskWritesInFlight > 0) {
					// We can't modify our mMap as a currently
					// in-flight write owns it.  Clone it before
					// modifying it.
					// noinspection unchecked
					mMap = new HashMap<String, Object>(mMap);
				}
				mcr.mapToWriteToDisk = mMap;
				mDiskWritesInFlight++;

				boolean hasListeners = mListeners.size() > 0;
				if (hasListeners) {
					mcr.keysModified = new ArrayList<String>();
					mcr.listeners =
					    new HashSet<OnSharedPreferenceChangeListener>(mListeners.keySet());
				}

				synchronized (this) {
					if (mClear) {
						mcr.cleared = notifyOnClear;
						if (!mMap.isEmpty()) {
							mcr.changesMade = true;
							mMap.clear();
						}
						mClear = false;
					}

					for (Map.Entry<String, Object> e : mModified.entrySet()) {
						String k = e.getKey();
						Object v = e.getValue();
						if (v == this || v == null) {
							if (!mMap.containsKey(k)) {
								continue;
							}
							mMap.remove(k);
						} else {
							if (mMap.containsKey(k)) {
								Object existingValue = mMap.get(k);
								if (existingValue != null && existingValue.equals(v)) {
									continue;
								}
							}
							mMap.put(k, v);
						}

						mcr.changesMade = true;
						if (hasListeners) {
							mcr.keysModified.add(k);
						}
					}

					mModified.clear();
				}
				// Enqueue under the memory lock so two racing edits cannot
				// persist in the opposite order to their in-memory updates.
				enqueueDiskWrite(mcr);
			}
			return mcr;
		}

		public boolean commit() {
			MemoryCommitResult mcr = commitToMemory();
			try {
				mcr.writtenToDiskLatch.await();
			} catch (InterruptedException e) {
				return false;
			}
			notifyListeners(mcr);
			return mcr.writeToDiskResult;
		}

		private void notifyListeners(final MemoryCommitResult result) {
			if (result.listeners == null || (!result.cleared && result.keysModified.isEmpty()))
				return;
			Looper main = Looper.getMainLooper();
			if (main != null && Looper.myLooper() != main) {
				new Handler(main).post(() -> notifyListeners(result));
				return;
			}
			// Listeners may unregister or edit again during a callback.
			if (result.cleared) notifyKey(result, null);
			for (int i = result.keysModified.size() - 1; i >= 0; i--)
				notifyKey(result, result.keysModified.get(i));
		}

		private void notifyKey(MemoryCommitResult result, String key) {
			for (OnSharedPreferenceChangeListener listener : result.listeners)
				if (listener != null) listener.onSharedPreferenceChanged(SharedPreferencesImpl.this, key);
		}
	}

	private void enqueueDiskWrite(MemoryCommitResult result) {
		synchronized (writer) {
			writer.execute(() -> {
				try {
					writeToFile(result);
				} finally {
					// An unexpected serializer failure must not strand commit().
					if (result.writtenToDiskLatch.getCount() != 0) result.setDiskWriteResult(false);
					synchronized (SharedPreferencesImpl.this) {
						mDiskWritesInFlight--;
					}
				}
			});
			lastWrite = result.writtenToDiskLatch;
		}
	}

	private static FileOutputStream createFileOutputStream(File file) {
		FileOutputStream str = null;
		try {
			str = new FileOutputStream(file);
		} catch (FileNotFoundException e) {
			File parent = file.getParentFile();
			if (!parent.mkdir()) {
				Slog.e(TAG, "Couldn't create directory for SharedPreferences file " + file);
				return null;
			}
			/*            FileUtils.setPermissions(
					parent.getPath(),
					FileUtils.S_IRWXU|FileUtils.S_IRWXG|FileUtils.S_IXOTH,
					-1, -1);*/
			try {
				str = new FileOutputStream(file);
			} catch (FileNotFoundException e2) {
				Slog.e(TAG, "Couldn't create SharedPreferences file " + file, e2);
			}
		}
		return str;
	}

	// Note: must hold mWritingToDiskLock
	private void writeToFile(MemoryCommitResult mcr) {
		// Rename the current file so it may be used as a backup during the next read
		if (mFile.exists()) {
			if (!mcr.changesMade) {
				// If the file already exists, but no changes were
				// made to the underlying map, it's wasteful to
				// re-write the file.  Return as if we wrote it
				// out.
				mcr.setDiskWriteResult(true);
				return;
			}
			if (!mBackupFile.exists()) {
				if (!mFile.renameTo(mBackupFile)) {
					Slog.e(TAG, "Couldn't rename file " + mFile + " to backup file " + mBackupFile);
					mcr.setDiskWriteResult(false);
					return;
				}
			} else {
				mFile.delete();
			}
		}
		// Attempt to write the file, delete the backup and return true as atomically as
		// possible.  If any exception occurs, delete the new file; next time we will restore
		// from the backup.
		try {
			FileOutputStream str = createFileOutputStream(mFile);
			if (str == null) {
				mcr.setDiskWriteResult(false);
				return;
			}
			try (FileOutputStream output = str) {
				XmlUtils.writeMapXml(mcr.mapToWriteToDisk, output);
				output.getFD().sync();
			}
			//ContextImpl.setFilePermissionsFromMode(mFile.getPath(), mMode, 0);
			try {
				final StructStat stat = Os.stat(mFile.getPath());
				synchronized (this) {
					mStatTimestamp = stat.st_mtime;
					mStatSize = stat.st_size;
				}
			} catch (ErrnoException e) {
				// Do nothing
			}
			// Writing was successful, delete the backup file if there is one.
			mBackupFile.delete();
			mcr.setDiskWriteResult(true);
			return;
		} catch (XmlPullParserException e) {
			Slog.w(TAG, "writeToFile: Got exception:", e);
		} catch (IOException e) {
			Slog.w(TAG, "writeToFile: Got exception:", e);
		}
		// Clean up an unsuccessfully written file
		if (mFile.exists()) {
			if (!mFile.delete()) {
				Slog.e(TAG, "Couldn't clean up partially-written file " + mFile);
			}
		}
		mcr.setDiskWriteResult(false);
	}
}
