// SPDX-License-Identifier: GPL-3.0-only
package android.service.chooser;

import android.app.PendingIntent;
import android.content.ComponentName;
import android.content.Intent;
import android.content.IntentFilter;
import android.graphics.drawable.Icon;
import android.os.Binder;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import android.service.autofill.*;
import android.service.controls.Control;
import android.service.controls.ControlsProviderService;
import android.service.controls.actions.CommandAction;
import android.service.controls.actions.ControlAction;
import android.service.controls.templates.ControlTemplate;
import android.service.dreams.DreamService;
import android.service.quicksettings.Tile;
import android.service.quicksettings.TileService;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.Flow.*;
import java.util.function.Consumer;
import junit.framework.TestCase;

public class LocalServiceBindingsTest extends TestCase {
	@Override protected void setUp() {
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
	}

	private void drain() throws Exception {
		boolean[] end = new boolean[1];
		new Handler(Looper.myLooper()).post(() -> end[0] = true);
		Method next = MessageQueue.class.getDeclaredMethod("next");
		next.setAccessible(true);
		while (!end[0]) {
			Message msg = (Message) next.invoke(Looper.myQueue());
			msg.getTarget().dispatchMessage(msg);
		}
	}

	public void testControlsProvider() throws Exception {
		assertSame(ControlAction.ERROR_ACTION, ControlAction.getErrorAction());
		assertEquals(ControlAction.TYPE_ERROR, ControlAction.getErrorAction().getActionType());
		assertEquals(ControlTemplate.TYPE_ERROR, ControlTemplate.getErrorTemplate().getTemplateType());
		assertSame(ControlTemplate.getErrorTemplate(), ControlTemplate.getErrorTemplate());
		assertSame(ControlTemplate.NO_TEMPLATE, ControlTemplate.getNoTemplateObject());
		assertEquals(ControlTemplate.TYPE_NO_TEMPLATE, ControlTemplate.getNoTemplateObject().getTemplateType());
		ArrayList<String> log = new ArrayList<>();
		PendingIntent launch = PendingIntent.getActivity(null, 42, new Intent("test.controls"), 0);
		Control control = new Control.StatefulBuilder("c", launch).setStatus(Control.STATUS_OK).build();
		ControlsProviderService service = new ControlsProviderService() {
			@Override public Publisher<Control> createPublisherForAllAvailable() {
				return subscriber -> subscriber.onSubscribe(new Subscription() {
					@Override public void request(long count) {
						assertEquals(1L, count);
						subscriber.onNext(control);
					}
					@Override public void cancel() { log.add("cancel"); }
				});
			}
			@Override public Publisher<Control> createPublisherFor(List<String> ids) {
				assertEquals(Collections.singletonList("c"), ids);
				return createPublisherForAllAvailable();
			}
			@Override public void performControlAction(String id, ControlAction action, Consumer<Integer> reply) {
				reply.accept(300);
			}
		};
		assertNull(service.createPublisherForSuggested());
		Intent intent = new Intent(ControlsProviderService.SERVICE_CONTROLS);
		assertNull(service.onBind(intent));
		Bundle callback = new Bundle();
		Binder token = new Binder();
		callback.putBinder(ControlsProviderService.CALLBACK_TOKEN, token);
		intent.putExtra(ControlsProviderService.CALLBACK_BUNDLE, callback);
		ControlsProviderService.ProviderBinder provider = (ControlsProviderService.ProviderBinder) service.onBind(intent);
		assertSame(token, provider.getToken());
		Subscriber<Control> subscriber = new Subscriber<Control>() {
			public void onSubscribe(Subscription sub) { sub.request(1); }
			public void onNext(Control item) { log.add("status" + item.getStatus()); }
			public void onComplete() { log.add("complete"); }
			public void onError(Throwable error) { fail(error.toString()); }
		};
		provider.load(subscriber);
		provider.loadSuggested(subscriber);
		provider.subscribe(Collections.singletonList("c"), subscriber);
		provider.action("c", new CommandAction("a"), response -> log.add("reply" + response));
		drain();
		assertTrue(service.onUnbind(intent));
		provider.load(subscriber);
		drain();
		launch.cancel();
		assertEquals(Arrays.asList("status0", "complete", "status1", "reply0", "cancel", "cancel"), log);
	}

