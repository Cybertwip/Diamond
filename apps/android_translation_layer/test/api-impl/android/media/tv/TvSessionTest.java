// SPDX-License-Identifier: GPL-3.0-only
package android.media.tv;

import android.content.ComponentName;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.media.tv.ad.TvAdManager;
import android.media.tv.interactive.TvInteractiveAppManager;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;

import java.io.File;
import java.io.FileWriter;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import junit.framework.TestCase;

public class TvSessionTest extends TestCase {
    private static final String INPUT = "test.tv/.Tuner";
    private final List<String> history = new ArrayList<>();
    private final ArrayDeque<Runnable> queue = new ArrayDeque<>();
    private ResolveInfo provider;
    private Context context;
    private TvInputService service;
    private TvInputService.RecordingSession recorder;
    private TvRecordingClient client;
    private ServiceConnection connection;
    private Handler handler;
    private int unbound;

    @Override protected void setUp() {
        String library = System.getProperty("atl.activity.native");
        if (library != null) System.load(library);
        if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
        handler = new Handler(Looper.getMainLooper()) {
            @Override public boolean sendMessageAtTime(Message msg, long time) {
                queue.add(() -> dispatchMessage(msg));
                return true;
            }
        };
        provider = new ResolveInfo();
        provider.serviceInfo.packageName = "test.tv";
        provider.serviceInfo.name = "test.tv.Tuner";
        provider.serviceInfo.permission = "android.permission.BIND_TV_INPUT";
        provider.serviceInfo.metaData = new Bundle();
        provider.serviceInfo.metaData.putInt(TvInputService.SERVICE_META_DATA, 1);

        service = new TvInputService() {
            @Override public Session onCreateSession(String id) { return null; }
            @Override public RecordingSession onCreateRecordingSession(String id) {
                assertEquals(INPUT, id);
                recorder = new RecordingSession(context) {
                    @Override public void onAppPrivateCommand(String action, Bundle data) {
                        history.add(action + data.getInt("n"));
                    }
                    @Override public void onTune(Uri uri) { history.add("tune " + uri); }
                    @Override public void onStartRecording(Uri program) { history.add("start"); }
                    @Override public void onStopRecording() { history.add("stop"); }
                    @Override public void onRelease() { history.add("released"); }
                };
                recorder.notifyError(1234);
                return recorder;
            }
        };
        context = new ContextWrapper(null) {
            @Override public String getPackageName() { return "test.tv"; }
            @Override public Object getSystemService(String name) { return null; }
            @Override public PackageManager getPackageManager() {
                return new PackageManager() {
                    @Override public List<ResolveInfo> queryIntentServices(Intent intent, int flags) {
                        assertEquals(TvInputService.SERVICE_INTERFACE, intent.getAction());
                        assertEquals("test.tv", intent.getPackage());
                        return Collections.singletonList(provider);
                    }
                };
            }
            @Override public boolean bindService(Intent intent, ServiceConnection conn, int flags) {
                assertEquals(INPUT, intent.getComponent().flattenToShortString());
                connection = conn;
                conn.onServiceConnected(intent.getComponent(), service.onBind(intent));
                return true;
            }
            @Override public void unbindService(ServiceConnection conn) {
                assertSame(connection, conn);
                unbound++;
            }
        };
        client = new TvRecordingClient(context, null, new TvRecordingClient.RecordingCallback() {
            @Override public void onConnectionFailed(String id) { history.add("failed " + id); }
            @Override public void onDisconnected(String id) { history.add("lost " + id); }
            @Override public void onError(int code) { history.add("error " + code); }
            @Override public void onTuned(Uri uri) { history.add("ready " + uri); }
            @Override public void onRecordingStopped(Uri uri) { history.add("saved " + uri); }
        }, handler);
    }

    @Override protected void tearDown() { client.release(); }

    private void drain() {
        while (!queue.isEmpty()) queue.remove().run();
    }

    private static void expect(Class<? extends RuntimeException> type, Runnable work) {
        try {
            work.run();
            fail("Expected " + type.getName());
        } catch (RuntimeException error) {
            if (!type.isInstance(error)) throw error;
        }
    }

