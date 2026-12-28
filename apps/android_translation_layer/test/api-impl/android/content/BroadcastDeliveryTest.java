// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.app.ActivityThread;
import android.app.BroadcastOptions;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import android.os.Process;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.function.BooleanSupplier;
import junit.framework.TestCase;

public class BroadcastDeliveryTest extends TestCase {
	private static final String ACTION = "org.example.BROADCAST_TEST";
	private final List<BroadcastReceiver> registered = new ArrayList<>();
	private final List<String> events = new ArrayList<>();
	private Context app;
	private Handler main;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		app = ActivityThread.currentApplication();
		main = new Handler(Looper.getMainLooper());
	}

	@Override protected void tearDown() {
		for (BroadcastReceiver receiver : registered)
			app.unregisterReceiver(receiver);
		app.removeStickyBroadcast(new Intent(ACTION));
	}

	private void register(BroadcastReceiver receiver, int priority) {
		IntentFilter filter = new IntentFilter(ACTION);
		filter.setPriority(priority);
		app.registerReceiver(receiver, filter, null, main, Context.RECEIVER_NOT_EXPORTED);
		registered.add(receiver);
	}

	private void pumpUntil(BooleanSupplier done) throws Exception {
		Method next = MessageQueue.class.getDeclaredMethod("next");
		next.setAccessible(true);
		Runnable timeout = () -> fail("Broadcast did not finish");
		main.postDelayed(timeout, 10000);
		try {
			while (!done.getAsBoolean()) {
				Message message = (Message)next.invoke(Looper.myQueue());
				message.getTarget().dispatchMessage(message);
			}
		} finally {
			main.removeCallbacks(timeout);
		}
	}

	private void drain() throws Exception {
		boolean[] done = {false};
		main.post(() -> done[0] = true);
		pumpUntil(() -> done[0]);
	}

	private BroadcastReceiver record(String label) {
		return new BroadcastReceiver() {
			@Override public void onReceive(Context context, Intent value) {
				events.add(label);
			}
		};
	}

	public void testPriorityAsyncResultAndFinalReceiver() throws Exception {
		BroadcastReceiver.PendingResult[] pending = new BroadcastReceiver.PendingResult[1];
		register(new BroadcastReceiver() {
			@Override public void onReceive(Context context, Intent value) {
				assertTrue(isOrderedBroadcast());
				assertEquals(9, getResultCode());
				assertEquals("updated", getResultData());
				assertEquals(11, getResultExtras(false).getInt("count"));
				assertFalse(getAbortBroadcast());
				assertFalse(value.hasExtra("local"));
				setResultCode(10);
				events.add("second");
			}
		}, 0);
		register(new BroadcastReceiver() {
			@Override public void onReceive(Context context, Intent value) {
				assertTrue(isOrderedBroadcast());
				assertFalse(isInitialStickyBroadcast());
				assertEquals(2, getResultCode());
				assertEquals("start", getResultData());
				assertEquals(3, getResultExtras(false).getInt("count"));
				assertEquals(app.getPackageName(), getSentFromPackage());
				assertEquals(Process.myUid(), getSentFromUid());
				value.putExtra("local", true);
				pending[0] = goAsync();
				assertNull(goAsync());
				events.add("first");
			}
		}, 10);
		Bundle initial = new Bundle();
		initial.putInt("count", 3);
		Bundle options = BroadcastOptions.makeBasic().setShareIdentityEnabled(true).toBundle();
		app.sendOrderedBroadcast(new Intent(ACTION), null, options, new BroadcastReceiver() {
			@Override public void onReceive(Context context, Intent value) {
				assertEquals(10, getResultCode());
				assertEquals("updated", getResultData());
				assertEquals(11, getResultExtras(false).getInt("count"));
				events.add("last");
			}
		}, main, 2, "start", initial);
		drain();
		assertEquals(Collections.singletonList("first"), events);
		pending[0].setResultCode(9);
		pending[0].setResultData("updated");
		pending[0].getResultExtras(true).putInt("count", 11);
		pending[0].finish();
		try {
			pending[0].finish();
			fail("Same result finished twice");
		} catch (IllegalStateException expected) {}
		pumpUntil(() -> events.contains("last"));
		assertEquals(Arrays.asList("first", "second", "last"), events);
		assertEquals(3, initial.getInt("count"));
	}

	public void testAbortSkipsRemainingReceiversButKeepsFinal() throws Exception {
		register(new BroadcastReceiver() {
			@Override public void onReceive(Context context, Intent value) {
				events.add("first");
				abortBroadcast();
			}
		}, 1);
		register(record("second"), 0);
		app.sendOrderedBroadcast(new Intent(ACTION), null, record("last"), main, 0, null, null);
		pumpUntil(() -> events.contains("last"));
		assertEquals(Arrays.asList("first", "last"), events);
		events.clear();
		app.sendOrderedBroadcast(new Intent(ACTION).addFlags(Intent.FLAG_RECEIVER_NO_ABORT),
		    null, record("last"), main, 0, null, null);
		pumpUntil(() -> events.contains("last"));
		assertEquals(Arrays.asList("first", "second", "last"), events);
	}

	public void testStickyInitialFlagIsPerDelivery() throws Exception {
		app.sendStickyBroadcast(new Intent(ACTION).putExtra("state", 3));
		register(new BroadcastReceiver() {
			@Override public void onReceive(Context context, Intent value) {
				assertFalse(isOrderedBroadcast());
				events.add(isInitialStickyBroadcast() ? "sticky" : "normal");
				assertEquals(3, value.getIntExtra("state", -1));
			}
		}, 0);
		app.sendBroadcast(new Intent(ACTION).putExtra("state", 3));
		drain();
		assertEquals(Arrays.asList("sticky", "normal"), events);
	}

	public void testUnorderedResultStateDoesNotLeakBetweenInvocations() throws Exception {
		BroadcastReceiver receiver = new BroadcastReceiver() {
			@Override public void onReceive(Context context, Intent value) {
				assertFalse(isOrderedBroadcast());
				assertFalse(isInitialStickyBroadcast());
				assertFalse(getAbortBroadcast());
				assertNull(getResultData());
				assertNull(getResultExtras(false));
				assertEquals(-1, getSentFromUid());
				assertNull(getSentFromPackage());
				assertEquals(1, value.getIntExtra("before", -1));
				setResultData("local");
				getResultExtras(true).putBoolean("dirty", true);
				events.add("normal");
			}
		};
		register(receiver, 1);
		Intent sent = new Intent(ACTION).putExtra("before", 1);
		app.sendBroadcast(sent);
		app.sendBroadcast(sent);
		sent.putExtra("before", 2);
		drain();
		assertEquals(2, events.size());
		assertFalse(receiver.isOrderedBroadcast());
		assertNull(receiver.getResultData());
		assertNull(receiver.goAsync());
	}

	public void testFilterAndPermissionChecksAndQueuedUnregistration() throws Exception {
		BroadcastReceiver receiver = record("unexpected");
		register(receiver, 0);
		app.sendBroadcast(new Intent(ACTION).addCategory("missing"));
		app.sendBroadcast(new Intent(ACTION), "org.example.permission.MISSING");
		app.sendBroadcast(new Intent(ACTION).setData(android.net.Uri.parse("content://example/value")));
		drain();
		assertTrue(events.isEmpty());
		app.sendBroadcast(new Intent(ACTION));
		app.unregisterReceiver(receiver);
		registered.remove(receiver);
		drain();
		assertTrue(events.isEmpty());
	}

	public void testConflictingExportFlagsAreRejected() {
		try {
			app.registerReceiver(record("unexpected"), new IntentFilter(ACTION),
			    Context.RECEIVER_EXPORTED | Context.RECEIVER_NOT_EXPORTED);
			fail("Conflicting flags accepted");
		} catch (IllegalArgumentException expected) {}
	}
}
