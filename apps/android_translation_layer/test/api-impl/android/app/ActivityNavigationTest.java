// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.res.Resources;
import android.os.Bundle;
import android.os.Looper;
import java.util.HashMap;
import junit.framework.TestCase;

public class ActivityNavigationTest extends TestCase {
	private static final String APP = "test.navigation";
	private static final ComponentName ROOT = new ComponentName(APP, APP + ".Root");
	private static final ComponentName PARENT = new ComponentName(APP, APP + ".Parent");
	private static final ComponentName CHILD = new ComponentName(APP, APP + ".Child");

	private static class Registry extends PackageManager {
		final HashMap<ComponentName, ActivityInfo> entries = new HashMap<>();

		void add(ComponentName component, ComponentName parent, String affinity) {
			ActivityInfo info = new ActivityInfo();
			info.applicationInfo = new ApplicationInfo();
			info.applicationInfo.packageName = info.packageName = APP;
			info.name = component.getClassName();
			info.parentActivityName = parent == null ? null : parent.getClassName();
			info.taskAffinity = affinity;
			entries.put(component, info);
		}

		@Override public ActivityInfo getActivityInfo(ComponentName name, int flags) throws NameNotFoundException {
			ActivityInfo info = entries.get(name);
			if (info == null)
				throw new NameNotFoundException(name.toString());
			return info;
		}

		@Override public ResolveInfo resolveActivity(Intent intent, int flags) {
			ResolveInfo result = new ResolveInfo();
			for (ActivityInfo info : entries.values()) {
				if (info.name.equals(intent.getAction())) {
					result.activityInfo = info;
					return result;
				}
			}
			return null;
		}
	}

	private static class Host extends Activity {
		final Registry registry = new Registry();
		final StringBuilder events = new StringBuilder();
		Intent[] stack;
		Intent target;
		int request;
		Bundle options;

		@Override public String getPackageName() { return APP; }
		@Override public PackageManager getPackageManager() { return registry; }
		@Override public void onCreateNavigateUpTaskStack(TaskStackBuilder builder) {
			events.append("create ");
			super.onCreateNavigateUpTaskStack(builder);
		}
		@Override public void onPrepareNavigateUpTaskStack(TaskStackBuilder builder) {
			events.append("prepare ");
			builder.editIntentAt(1).putExtra("fromChild", true);
		}
		@Override public void startActivities(Intent[] intents, Bundle options) {
			events.append("start ");
			stack = intents;
		}
		@Override public void finish() { events.append("finish"); }
		@Override public void finishAffinity() { events.append("affinity "); super.finishAffinity(); }
		@Override public boolean navigateUpTo(Intent intent) {
			events.append("up");
			target = intent;
			return true;
		}
		@Override public void startActivityForResult(Intent intent, int request, Bundle options) {
			target = intent;
			this.request = request;
			this.options = options;
		}
	}

	private Host host;

	@Override protected void setUp() {
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		host = new Host();
		host.component = CHILD;
		host.registry.add(ROOT, null, APP);
		host.registry.add(PARENT, ROOT, APP);
		host.registry.add(CHILD, PARENT, "other");
	}

	public void testDifferentAffinityBuildsParentStackBeforeFinishing() {
		assertTrue(host.onNavigateUp());
		assertEquals("create prepare start affinity finish", host.events.toString());
		assertEquals(2, host.stack.length);
		assertEquals(ROOT, host.stack[0].getComponent());
		assertEquals(Intent.ACTION_MAIN, host.stack[0].getAction());
		assertTrue(host.stack[0].hasCategory(Intent.CATEGORY_LAUNCHER));
		int flags = Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK | Intent.FLAG_ACTIVITY_TASK_ON_HOME;
		assertEquals(flags, host.stack[0].getFlags() & flags);
		assertEquals(PARENT, host.stack[1].getComponent());
		assertTrue(host.stack[1].getBooleanExtra("fromChild", false));
		assertEquals(0, host.stack[1].getFlags() & flags);
	}

	public void testRecreatingStackPreservesResult() {
		host.setResult(Activity.RESULT_OK);
		assertTrue(host.onNavigateUp());
		assertEquals("create prepare start finish", host.events.toString());
		host.setResult(Activity.RESULT_CANCELED, new Intent());
		try {
			host.finishAffinity();
			fail();
		} catch (IllegalStateException expected) {}
	}

	public void testSameAffinityDoesNotRecreate() {
		host.registry.add(CHILD, PARENT, APP);
		assertTrue(host.onNavigateUp());
		assertEquals("up", host.events.toString());
		assertEquals(PARENT, host.target.getComponent());
		assertFalse(host.shouldUpRecreateTask(new Intent("unresolved")));
	}

