// SPDX-License-Identifier: GPL-3.0-only
package android.content.pm;

import android.app.ActivityThread;
import android.app.usage.UsageEvents;
import android.app.usage.UsageStatsManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.LocusId;
import android.os.Parcel;
import android.os.PersistableBundle;
import android.util.Xml;
import java.io.StringReader;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import junit.framework.TestCase;
import org.xmlpull.v1.XmlPullParser;

public class ShortcutManagerTest extends TestCase {
	private Context context;
	private ShortcutManager manager;
	private ComponentName launcher;

	private Context owner(String pkg) {
		return new ContextWrapper(ActivityThread.currentApplication()) {
			@Override public String getPackageName() { return pkg; }
			@Override public PackageManager getPackageManager() {
				return new PackageManager() {
					@Override public List<ResolveInfo> queryIntentActivities(Intent intent, int flags) {
						ResolveInfo info = new ResolveInfo();
						info.activityInfo = new ActivityInfo();
						info.activityInfo.name = pkg + ".Launcher";
						info.activityInfo.packageName = pkg;
						return Collections.singletonList(info);
					}
				};
			}
		};
	}

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		context = owner("org.example.shortcuts");
		manager = new ShortcutManager(context);
		launcher = new ComponentName(context.getPackageName(), context.getPackageName() + ".Launcher");
		manager.removeAllDynamicShortcuts();
	}

	@Override protected void tearDown() {
		manager.removeAllDynamicShortcuts();
	}

	private ShortcutInfo item(String id) {
		return new ShortcutInfo.Builder(context, id).setShortLabel(id)
		    .setIntent(new Intent(Intent.ACTION_VIEW).putExtra("id", id)).build();
	}

	public void testPackagesAreIsolatedAndSnapshotsDefensive() {
		ShortcutInfo input = item("one");
		assertTrue(manager.setDynamicShortcuts(Collections.singletonList(input)));
		assertFalse(input.isDynamic());
		ShortcutInfo result = new ShortcutManager(context).getDynamicShortcuts().get(0);
		assertTrue(result.isDynamic());
		assertEquals(launcher, result.getActivity());
		assertTrue(manager.getPinnedShortcuts().isEmpty());
		ShortcutManager other = new ShortcutManager(owner("org.example.other"));
		assertTrue(other.getDynamicShortcuts().isEmpty());
		try {
			other.pushDynamicShortcut(input);
			fail("Foreign package published a shortcut");
		} catch (SecurityException expected) {}
		result.getIntent().putExtra("id", "mutated");
		assertEquals("one", manager.getDynamicShortcuts().get(0).getIntent().getStringExtra("id"));
	}

	public void testPartialUpdateAndFailureAtomicity() {
		manager.addDynamicShortcuts(Arrays.asList(item("first"), item("second")));
		manager.updateShortcuts(Collections.singletonList(new ShortcutInfo.Builder(context, "first")
		    .setShortLabel("renamed").build()));
		ShortcutInfo updated = manager.getDynamicShortcuts().get(0);
		assertEquals("renamed", updated.getShortLabel());
		assertEquals("first", updated.getIntent().getStringExtra("id"));
		try {
			manager.setDynamicShortcuts(Arrays.asList(item("third"), new ShortcutInfo.Builder(context, "invalid").build()));
			fail("Incomplete shortcut accepted");
		} catch (IllegalArgumentException expected) {}
		assertEquals(2, manager.getDynamicShortcuts().size());
		assertEquals("renamed", manager.getDynamicShortcuts().get(0).getShortLabel());
		manager.disableShortcuts(Collections.singletonList("first"));
		assertEquals(0, manager.getDynamicShortcuts().get(0).getRank());
		assertEquals("second", manager.getDynamicShortcuts().get(0).getId());
	}

	public void testActivityLimitAndPushEviction() {
		int limit = manager.getMaxShortcutCountPerActivity();
		List<ShortcutInfo> items = new ArrayList<>();
		for (int i = 0; i < limit; i++) items.add(item("item" + i));
		manager.setDynamicShortcuts(items);
		try {
			manager.addDynamicShortcuts(Collections.singletonList(item("overflow")));
			fail("Per-activity quota exceeded");
		} catch (IllegalArgumentException expected) {}
		manager.pushDynamicShortcut(item("new"));
		List<ShortcutInfo> published = manager.getDynamicShortcuts();
		assertEquals(limit, published.size());
		assertEquals("new", published.get(0).getId());
		assertEquals("item" + (limit - 2), published.get(limit - 1).getId());
	}

	public void testManifestFlagsIntentsAndDisabledReason() throws Exception {
		Map<String, ShortcutInfo> values = new LinkedHashMap<>();
		XmlPullParser xml = Xml.newPullParser();
		xml.setInput(new StringReader("<shortcuts xmlns:android='http://schemas.android.com/apk/res/android'>"
		    + "<shortcut android:shortcutId='a' android:shortcutShortLabel='Open'>"
		    + "<intent android:action='android.intent.action.VIEW' android:data='https://example.org/'/>"
		    + "<categories android:name='sample'/></shortcut>"
		    + "<shortcut android:shortcutId='b' android:shortcutShortLabel='Closed' android:enabled='false'/>"
		    + "</shortcuts>"));
		ShortcutManifest.parse(context, launcher, xml, values, 15);
		assertEquals(2, values.size());
		assertTrue(values.get("a").isDeclaredInManifest());
		assertTrue(values.get("a").isImmutable());
		assertTrue(values.get("a").getCategories().contains("sample"));
		assertEquals("https://example.org/", values.get("a").getIntent().getDataString());
		assertFalse(values.get("b").isEnabled());
		assertEquals(ShortcutInfo.DISABLED_REASON_BY_APP, values.get("b").getDisabledReason());
	}

	public void testParcelableShortcutRoundTrip() {
		PersistableBundle extras = PersistableBundle.forPair("entry", "before");
		ShortcutInfo source = new ShortcutInfo.Builder(context, "id").setActivity(launcher)
		    .setShortLabel("Title").setLongLabel("Long title").setLongLived(true).setRank(3)
		    .setLocusId(new LocusId("chat")).setCategories(Collections.singleton("sample"))
		    .setIntents(new Intent[] {new Intent("first"), new Intent("last").putExtra("id", 7)})
		    .setExtras(extras).build();
		extras.putString("entry", "changed");
		Parcel parcel = Parcel.obtain();
		try {
			source.writeToParcel(parcel, 0);
			parcel.writeInt(12);
			parcel.setDataPosition(0);
			ShortcutInfo result = ShortcutInfo.CREATOR.createFromParcel(parcel);
			assertEquals(12, parcel.readInt());
			assertEquals("Title", result.getShortLabel().toString());
			assertEquals(launcher, result.getActivity());
			assertEquals("before", result.getExtras().getString("entry"));
			assertEquals(2, result.getIntents().length);
			assertEquals(7, result.getIntent().getIntExtra("id", 0));
			assertTrue(result.isLongLived());
			assertEquals(3, result.getRank());
			assertEquals(source.getLocusId(), result.getLocusId());
			assertEquals(source.getCategories(), result.getCategories());
		} finally {
			parcel.recycle();
		}
	}

	public void testShortcutUsageIsPrivateAndTimeBounded() {
		context = owner(ActivityThread.currentApplication().getPackageName());
		manager = new ShortcutManager(context);
		UsageStatsManager usage = new UsageStatsManager(context);
		long begin = System.currentTimeMillis();
		String id = "usage-" + System.nanoTime();
		manager.addDynamicShortcuts(Collections.singletonList(item(id)));
		manager.reportShortcutUsed("missing");
		manager.reportShortcutUsed(id);
		long end = System.currentTimeMillis() + 1;
		UsageEvents events = usage.queryEventsForSelf(begin, end);
		UsageEvents.Event event = new UsageEvents.Event();
		assertTrue(events.getNextEvent(event));
		assertEquals(id, event.getShortcutId());
		assertEquals(context.getPackageName(), event.getPackageName());
		assertEquals(UsageEvents.Event.SHORTCUT_INVOCATION, event.getEventType());
		assertFalse(events.hasNextEvent());
		assertFalse(usage.queryEventsForSelf(begin, event.getTimeStamp()).hasNextEvent());
		assertFalse(new UsageStatsManager(owner("org.example.unrelated")).queryEventsForSelf(begin, end).hasNextEvent());
		assertFalse(usage.queryEvents(begin, end).hasNextEvent());
		try {
			manager.reportShortcutUsed(null);
			fail();
		} catch (NullPointerException expected) {}
		assertEquals(15, manager.getMaxShortcutCountPerActivity());
		assertFalse(manager.isRateLimitingActive());
		assertFalse(manager.isRequestPinShortcutSupported());
	}
}
