// SPDX-License-Identifier: GPL-3.0-only
package android.service.voice;

import android.app.VoiceInteractor;
import android.atl.ATLLoadedApp;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

public class LocalVoiceSessionTest extends TestCase {
	public void testRequestsAndDestruction() throws Exception {
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		Context app = ATLLoadedApp.getPrimaryApplication().getApplication();
		ArrayList<String> events = new ArrayList<>();
		VoiceInteractionSession session = new VoiceInteractionSession(app) {
			@Override public boolean[] onGetSupportedCommands(String[] commands) {
				return new boolean[] {"status".equals(commands[0])};
			}
			@Override public void onRequestCommand(CommandRequest request) {
				assertTrue(request.isActive());
				assertEquals(app.getPackageName(), request.getCallingPackage());
				request.sendIntermediateResult(null);
				request.sendResult(request.getExtras());
				assertFalse(request.isActive());
			}
			@Override public void onRequestConfirmation(ConfirmationRequest request) {
				assertEquals("check", request.getVoicePrompt().getVoicePromptAt(0));
			}
			@Override public void onCancelRequest(Request request) { request.cancel(); }
			@Override public void onDestroy() { events.add("ended"); }
		};
		session.setUiEnabled(false);
		VoiceInteractor client = session.createInteractor(null);
		assertEquals(app.getPackageName(), client.getPackageName());
		assertTrue(client.supportsCommands(new String[] {"status"})[0]);
		assertFalse(client.isDestroyed());
		session.setDisabledShowContext(VoiceInteractionSession.SHOW_WITH_ASSIST);
		assertEquals(VoiceInteractionSession.SHOW_WITH_ASSIST, session.getDisabledShowContext());
		Bundle extras = new Bundle();
		extras.putInt("index", 2);
		VoiceInteractor.CommandRequest cmd = new VoiceInteractor.CommandRequest("status", extras) {
			@Override public void onCommandResult(boolean done, Bundle result) {
				assertEquals("command", getName());
				events.add(done ? "ok" + result.getInt("index") : "partial");
			}
		};
		VoiceInteractor.ConfirmationRequest confirm = new VoiceInteractor.ConfirmationRequest("check", null) {
			@Override public void onCancel() { events.add("cancel"); }
		};
		assertTrue(client.submitRequest(cmd, "command"));
		assertSame(cmd, client.getActiveRequest("command"));
		assertTrue(client.submitRequest(confirm));
		assertSame(confirm, client.getActiveRequest(null));
		assertEquals(2, client.getActiveRequests().length);
		try { client.submitRequest(cmd); fail(); } catch (IllegalStateException expected) {}
		confirm.cancel();
		drain();
		assertEquals(0, client.getActiveRequests().length);
		assertNull(cmd.getContext());
		assertNull(client.getActiveRequest(null));
		Runnable unused = () -> fail();
		assertTrue(client.registerOnDestroyedCallback(Runnable::run, unused));
		assertTrue(client.unregisterOnDestroyedCallback(unused));
		assertTrue(client.registerOnDestroyedCallback(Runnable::run, () -> events.add("closed")));
		client.destroy();
		client.destroy();
		assertEquals(Arrays.asList("partial", "ok2", "cancel", "ended", "closed"), events);
		assertTrue(client.isDestroyed());
		assertFalse(client.submitRequest(cmd));
		assertEquals("", client.getPackageName());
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

	public void testActivityWithoutRegisteredProvider() {
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		android.app.Activity activity = new android.app.Activity() {
			@Override public void onLocalVoiceInteractionStarted() { fail(); }
			@Override public void onLocalVoiceInteractionStopped() { fail(); }
		};
		assertFalse(activity.isLocalVoiceInteractionSupported());
		activity.startLocalVoiceInteraction(new Bundle());
		assertFalse(activity.isVoiceInteraction());
		assertFalse(activity.isVoiceInteractionRoot());
		assertNull(activity.getVoiceInteractor());
		activity.stopLocalVoiceInteraction();
	}

	public void testServiceAction() {
		VoiceInteractionService service = new VoiceInteractionService();
		assertNull(service.onBind(new Intent("wrong")));
		assertNotNull(service.onBind(new Intent(VoiceInteractionService.SERVICE_INTERFACE)));
		service.setDisabledShowContext(3);
		assertEquals(3, service.getDisabledShowContext());
		try { service.showSession(null, 0); fail(); } catch (IllegalStateException expected) {}
	}
}