	public void testRootAndNullAffinity() {
		host.component = ROOT;
		assertFalse(host.onNavigateUp());
		host.component = CHILD;
		host.registry.add(CHILD, PARENT, null);
		assertTrue(host.onNavigateUp());
		assertEquals("finish", host.events.toString());
	}

	public void testCyclicParentsLeaveBuilderIntact() {
		host.registry.add(ROOT, PARENT, APP);
		Intent first = new Intent("first");
		TaskStackBuilder builder = TaskStackBuilder.create(host).addNextIntent(first);
		try {
			builder.addParentStack(CHILD);
			fail();
		} catch (IllegalArgumentException expected) {}
		assertEquals(1, builder.getIntentCount());
		assertSame(first, builder.editIntentAt(0));
	}

	public void testImplicitLaunchResolvesWithoutChangingCallerIntent() {
		Intent same = new Intent(CHILD.getClassName()).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP);
		assertFalse(host.startActivityIfNeeded(same, 3));
		assertNull(host.target);
		Intent other = new Intent(PARENT.getClassName());
		Bundle options = new Bundle();
		assertTrue(host.startActivityIfNeeded(other, 7, options));
		assertNull(other.getComponent());
		assertEquals(PARENT, host.target.getComponent());
		assertEquals(7, host.request);
		assertSame(options, host.options);
	}

	public void testGroupRestoresAndReleasesLocalActivityRecords() {
		ActivityGroup group = new ActivityGroup(false) {
			final Application app = new Application();
			@Override public Application getApplicationContext() { return app; }
			@Override public PackageManager getPackageManager() { return host.registry; }
			@Override public ApplicationInfo getApplicationInfo() { return host.registry.entries.get(ROOT).applicationInfo; }
		};
		group.component = ROOT;
		group.mFragments.attachHost(null);
		LocalActivityManager manager = group.getLocalActivityManager();
		assertNull(group.getCurrentActivity());
		Bundle state = new Bundle(), records = new Bundle(), tab = new Bundle();
		tab.putInt("position", 9);
		records.putBundle("reader", tab);
		state.putBundle("android:states", records);
		group.onCreate(state);
		assertSame(manager, group.getLocalActivityManager());
		assertEquals(9, manager.saveInstanceState().getBundle("reader").getInt("position"));
		assertNull(group.getCurrentActivity());
		group.onDestroy();
		assertNull(manager.saveInstanceState());
	}

	public void testEmbeddedActivityRestartsAndRestoresWithoutAnotherTask() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		StringBuilder events = host.events;
		LocalActivityManager manager = new LocalActivityManager(host, true) {
			@Override Activity createChild(ActivityInfo info, Intent request) {
				Activity child = new Activity() {
					final Application app = new Application();
					@Override public Application getApplicationContext() { return app; }
					@Override public PackageManager getPackageManager() { return host.registry; }
					@Override public String getPackageName() { return APP; }
					@Override public ApplicationInfo getApplicationInfo() { return info.applicationInfo; }
					@Override public Resources getResources() { return Resources.getSystem(); }
					@Override protected void onStart() { events.append("start "); }
					@Override protected void onResume() { events.append("resume "); }
					@Override protected void onPause() { events.append("pause "); }
					@Override protected void onStop() { events.append("stop "); }
					@Override protected void onDestroy() { events.append("destroy "); }
					@Override protected void onSaveInstanceState(Bundle state) { state.putInt("position", 7); }
					@Override protected void onRestoreInstanceState(Bundle state) { events.append(state.getInt("position")).append(' '); }
				};
				child.component = request.getComponent();
				child.intent = new Intent(request);
				return child;
			}
		};
		Intent request = new Intent().setComponent(ROOT);
		manager.dispatchCreate(null);
		manager.startActivity("reader", request);
		Activity first = manager.getCurrentActivity();
		assertSame(host, first.getParent());
		assertEquals("reader", manager.getCurrentId());
		manager.dispatchResume();
		manager.startActivity("reader", request);
		assertSame(first, manager.getCurrentActivity());
		manager.destroyActivity("reader", false);
		assertNull(manager.getCurrentActivity());
		manager.startActivity("reader", request);
		assertNotSame(first, manager.getCurrentActivity());
		assertEquals("start resume pause stop destroy start 7 resume ", events.toString());
		manager.getCurrentActivity().finish();
		assertTrue(events.toString().endsWith("finish"));
		manager.dispatchDestroy(true);
		assertNull(manager.getActivity("reader"));
	}
}
