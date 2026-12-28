package android.webkit;

import android.content.ContentResolver;
import android.graphics.Bitmap;

import java.util.LinkedHashMap;

/** WebKit manages the on-disk favicon store in its own website data
 * directory. Retain a bounded set of decoded icons for synchronous history. */
@Deprecated
public abstract class WebIconDatabase {
	@Deprecated
	public interface IconListener {
		public void onReceivedIcon(String url, Bitmap icon);
	}

	public abstract void open(String path);

	public abstract void close();

	public abstract void removeAllIcons();

	public abstract void requestIconForPageUrl(String url, IconListener listener);

	/** @hide */
	public abstract void bulkRequestIconForPageUrl(ContentResolver cr, String where, IconListener listener);

	public abstract void retainIconForPageUrl(String url);

	public abstract void releaseIconForPageUrl(String url);

	private static final Adapter INSTANCE = new Adapter();

	public static WebIconDatabase getInstance() { return INSTANCE; }

	static Bitmap lookup(String url) { return INSTANCE.lookupIcon(url); }

	static void received(String url, Bitmap bitmap) { INSTANCE.put(url, bitmap); }

	private static final class Entry {
		Bitmap icon;
		int references;
	}

	private static final class Adapter extends WebIconDatabase {
		private static final int MAX_PAGES = 64;
		private static final int MAX_BYTES = 2 * 1024 * 1024;
		private final LinkedHashMap<String, Entry> entries = new LinkedHashMap<>(MAX_PAGES, 0.75f, true);
		private boolean open = true;

		@Override public synchronized void open(String path) { open = true; }

		@Override public synchronized void close() {
			open = false;
			entries.clear();
		}

		@Override public synchronized void removeAllIcons() { entries.clear(); }

		private synchronized Bitmap lookupIcon(String url) {
			Entry entry = entries.get(url);
			return entry == null || entry.icon == null || entry.icon.isRecycled() ? null : entry.icon;
		}

		private synchronized void put(String url, Bitmap bitmap) {
			if (!open || url == null || bitmap == null || bitmap.isRecycled() || bitmap.getByteCount() > MAX_BYTES)
				return;
			entries.computeIfAbsent(url, ignored -> new Entry()).icon = bitmap;
			trim();
		}

		private void trim() {
			long bytes = 0;
			for (Entry e : entries.values())
				if (e.icon != null && !e.icon.isRecycled()) bytes += e.icon.getByteCount();
			// Prefer retained entries, but enforce the bound even if the app
			// never releases retained icons. History items keep their own images.
			for (int pass = 0; pass < 2; pass++) {
				java.util.Iterator<Entry> it = entries.values().iterator();
				while ((entries.size() > MAX_PAGES || bytes > MAX_BYTES) && it.hasNext()) {
					Entry entry = it.next();
					if (pass == 0 && entry.references != 0) continue;
					if (entry.icon != null && !entry.icon.isRecycled()) bytes -= entry.icon.getByteCount();
					it.remove();
				}
			}
		}

		@Override public void requestIconForPageUrl(String url, IconListener listener) {
			Bitmap icon = lookupIcon(url);
			if (icon != null && listener != null) listener.onReceivedIcon(url, icon);
		}

		@Override public void bulkRequestIconForPageUrl(ContentResolver cr, String where, IconListener listener) {
			if (cr == null || listener == null) return;
			try (android.database.Cursor cursor = cr.query(android.net.Uri.parse("content://browser/bookmarks"),
					new String[]{"url"}, where, null, null)) {
				if (cursor != null)
					while (cursor.moveToNext()) requestIconForPageUrl(cursor.getString(0), listener);
			}
		}

		@Override public synchronized void retainIconForPageUrl(String url) {
			if (!open || url == null) return;
			Entry entry = entries.computeIfAbsent(url, ignored -> new Entry());
			if (entry.references < Integer.MAX_VALUE) entry.references++;
			trim();
		}

		@Override public synchronized void releaseIconForPageUrl(String url) {
			Entry entry = entries.get(url);
			if (entry != null && entry.references > 0 && --entry.references == 0 && entry.icon == null)
				entries.remove(url);
		}
	}
}