    public void testRecordingSequenceAndQueuedNotifications() {
        Uri first = Uri.parse("content://tv/1");
        Uri last = Uri.parse("content://tv/2");
        client.tune(INPUT, first);
        Bundle args = new Bundle();
        args.putInt("n", 4);
        client.sendAppPrivateCommand("test.tv.command", args);
        args.putInt("n", 5);
        client.tune(INPUT, last);
        assertTrue(history.isEmpty());
        drain();
        assertEquals(Arrays.asList("test.tv.command4", "tune " + last, "error 0"), history);
        expect(IllegalStateException.class, () -> client.startRecording(null));
        history.clear();
        recorder.notifyTuned(first);
        recorder.notifyTuned(last);
        recorder.notifyTuned(last);
        drain();
        assertEquals(Collections.singletonList("ready " + last), history);
        client.startRecording(null);
        expect(IllegalStateException.class, () -> client.tune(INPUT, first));
        expect(UnsupportedOperationException.class, client::pauseRecording);
        client.stopRecording();
        expect(IllegalStateException.class, client::resumeRecording);
        recorder.notifyRecordingStopped(first);
        recorder.notifyRecordingStopped(first);
        drain();
        assertEquals(Arrays.asList("ready " + last, "start", "stop", "saved " + first), history);
        history.clear();
        recorder.notifyError(1);
        client.release();
        client.release();
        recorder.notifyError(2);
        drain();
        assertEquals(Collections.singletonList("released"), history);
        assertEquals(1, unbound);
    }

    public void testMissingServiceCancellationAndDisconnect() {
        Uri channel = Uri.parse("content://tv/1");
        client.tune("missing", channel);
        client.tune("latest", channel);
        assertTrue(history.isEmpty());
        drain();
        assertEquals(Collections.singletonList("failed latest"), history);
        history.clear();
        client.tune(INPUT, channel);
        client.release();
        drain();
        assertNull(recorder);
        assertEquals(1, unbound);
        client.tune(INPUT, channel);
        drain();
        history.clear();
        connection.onServiceDisconnected(ComponentName.unflattenFromString(INPUT));
        drain();
        assertEquals(Arrays.asList("released", "lost " + INPUT), history);
        assertEquals(2, unbound);
    }

    public void testInvalidRequestsAndUntrustedProviders() {
        expect(IllegalArgumentException.class, () -> client.tune(null, null));
        expect(IllegalArgumentException.class, () -> client.sendAppPrivateCommand("", null));
        expect(IllegalArgumentException.class, () -> client.setTvInteractiveAppView(null, "id"));
        expect(IllegalStateException.class, client::pauseRecording);
        expect(IllegalStateException.class, client::resumeRecording);
        TvInputManager manager = new TvInputManager(context);
        expect(NullPointerException.class, () -> manager.getInputState(null));
        expect(NullPointerException.class, () -> manager.isRatingBlocked(null));
        expect(NullPointerException.class, () -> manager.updateTvInputInfo(null));
        expect(NullPointerException.class, () -> manager.registerCallback(null, handler));
        expect(NullPointerException.class, () -> new TvAdManager().registerCallback(null,
                new TvAdManager.TvAdServiceCallback() {}));
        expect(NullPointerException.class, () -> new TvInteractiveAppManager().unregisterCallback(null));
        provider.serviceInfo.permission = null;
        assertTrue(manager.getTvInputList().isEmpty());
        assertEquals(TvInputManager.INPUT_STATE_DISCONNECTED, manager.getInputState(INPUT));
        client.tune(INPUT, Uri.parse("content://tv/1"));
        drain();
        assertEquals(Collections.singletonList("failed " + INPUT), history);
        assertNull(connection);
        provider.serviceInfo.permission = "android.permission.BIND_TV_INPUT";
        provider.serviceInfo.packageName = "other.tv";
        assertTrue(manager.getTvInputList().isEmpty());
    }

