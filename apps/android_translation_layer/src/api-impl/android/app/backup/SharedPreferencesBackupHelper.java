// SPDX-License-Identifier: GPL-3.0-only
package android.app.backup;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.ParcelFileDescriptor;
import com.android.internal.util.XmlUtils;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.UncheckedIOException;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import org.xmlpull.v1.XmlPullParserException;

public class SharedPreferencesBackupHelper extends FileBackupHelperBase {
	public SharedPreferencesBackupHelper(Context context, String... prefGroups) {
		super(context, prefGroups, true);
	}

	@Override public void performBackup(ParcelFileDescriptor oldState, BackupDataOutput data, ParcelFileDescriptor newState) {
		try { flushPreferences(); }
		catch (IOException error) { throw new UncheckedIOException(error); }
		super.performBackup(oldState, data, newState);
	}

	@Override void delete(String key, Path file) throws IOException {
		checkPath(file.resolveSibling(file.getFileName() + ".bak"));
		if (!context.getSharedPreferences(key, Context.MODE_PRIVATE).edit().clear().commit()
		    || !context.deleteSharedPreferences(key)) throw new IOException("SharedPreferences deletion");
	}

	@Override void restore(Path target, BackupDataInputStream data, int mode) throws IOException {
		// The shared preferences cache holds live objects. Validate all values
		// first, then use a single synchronous edit so existing readers see them.
		InputStream xml = new FilterInputStream(data) {
			@Override public int read(byte[] b, int off, int len) throws IOException {
				int count = super.read(b, off, len);
				return count == 0 && len > 0 ? -1 : count;
			}
		};
		Map<?, ?> values;
		try {
			values = XmlUtils.readMapXml(xml);
		} catch (XmlPullParserException | RuntimeException invalid) {
			throw new IOException("Invalid preference data", invalid);
		}
		if (values == null) throw new IOException("Missing preference map");
		// The parser can finish before the entity does. Detect truncation before committing.
		byte[] tail = new byte[4096];
		while (xml.read(tail) > 0) {}
		checkPath(target.resolveSibling(target.getFileName() + ".bak"));
		SharedPreferences.Editor editor = context.getSharedPreferences(data.getKey(), Context.MODE_PRIVATE).edit().clear();
		for (Map.Entry<?, ?> entry : values.entrySet()) {
			if (!(entry.getKey() instanceof String)) throw new IOException("Invalid preference key");
			String key = (String)entry.getKey();
			Object value = entry.getValue();
			if (value instanceof Integer) editor.putInt(key, (Integer)value);
			else if (value instanceof Long) editor.putLong(key, (Long)value);
			else if (value instanceof Float) editor.putFloat(key, (Float)value);
			else if (value instanceof Boolean) editor.putBoolean(key, (Boolean)value);
			else if (value instanceof String) editor.putString(key, (String)value);
			else if (value instanceof Set) {
				HashSet<String> strings = new HashSet<>();
				for (Object item : (Set<?>)value) {
					if (!(item instanceof String)) throw new IOException("Invalid preference set");
					strings.add((String)item);
				}
				editor.putStringSet(key, strings);
			} else throw new IOException("Invalid preference value");
		}
		if (!editor.commit()) throw new IOException("SharedPreferences restore");
	}
}
