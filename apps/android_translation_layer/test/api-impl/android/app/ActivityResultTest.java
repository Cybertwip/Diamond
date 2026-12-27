// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

public class ActivityResultTest extends TestCase {
	private static class Host extends Activity {
		final ArrayList<Integer> tokens = new ArrayList<>();
		final ArrayList<String> events = new ArrayList<>();
		Intent lastData;

		@Override public String getPackageName() { return "test.host"; }
		@Override public ApplicationInfo getApplicationInfo() {
			ApplicationInfo info = new ApplicationInfo();
			info.targetSdkVersion = 36;
			return info;
		}
		@Override public int checkSelfPermission(String permission) { return "allowed".equals(permission) ? 0 : -1; }
		@Override public void nativeFileChooser(int action, String[] types, String name, String folder,
				boolean multiple, int token) {
			tokens.add(token);
		}
		@Override public void nativePickImages(String[] types, int max, int token) {
			tokens.add(token);
		}
		@Override protected void onActivityResult(int code, int result, Intent data) {
			lastData = data;
			events.add("host:" + code + ":" + result);
		}
		@Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
			events.add("permission:" + code);
		}
	}

	private Host host;
	private FragmentManagerImpl fragments;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		attachHost(new Host());
	}

	private void attachHost(Host activity) {
		host = activity;
		host.mFragments.attachHost(null);
		fragments = (FragmentManagerImpl)host.getFragmentManager();
	}

	private Fragment attach(String name) {
		Fragment fragment = new Fragment() {
			@Override public void onActivityResult(int code, int result, Intent data) {
				host.events.add(name + ":" + code + ":" + result);
			}
			@Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
				host.events.add(name + ":" + permissions[0] + ":" + results[0]);
			}
		};
		fragments.makeActive(fragment);
		fragment.mHost = fragments.mHost;
		return fragment;
	}

	// Pump the real main-thread queue through an end marker, without sleeping.
	private void drain() throws Exception {
		boolean[] end = {false};
		host.mHandler.post(() -> end[0] = true);
		Method next = MessageQueue.class.getDeclaredMethod("next");
		next.setAccessible(true);
		while (!end[0]) {
			Message msg = (Message)next.invoke(Looper.myQueue());
			msg.getTarget().dispatchMessage(msg);
		}
	}

	public void testPickersWithIdenticalCodesFinishOutOfOrder() throws Exception {
		Fragment one = attach("one"), two = attach("two");
		Intent open = new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("text/plain");
		one.startActivityForResult(Intent.createChooser(open, "Pick"), 7);
		two.startActivityForResult(open, 7);
		host.startActivityForResult(open, 7);
		assertEquals(3, host.tokens.size());
		assertFalse(host.tokens.get(0).equals(host.tokens.get(1)));
		for (int index : new int[]{1, 2, 0, 1})
			host.fileChooserResultCallback(host.tokens.get(index), null);
		assertTrue(host.events.isEmpty());
		drain();
		assertEquals(Arrays.asList("two:7:0", "host:7:0", "one:7:0"), host.events);
	}

	public void testDetachedFragmentAndNegativeCodesHaveNoFallback() throws Exception {
		Fragment fragment = attach("removed");
		Intent open = new Intent(Intent.ACTION_OPEN_DOCUMENT);
		fragment.startActivityForResult(open, 4);
		host.startActivityForResult(open, -1);
		fragments.mActive.remove(fragment.mIndex);
		for (int token : host.tokens)
			host.fileChooserResultCallback(token, null);
		drain();
		assertTrue(host.events.isEmpty());
	}

	public void testPhotoAndPermissionRequestsKeepTheirOwnRecipients() throws Exception {
		Fragment one = attach("one"), two = attach("two");
		String[] requested = {"allowed"};
		one.requestPermissions(requested, 0);
		requested[0] = "denied";
		two.requestPermissions(requested, 0);
		host.requestPermissions(requested, 0);
		one.startActivityForResult(new Intent(android.provider.MediaStore.ACTION_PICK_IMAGES), 0);
		host.pickImagesResultCallback(host.tokens.get(0), 1, new String[0]);
		drain();
		assertEquals(Arrays.asList("one:allowed:0", "two:denied:-1", "permission:0", "one:0:0"), host.events);
	}

	public void testPausedResultsSurviveRelaunchAndDeliverOnce() throws Exception {
		Host old = host;
		Fragment first = attach("old");
		Field paused = Activity.class.getDeclaredField("paused");
		paused.setAccessible(true);
		paused.setBoolean(old, true);
		first.requestPermissions(new String[]{"allowed"}, 6);
		first.startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT), 6);
		old.startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT), 6);
		old.fileChooserResultCallback(old.tokens.get(0), null);
		drain();
		assertTrue(old.events.isEmpty());

		attachHost(new Host());
		assertEquals(first.mWho, attach("restored").mWho);
		old.transferResultsTo(host);
		Method deliver = Activity.class.getDeclaredMethod("performDeliverResults");
		deliver.setAccessible(true);
		deliver.invoke(host);
		deliver.invoke(host);
		assertEquals(Arrays.asList("restored:allowed:0", "restored:6:0"), host.events);
		old.fileChooserResultCallback(old.tokens.get(1), new String[]{"file:///tmp/result.txt"});
		drain();
		assertEquals(Arrays.asList("restored:allowed:0", "restored:6:0", "host:6:-1"), host.events);
		assertEquals("content", host.lastData.getData().getScheme());
		assertTrue(old.events.isEmpty());
	}

	public void testDestroyedHostDropsAlreadyPostedResult() throws Exception {
		host.requestPermissions(new String[]{"denied"}, 3);
		host.startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT), 3);
		host.fileChooserResultCallback(host.tokens.get(0), null);
		host.destroyed = true;
		drain();
		assertTrue(host.events.isEmpty());
	}
}
