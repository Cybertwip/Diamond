// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.app.Notification;
import android.content.ComponentName;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.media.session.MediaSessionManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Parcel;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executor;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

@SuppressWarnings("deprecation")
public class MediaSession2Test extends TestCase {
	private static final class Work extends ArrayDeque<Runnable> implements Executor {
		@Override public void execute(Runnable task) { add(task); }
		void drain() { while (!isEmpty()) remove().run(); }
	}

	private final Work host = new Work();
	private final Work player = new Work();
	private final List<String> events = new ArrayList<>();
	private final Session2Command play = new Session2Command("play", null);
	private final Session2Command info = new Session2Command("status", null);
	private final Bundle hints = new Bundle();
	private final MediaSessionManager manager = new MediaSessionManager();
	private MediaSession2 session;
	private MediaController2 controller;
	private Object token;
	private Object resultToken;
	private int resultCode;
	private int unbound;

	private MediaSession2Service service;
	private ContextWrapper context;

	private final MediaSession2.SessionCallback receiver = new MediaSession2.SessionCallback() {
		@Override public Session2CommandGroup onConnect(MediaSession2 owner, MediaSession2.ControllerInfo client) {
			assertTrue(owner.getConnectedControllers().isEmpty());
			assertEquals("test.media", client.getPackageName());
			assertEquals(android.os.Process.myUid(), client.getUid());
			assertEquals(android.os.Process.myPid(), client.getRemoteUserInfo().getPid());
			events.add("connecting");
			return new Session2CommandGroup.Builder().addCommand(play).build();
		}
		@Override public void onPostConnect(MediaSession2 owner, MediaSession2.ControllerInfo client) {
			assertTrue(owner.getConnectedControllers().contains(client));
			events.add("attached");
		}
		@Override public void onDisconnected(MediaSession2 owner, MediaSession2.ControllerInfo client) {
			events.add("detached");
		}
		@Override public Session2Command.Result onSessionCommand(MediaSession2 owner, MediaSession2.ControllerInfo client,
		    Session2Command command, Bundle args) {
			events.add(command.getCustomAction() + args.getInt("index"));
			return new Session2Command.Result(Session2Command.Result.RESULT_SUCCESS, args);
		}
		@Override public void onCommandResult(MediaSession2 owner, MediaSession2.ControllerInfo client, Object id,
		    Session2Command command, Session2Command.Result result) {
			resultToken = id;
			resultCode = result.getResultCode();
		}
	};

	private final MediaController2.ControllerCallback client = new MediaController2.ControllerCallback() {
		@Override public void onConnected(MediaController2 connected, Session2CommandGroup commands) {
			assertTrue(commands.hasCommand(play));
			events.add("connected");
		}
		@Override public void onDisconnected(MediaController2 disconnected) { events.add("closed"); }
		@Override public void onPlaybackActiveChanged(MediaController2 owner, boolean active) {
			events.add("active " + active);
		}
		@Override public Session2Command.Result onSessionCommand(MediaController2 owner, Session2Command command,
		    Bundle args) {
			events.add(command.getCustomAction());
			return new Session2Command.Result(Session2Command.Result.RESULT_SUCCESS, args);
		}
		@Override public void onCommandResult(MediaController2 owner, Object id, Session2Command command,
		    Session2Command.Result result) {
			resultToken = id;
			resultCode = result.getResultCode();
		}
	};

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		service = new MediaSession2Service() {
			@Override public MediaSession2 onGetSession(MediaSession2.ControllerInfo client) { return session; }
			@Override public MediaNotification onUpdateNotification(MediaSession2 owner) {
				events.add("notification " + owner.isPlaybackActive());
				return null;
			}
		};

