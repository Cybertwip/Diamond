// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.atl.ATLLoadedApp;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.Handler;
import android.os.Looper;
import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Local System UI transport. PendingIntents never leave the posting process. @hide */
final class DiamondNotifications {
	private static final String PATH = "/tmp/diamond-alerts/android";
	static final boolean ENABLED = "1".equals(System.getenv("DIAMOND_APK_ENVIRONMENT")) && new File(PATH).exists();
	private static final Map<String, Entry> live = new LinkedHashMap<>();
	private static final Map<Long, byte[]> queue = new LinkedHashMap<>();
	private static long serial;
	private static boolean writing;
	private static LocalSocket connection;

	static final class Entry {
		final long id, seq;
		final String key;
		final Notification notification;
		final int[] targets = new int[4];
		int count;
		Entry(String key, long id, long seq, Notification n) {
			this.key = key;
			this.id = id;
			this.seq = seq;
			this.notification = n;
		}
	}

	private static String text(CharSequence value, int limit) {
		if (value == null)
			return "";
		String s = value.toString();
		int end = Math.min(s.length(), limit);
		if (end > 0 && Character.isHighSurrogate(s.charAt(end - 1))) end--;
		return s.substring(0, end).replaceAll("[\\p{Cntrl}]", " ").trim();
	}

	static JSONObject describe(Entry e, String source, int priority) throws JSONException {
		Notification n = e.notification;
		JSONObject data = new JSONObject().put("kind", "post").put("id", e.id).put("seq", e.seq)
		    .put("source", text(source, 80)).put("priority", priority == 1 ? 0 : priority == 0 ? 1 : priority)
		    .put("once", (n.flags & Notification.FLAG_ONLY_ALERT_ONCE) != 0)
		    .put("public", n.visibility == Notification.VISIBILITY_PUBLIC)
		    .put("secret", n.visibility == Notification.VISIBILITY_SECRET);
		CharSequence title = n.title, body = n.style != null ? n.style.desktopText() : null;
		if (body == null) body = n.text;
		if (n.extras != null) {
			if (title == null) title = n.extras.getCharSequence(Notification.EXTRA_TITLE);
			if (body == null) body = n.extras.getCharSequence(Notification.EXTRA_BIG_TEXT);
			if (body == null) body = n.extras.getCharSequence(Notification.EXTRA_TEXT);
			if (body == null) body = n.extras.getCharSequence(Notification.EXTRA_SUB_TEXT);
			int max = n.extras.getInt(Notification.EXTRA_PROGRESS_MAX);
			if (n.extras.getBoolean(Notification.EXTRA_PROGRESS_INDETERMINATE))
				data.put("progress", -1);
			else if (max > 0)
				data.put("progress", Math.min(100, 100L * Math.max(0, n.extras.getInt(Notification.EXTRA_PROGRESS)) / max));
		}
		data.put("title", text(title == null ? source : title, 170));
		data.put("body", text(body == null ? n.tickerText : body, 900));
		JSONArray buttons = new JSONArray();
		if (n.contentIntent != null) {
			e.targets[e.count++] = -1;
			buttons.put("Open");
			data.put("content", true);
		}
		if (n.actions != null) {
			for (int i = 0; i < n.actions.length && e.count < e.targets.length; i++) {
				Notification.Action a = n.actions[i];
				if (a == null || NotificationManager.buttonIntent(n, a) == null) continue;
				String label = text(a.title, 48);
				if (label.isEmpty()) continue;
				e.targets[e.count++] = i;
				buttons.put(label);
			}
		}
		return data.put("actions", buttons);
	}