    public void testParentalControlsReadLocalState() throws Exception {
        File state = File.createTempFile("tv-input", ".xml");
        try {
            TvInputManager manager = new TvInputManager(context, state);
            assertFalse(manager.isParentalControlsEnabled());
            assertTrue(manager.getBlockedRatings().isEmpty());
            try (FileWriter out = new FileWriter(state)) {
                out.write("<tv-input-manager-state><parental-controls enabled='true'/>"
                        + "<blocked-ratings><rating string='tv/example/PG/V'/></blocked-ratings>"
                        + "</tv-input-manager-state>");
            }
            assertTrue(manager.isParentalControlsEnabled());
            assertTrue(manager.isRatingBlocked(TvContentRating.unflattenFromString("tv/example/PG/L/V")));
            assertFalse(manager.isRatingBlocked(TvContentRating.unflattenFromString("tv/example/PG/L")));
            manager.getBlockedRatings().clear();
            assertEquals(1, manager.getBlockedRatings().size());
            try (FileWriter out = new FileWriter(state)) {
                out.write("<tv-input-manager-state><parental-controls enabled='false'/>"
                        + "</tv-input-manager-state>");
            }
            assertFalse(manager.isParentalControlsEnabled());
            assertTrue(manager.getBlockedRatings().isEmpty());
        } finally {
            state.delete();
        }
    }

    public void testBrowsableChannelRequestTargetsMatchingReceiver() {
        List<ResolveInfo> receivers = new ArrayList<>();
        List<Intent> sent = new ArrayList<>();
        Context caller = new ContextWrapper(context) {
            @Override public Object getSystemService(String name) {
                assertEquals(Context.TV_INPUT_SERVICE, name);
                return new TvInputManager(this);
            }
            @Override public PackageManager getPackageManager() {
                return new PackageManager() {
                    @Override public List<ResolveInfo> queryBroadcastReceivers(Intent intent, int flags) {
                        assertEquals(TvContract.ACTION_CHANNEL_BROWSABLE_REQUESTED, intent.getAction());
                        return receivers;
                    }
                };
            }
            @Override public void sendBroadcast(Intent request) { sent.add(request); }
        };
        TvContract.requestChannelBrowsable(caller, 5);
        assertTrue(sent.isEmpty());
        ResolveInfo receiver = new ResolveInfo();
        receiver.activityInfo.packageName = "test.launcher";
        receivers.add(receiver);
        TvContract.requestChannelBrowsable(caller, 0x100000002L);
        assertEquals(1, sent.size());
        assertEquals("test.launcher", sent.get(0).getPackage());
        assertEquals("test.tv", sent.get(0).getStringExtra(TvContract.EXTRA_PACKAGE_NAME));
        assertEquals(0x100000002L, sent.get(0).getLongExtra(TvContract.EXTRA_CHANNEL_ID, -1));
    }

    public void testCatalogRefreshAndIdentityUnregister() {
        TvServiceConnection.Catalog<String, TvInputManager.TvInputCallback> catalog =
                new TvServiceConnection.Catalog<>(TvInputService.class,
                        (ctx, name) -> name.flattenToShortString(),
                        TvInputManager.TvInputCallback::onInputAdded,
                        TvInputManager.TvInputCallback::onInputRemoved);
        assertEquals(Collections.singletonList(INPUT), catalog.list(context));
        TvInputManager.TvInputCallback callback = new TvInputManager.TvInputCallback() {
            @Override public void onInputRemoved(String id) { history.add("-" + id); }
            @Override public void onInputAdded(String id) { history.add("+" + id); }
        };
        catalog.callbacks.add(callback, handler::post);
        provider.serviceInfo.enabled = false;
        assertTrue(catalog.list(context).isEmpty());
        provider.serviceInfo.enabled = true;
        assertEquals(Collections.singletonList(INPUT), catalog.list(context));
        assertTrue(history.isEmpty());
        drain();
        assertEquals(Arrays.asList("-" + INPUT, "+" + INPUT), history);
        catalog.callbacks.remove(callback);
        provider.serviceInfo.enabled = false;
        assertTrue(catalog.list(context).isEmpty());
        drain();
        assertEquals(2, history.size());
    }
}