		context = new ContextWrapper(null) {
			@Override public String getPackageName() { return "test.media"; }
			@Override public PackageManager getPackageManager() {
				return new PackageManager() {
					@Override public ApplicationInfo getApplicationInfo(String pkg, int flags) {
						ApplicationInfo app = new ApplicationInfo();
						app.uid = android.os.Process.myUid();
						return app;
					}
					@Override public List<ResolveInfo> queryIntentServices(Intent intent, int flags) {
						ResolveInfo resolved = new ResolveInfo();
						resolved.serviceInfo = new ServiceInfo();
						resolved.serviceInfo.name = "test.media.Service";
						return Collections.singletonList(resolved);
					}
				};
			}
			@Override public boolean bindService(Intent intent, ServiceConnection connection, int flags) {
				connection.onServiceConnected(intent.getComponent(), service.onBind(intent));
				return true;
			}
			@Override public void unbindService(ServiceConnection connection) { unbound++; }
		};
	}

	@Override protected void tearDown() {
		if (controller != null) controller.close();
		if (session != null) session.close();
	}

	private MediaSession2.Builder builder() {
		return new MediaSession2.Builder(context).setId("main").setSessionCallback(host, receiver);
	}

	private void connect(Session2Token target) {
		controller = new MediaController2.Builder(context, target).setConnectionHints(hints)
		    .setControllerCallback(player, client).build();
		assertNull(controller.getConnectedToken());
		host.drain();
		player.drain();
	}

	private void start() {
		session = builder().build();
		connect(session.getToken());
		assertEquals(Arrays.asList("connecting", "attached", "connected"), events);
		events.clear();
	}

	public void testTokenRoundTripAndDuplicateId() {
		Bundle extras = new Bundle();
		extras.putString("label", "initial");
		session = builder().setExtras(extras).build();
		extras.clear();
		assertEquals("main", session.getId());
		try (MediaSession2 duplicate = builder().build()) { fail(); }
		catch (IllegalStateException expected) {}
		Session2Token copy;
		Parcel parcel = Parcel.obtain();
		try {
			session.getToken().writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			copy = Session2Token.CREATOR.createFromParcel(parcel);
		} finally { parcel.recycle(); }
		assertEquals(session.getToken(), copy);
		assertEquals("initial", copy.getExtras().getString("label"));
		hints.putString("device", "test");
		connect(copy);
		hints.clear();
		assertEquals(session.getToken(), controller.getConnectedToken());
		assertEquals("test", session.getConnectedControllers().get(0).getConnectionHints().getString("device"));
		session.close();
		session = builder().build();
		assertFalse(copy.equals(session.getToken()));
		assertNull(controller.getConnectedToken());
	}

	public void testPlaybackAndDisconnection() {
		start();
		session.setPlaybackActive(true);
		session.setPlaybackActive(true);
		assertTrue(controller.isPlaybackActive());
		session.setPlaybackActive(false);
		player.drain();
		assertEquals(Arrays.asList("active true", "active false"), events);
		controller.close();
		controller.close();
		assertTrue(session.getConnectedControllers().isEmpty());
		host.drain();
		player.drain();
		assertEquals(Arrays.asList("active true", "active false", "detached", "closed"), events);
	}

	public void testCommandResultAndCancellation() {
		start();
		Bundle args = new Bundle();
		args.putInt("index", 2);
		token = controller.sendSessionCommand(play, args);
		args.clear();
		host.drain();
		assertNull(resultToken);
		player.drain();
		assertSame(token, resultToken);
		assertEquals(Session2Command.Result.RESULT_SUCCESS, resultCode);
		token = controller.sendSessionCommand(play, args);
		controller.cancelSessionCommand(token);
		host.drain();
		player.drain();
		assertSame(token, resultToken);
		assertEquals(Session2Command.Result.RESULT_INFO_SKIPPED, resultCode);
		token = controller.sendSessionCommand(info, args);
		host.drain();
		player.drain();
		assertEquals(Session2Command.Result.RESULT_INFO_SKIPPED, resultCode);
		assertEquals(Collections.singletonList("play2"), events);
	}

	public void testBroadcastAndDirectCommand() {
		start();
		MediaSession2.ControllerInfo target = session.getConnectedControllers().get(0);
		token = session.sendSessionCommand(target, info, null);
		session.cancelSessionCommand(target, token);
		player.drain();
		host.drain();
		assertSame(token, resultToken);
		assertEquals(Session2Command.Result.RESULT_INFO_SKIPPED, resultCode);
		token = session.sendSessionCommand(target, info, null);
		session.broadcastSessionCommand(play, null);
		player.drain();
		host.drain();
		assertSame(token, resultToken);
		assertEquals(Session2Command.Result.RESULT_SUCCESS, resultCode);
		assertEquals(Arrays.asList("status", "play"), events);
	}

	public void testRejectionAndCloseWhileConnecting() {
		session = builder().setSessionCallback(host, new MediaSession2.SessionCallback() {}).build();
		connect(session.getToken());
		assertEquals(Collections.singletonList("closed"), events);
		assertNull(controller.getConnectedToken());
		controller = new MediaController2.Builder(context, session.getToken()).setControllerCallback(player, client).build();
		session.close();
		host.drain();
		player.drain();
		assertEquals(Arrays.asList("closed", "closed"), events);
	}

	public void testServiceBindingAndOwnership() {
		session = builder().build();
		assertNull(service.onBind(new Intent("other")));
		connect(new Session2Token(context, new ComponentName("test.media", "test.media.Service")));
		service.addSession(session);
		assertEquals(Collections.singletonList(session), service.getSessions());
		events.clear();
		session.setPlaybackActive(true);
		assertEquals(Collections.singletonList("notification true"), events);
		session.close();
		assertTrue(service.getSessions().isEmpty());
		assertEquals(1, unbound);
		Notification notification = new Notification();
		MediaSession2Service.MediaNotification wrapper = new MediaSession2Service.MediaNotification(23, notification);
		assertSame(notification, wrapper.getNotification());
		assertEquals(23, wrapper.getNotificationId());
	}

	public void testTokenRegistryAndPrivileges() throws Exception {
		HandlerThread thread = new HandlerThread("session2");
		thread.start();
		Handler handler = new Handler(thread.getLooper());
		List<List<Session2Token>> changes = new ArrayList<>();
		MediaSessionManager.OnSession2TokensChangedListener listener = changes::add;
		try {
			manager.addOnSession2TokensChangedListener(listener, handler);
			manager.addOnSession2TokensChangedListener(listener, handler);
			session = builder().build();
			assertTrue(manager.getSession2Tokens().contains(session.getToken()));
			manager.notifySession2Created(session.getToken());
			session.close();
			CountDownLatch done = new CountDownLatch(1);
			assertTrue(handler.post(done::countDown));
			assertTrue(done.await(5, TimeUnit.SECONDS));
			assertEquals(2, changes.size());
			assertTrue(changes.get(0).contains(session.getToken()));
			assertFalse(changes.get(1).contains(session.getToken()));
			try { manager.getMediaKeyEventSessionPackageName(); fail(); }
			catch (SecurityException expected) {}
		} finally {
			manager.removeOnSession2TokensChangedListener(listener);
			thread.quit();
			thread.join(5000);
		}
	}
}