	static synchronized void post(String key, Notification n, int priority) {
		Entry old = live.get(key);
		long seq = ++serial;
		Entry entry = new Entry(key, old == null ? seq : old.id, seq, n);
		try {
			String name = ATLLoadedApp.getPrimaryApplication().getApplication().get_app_label();
			JSONObject data = describe(entry, name, priority);
			if (old == null && live.size() >= 64) cancel(live.keySet().iterator().next());
			live.put(key, entry);
			enqueue(entry.id, data.toString());
		} catch (JSONException | RuntimeException e) {
			android.util.Log.w("NotificationManager", "Cannot format notification", e);
		}
	}

	static synchronized void cancel(String key) {
		Entry old = live.remove(key);
		if (old != null) enqueue(old.id, "{\"kind\":\"cancel\",\"id\":" + old.id + "}");
	}

	static synchronized void toast(String key, String source, String message, boolean longer) {
		if (message == null || message.trim().isEmpty()) return;
		try {
			Entry old = live.get(key);
			long seq = ++serial;
			Entry entry = new Entry(key, old == null ? seq : old.id, seq, null);
			JSONObject data = new JSONObject().put("kind", "toast").put("source", text(source, 80))
			    .put("id", entry.id).put("seq", seq).put("once", longer).put("body", text(message, 512));
			live.put(key, entry);
			enqueue(entry.id, data.toString());
		} catch (JSONException ignored) {}
	}

	// Called under the class lock. Replace queued progress for the same key.
	private static void enqueue(long id, String json) {
		if (queue.size() >= 128 && !queue.containsKey(id)) queue.remove(queue.keySet().iterator().next());
		queue.put(id, (json + "\n").getBytes(StandardCharsets.UTF_8));
		if (writing) return;
		writing = true;
		Thread writer = new Thread(DiamondNotifications::write, "Diamond notification sender");
		writer.setDaemon(true);
		writer.start();
	}

	private static void write() {
		for (;;) {
			LocalSocket socket;
			byte[] bytes;
			synchronized (DiamondNotifications.class) {
				if (queue.isEmpty()) {
					writing = false;
					return;
				}
				bytes = queue.remove(queue.keySet().iterator().next());
				socket = connection;
			}
			try {
				if (socket == null) {
					socket = new LocalSocket();
					socket.connect(new LocalSocketAddress(PATH, LocalSocketAddress.Namespace.FILESYSTEM));
					final LocalSocket current = socket;
					synchronized (DiamondNotifications.class) { connection = current; }
					Thread reader = new Thread(() -> read(current), "Diamond notification actions");
					reader.setDaemon(true);
					reader.start();
				}
				socket.getOutputStream().write(bytes);
				try { Thread.sleep(60); } catch (InterruptedException ignored) {}
			} catch (IOException | RuntimeException error) {
				disconnect(socket);
			}
		}
	}

	private static void disconnect(LocalSocket socket) {
		synchronized (DiamondNotifications.class) {
			if (connection == socket) connection = null;
		}
		if (socket != null) try { socket.close(); } catch (IOException ignored) {}
	}

	private static void read(LocalSocket socket) {
		try {
			BufferedReader input = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.US_ASCII));
			Handler main = new Handler(Looper.getMainLooper());
			String line;
			while ((line = input.readLine()) != null) {
				String[] fields = line.split(" ");
				if (fields.length != 4) break;
				long id = Long.parseLong(fields[0]), seq = Long.parseLong(fields[1]);
				int choice = Integer.parseInt(fields[2]);
				main.post(() -> selected(id, seq, choice));
			}
		} catch (IOException | RuntimeException ignored) {
		} finally {
			disconnect(socket);
		}
	}

	private static void selected(long id, long seq, int choice) {
		Entry found = null;
		synchronized (DiamondNotifications.class) {
			for (Entry entry : live.values())
				if (entry.id == id && entry.seq == seq) { found = entry; break; }
			if (found == null || found.notification == null || choice < -1 || choice >= found.count) return;
			live.remove(found.key);
		}
		if (choice == -1) NotificationManager.dismiss(found.key, found.notification);
		else NotificationManager.desktopAction(found.key, found.targets[choice]);
	}
}