	public void testChooserBinding() {
		ChooserResult choice = new ChooserResult(ChooserResult.CHOOSER_RESULT_SELECTED_COMPONENT,
				new ComponentName("host", "Share"), true);
		android.os.Parcel parcel = android.os.Parcel.obtain();
		try {
			parcel.writeTypedArray(new ChooserResult[] {null, choice}, 0);
			parcel.setDataPosition(0);
			ChooserResult[] restored = parcel.createTypedArray(ChooserResult.CREATOR);
			assertEquals(2, restored.length);
			assertNull(restored[0]);
			assertEquals(choice, restored[1]);
		} finally {
			parcel.recycle();
		}
		ChooserSession session = new ChooserSession();
		assertEquals(0, session.getToken().describeContents());
		ArrayList<String> events = new ArrayList<>();
		session.setTargetsEnabled(false);
		assertTrue(ChooserSession.attachController(session.getBinder(), new ChooserSession.Controller() {
			public void updateIntent(Intent intent) { events.add(intent.getAction()); }
			public void setMinimized(boolean value) { events.add("min" + value); }
			public void setTargetsEnabled(boolean enabled) { events.add("targets" + enabled); }
			public void close() { events.add("end"); }
		}));
		assertEquals(ChooserSession.STATE_STARTED, session.getState());
		session.setMinimized(true);
		session.setTargetsEnabled(false);
		session.updateIntent(new Intent("update"));
		session.endSession();
		session.setMinimized(false);
		assertEquals(Arrays.asList("mintrue", "targetsfalse", "update", "end"), events);
		ChooserTargetService service = new ChooserTargetService() {
			@Override public List<ChooserTarget> onGetChooserTargets(ComponentName name, IntentFilter filter) {
				events.add(name.getClassName());
				return Collections.emptyList();
			}
		};
		assertNull(service.onBind(new Intent()));
		ChooserTargetService.TargetBinder bound = (ChooserTargetService.TargetBinder)
		    service.onBind(new Intent(ChooserTargetService.SERVICE_INTERFACE));
		assertTrue(bound.getChooserTargets(new ComponentName("host", "Target"), null).isEmpty());
		assertEquals("Target", events.get(4));
	}

	public void testHostLifetimes() {
		ArrayList<String> events = new ArrayList<>();
		DreamService dream = new DreamService();
		dream.setWindowless(true);
		DreamService.DreamBinder dreamHost = (DreamService.DreamBinder) dream.onBind(new Intent());
		dreamHost.attach(null, () -> events.add("wake"));
		assertTrue(dream.getRedirectWake());
		dream.wakeUp();
		dreamHost.detach();
		assertFalse(dream.getRedirectWake());

		TileService service = new TileService() {
			@Override public void onStartListening() { events.add("listen"); }
			@Override public void onStopListening() { events.add("stop"); }
		};
		Binder token = new Binder();
		Bundle data = new Bundle();
		Tile tile = new Tile();
		data.putBinder(TileService.EXTRA_TOKEN, token);
		data.putBinder(TileService.EXTRA_SERVICE, new TileService.Host() {
			@Override public Tile getTile(IBinder id) { assertSame(token, id); return tile; }
			@Override public void updateTile(IBinder id, Tile changed) {
				assertSame(token, id);
				events.add("tile" + changed.getState());
			}
			@Override public void updateStatusIcon(IBinder id, Icon icon, String text) {
				assertSame(token, id);
				events.add(text);
			}
		});
		Intent intent = new Intent(TileService.ACTION_QS_TILE).putExtras(data);
		TileService.TileBinder client = (TileService.TileBinder) service.onBind(intent);
		client.setListening(true);
		client.setListening(true);
		service.getQsTile().setState(Tile.STATE_ACTIVE);
		service.getQsTile().updateTile();
		service.setStatusIcon(null, "icon");
		service.onUnbind(intent);
		client.setListening(true);
		assertNull(service.getQsTile());
		assertEquals(Arrays.asList("wake", "listen", "tile2", "icon", "stop"), events);
	}

	public void testNoAutofillHistory() {
		AutofillService service = new AutofillService() {
			public void onFillRequest(FillRequest request, android.os.CancellationSignal cancel, FillCallback callback) { fail(); }
			public void onSaveRequest(SaveRequest request, SaveCallback callback) { fail(); }
		};
		assertNull(service.getFillEventHistory());
	}
}
