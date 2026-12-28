// SPDX-License-Identifier: GPL-3.0-only
package android.content.pm;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.res.XmlResourceParser;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.text.TextUtils;
import android.util.AttributeSet;
import android.util.Slog;
import android.util.Xml;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.xmlpull.v1.XmlPullParser;

/** Reads android.app.shortcuts metadata on this package's launch activities. */
final class ShortcutManifest {
	private static final String ANDROID = "http://schemas.android.com/apk/res/android";

	static ComponentName load(Context context, Map<String, ShortcutInfo> shortcuts, int max) {
		PackageManager pm = context.getPackageManager();
		Intent launch = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
		    .setPackage(context.getPackageName());
		List<ResolveInfo> activities = pm.queryIntentActivities(launch, PackageManager.GET_META_DATA);
		ComponentName first = null;
		if (activities != null) {
			for (ResolveInfo item : activities) {
				ActivityInfo info = item.activityInfo;
				if (info == null || !context.getPackageName().equals(info.packageName)) continue;
				ComponentName owner = new ComponentName(info.packageName, info.name);
				if (first == null) first = owner;
				try (XmlResourceParser xml = info.loadXmlMetaData(pm, "android.app.shortcuts")) {
					if (xml != null) parse(context, owner, xml, shortcuts, max);
				} catch (Exception failure) {
					Slog.w("ShortcutManager", "Cannot read shortcuts for " + owner, failure);
				}
			}
		}
		return first;
	}

	private static String text(Context context, AttributeSet attrs, String name) {
		int resource = attrs instanceof XmlResourceParser ? attrs.getAttributeResourceValue(ANDROID, name, 0) : 0;
		return resource != 0 ? context.getString(resource) : attrs.getAttributeValue(ANDROID, name);
	}

	static void parse(Context context, ComponentName owner, XmlPullParser xml,
			Map<String, ShortcutInfo> shortcuts, int max) throws Exception {
		AttributeSet attrs = Xml.asAttributeSet(xml);
		List<Intent> intents = new ArrayList<>();
		Set<String> categories = new LinkedHashSet<>();
		ShortcutInfo.Builder builder = null;
		boolean enabled = false;
		int rank = 0;
		for (int event = xml.next(); event != XmlPullParser.END_DOCUMENT; event = xml.next()) {
			String tag = xml.getName();
			int depth = xml.getDepth();
			if (event == XmlPullParser.START_TAG) {
				if (depth == 1 && !"shortcuts".equals(tag))
					return;
				if (depth == 2 && "shortcut".equals(tag)) {
					if (rank >= max) return;
					String id = attrs.getAttributeValue(ANDROID, "shortcutId");
					String title = text(context, attrs, "shortcutShortLabel");
					if (TextUtils.isEmpty(id) || TextUtils.isEmpty(title) || shortcuts.containsKey(id)) continue;
					builder = new ShortcutInfo.Builder(context, id).setActivity(owner).setShortLabel(title);
					enabled = attrs.getAttributeBooleanValue(ANDROID, "enabled", true);
					String label = text(context, attrs, "shortcutLongLabel");
					String disabled = text(context, attrs, "shortcutDisabledMessage");
					if (!TextUtils.isEmpty(label)) builder.setLongLabel(label);
					if (!TextUtils.isEmpty(disabled)) builder.setDisabledMessage(disabled);
					int icon = attrs.getAttributeResourceValue(ANDROID, "icon", 0);
					if (icon != 0) builder.setIcon(Icon.createWithResource(context, icon));
					intents.clear();
					categories.clear();
				} else if (builder != null && depth == 3 && "intent".equals(tag)) {
					String action = text(context, attrs, "action");
					if (TextUtils.isEmpty(action)) {
						builder = null;
						continue;
					}
					Intent value = new Intent(action);
					String data = text(context, attrs, "data");
					value.setDataAndType(data == null ? null : Uri.parse(data), text(context, attrs, "mimeType"));
					String pkg = text(context, attrs, "targetPackage");
					String cls = text(context, attrs, "targetClass");
					if (pkg != null && cls != null) value.setComponent(new ComponentName(pkg, cls));
					else if (pkg != null) value.setPackage(pkg);
					intents.add(value);
				} else if (builder != null && depth == 3 && "categories".equals(tag)) {
					String category = text(context, attrs, "name");
					if (!TextUtils.isEmpty(category)) categories.add(category);
				} else if (builder != null && depth == 4 && !intents.isEmpty() && "category".equals(tag)) {
					String category = text(context, attrs, "name");
					if (!TextUtils.isEmpty(category)) intents.get(intents.size() - 1).addCategory(category);
				}
			} else if (event == XmlPullParser.END_TAG && depth == 2 && "shortcut".equals(tag) && builder != null) {
				if (!enabled) {
					intents.clear();
					intents.add(new Intent(Intent.ACTION_VIEW));
				}
				if (!intents.isEmpty()) {
					intents.get(0).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK | Intent.FLAG_ACTIVITY_TASK_ON_HOME);
					if (!categories.isEmpty()) builder.setCategories(categories);
					ShortcutInfo item = builder.setIntents(intents.toArray(new Intent[0])).build();
					item.publish(owner, ShortcutInfo.FLAG_MANIFEST | ShortcutInfo.FLAG_IMMUTABLE, rank++);
					if (!enabled) item.setDisabled(true, null);
					shortcuts.put(item.getId(), item);
				}
				builder = null;
			}
		}
	}
}
