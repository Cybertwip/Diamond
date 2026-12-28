// SPDX-License-Identifier: GPL-3.0-only
package android.media.tv;

import android.app.ActivityThread;
import android.app.Service;
import android.app.SystemServiceRegistry;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.content.res.Resources;
import android.content.res.TypedArray;
import android.content.res.XmlResourceParser;
import android.media.tv.ad.TvAdManager;
import android.media.tv.ad.TvAdService;
import android.media.tv.ad.TvAdView;
import android.media.tv.interactive.AppLinkInfo;
import android.media.tv.interactive.TvInteractiveAppManager;
import android.media.tv.interactive.TvInteractiveAppService;
import android.media.tv.interactive.TvInteractiveAppView;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import android.os.Parcel;
import android.util.AttributeSet;
import android.view.KeyEvent;
import android.view.Surface;

import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import junit.framework.TestCase;

public class TvViewTest extends TestCase {
    private final List<String> history = new ArrayList<>();
    private final List<Runnable> callbacks = new ArrayList<>();
    private TvInputService.Session input;
    private TvInteractiveAppService.Session app;
    private TvAdService.Session ad;
    private Context context;
    private Handler main;
    private TvView video;
    private TvAdView advertising;
    private TvInteractiveAppView interactive;
    private int unbound;
    private boolean invalidMetadata;

    private final class Tuner extends TvInputService {
        @Override public Session onCreateSession(String id) {
            input = new Session(context) {
                @Override public boolean onSetSurface(Surface surface) { return true; }
                @Override public void onSetCaptionEnabled(boolean enabled) { history.add("cc " + enabled); }
                @Override public void onSetStreamVolume(float volume) { history.add("volume " + volume); }
                @Override public void onRelease() { history.add("released"); }
                @Override public boolean onTune(Uri uri) {
                    history.add("tune " + uri);
                    notifyTuned(uri);
                    return true;
                }
                @Override public boolean onSelectTrack(int type, String trackId) {
                    notifyTrackSelected(type, trackId);
                    return true;
                }
                @Override public void onRequestBroadcastInfo(BroadcastInfoRequest request) {
                    history.add("request " + request.getRequestId());
                    notifyBroadcastInfoResponse(new TsResponse(request.getRequestId(), 1,
                            BroadcastInfoResponse.RESPONSE_RESULT_OK, "shared"));
                }
                @Override public void onTvAdSessionData(String type, Bundle data) {
                    history.add("to input " + type + data.getInt("n"));
                }
            };
            return input;
        }
    }

    private final class Interactive extends TvInteractiveAppService {
        @Override public void onRegisterAppLinkInfo(AppLinkInfo link) {
            history.add("registered " + link.getUri());
        }
        @Override public void onUnregisterAppLinkInfo(AppLinkInfo link) {
            history.add("unregistered " + link.getUri());
        }
        @Override public Session onCreateSession(String id, int type) {
            app = new Session(context) {
                @Override public boolean onSetSurface(Surface surface) { return true; }
                @Override public void onRelease() { history.add("app released"); }
                @Override public void onVideoAvailable() { history.add("video"); }
                @Override public void onBroadcastInfoResponse(BroadcastInfoResponse response) {
                    history.add("reply " + response.getRequestId());
                }
                @Override public void onStreamVolume(float volume) { history.add("app " + volume); }
            };
            app.requestStreamVolume();
            return app;
        }
    }

    private final class Advertising extends TvAdService {
        @Override public void onAppLinkCommand(Bundle command) {
            history.add("ad link " + command.getInt("value"));
        }
        @Override public Session onCreateSession(String id, String type) {
            ad = new Session(context) {
                @Override public boolean onSetSurface(Surface surface) { return true; }
                @Override public void onRelease() { history.add("ad released"); }
                @Override public void onCurrentChannelUri(Uri uri) { history.add("ad " + uri); }
                @Override public void onTvInputSessionData(String name, Bundle data) {
                    history.add("to ad " + name + data.getInt("n"));
                }
            };
            ad.requestCurrentChannelUri();
            return ad;
        }
    }

    @Override protected void setUp() {
        String lib = System.getProperty("atl.activity.native");
        if (lib != null) System.load(lib);
        if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
        main = new Handler(Looper.getMainLooper());
        context = new ContextWrapper(ActivityThread.currentApplication()) {
            @Override public String getPackageName() { return "test.tv"; }
            @Override public PackageManager getPackageManager() {
                return new PackageManager() {
                    @Override public List<ResolveInfo> queryIntentServices(Intent intent, int flags) {
                        String name, permission, metadata;
                        switch (intent.getAction()) {
                            case TvInputService.SERVICE_INTERFACE:
                                name = "Tuner";
                                permission = "BIND_TV_INPUT";
                                metadata = TvInputService.SERVICE_META_DATA;
                                break;
                            case TvInteractiveAppService.SERVICE_INTERFACE:
                                name = "Interactive";
                                permission = "BIND_TV_INTERACTIVE_APP";
                                metadata = TvInteractiveAppService.SERVICE_META_DATA;
                                break;
                            case TvAdService.SERVICE_INTERFACE:
                                name = "Advertising";
                                permission = "BIND_TV_AD_SERVICE";
                                metadata = TvAdService.SERVICE_META_DATA;
                                break;
                            default: return Collections.emptyList();
                        }
                        ResolveInfo result = new ResolveInfo();
                        result.serviceInfo = new ServiceInfo() {
                            @Override public XmlResourceParser loadXmlMetaData(PackageManager pm, String key) {
                                String tag = TvInputService.SERVICE_META_DATA.equals(key) ? "tv-input"
                                        : TvAdService.SERVICE_META_DATA.equals(key) ? "tv-ad-service"
                                        : "tv-interactive-app";
                                return (XmlResourceParser) Proxy.newProxyInstance(
                                        XmlResourceParser.class.getClassLoader(),
                                        new Class<?>[]{XmlResourceParser.class}, (obj, method, args) -> {
                                            switch (method.getName()) {
                                                case "next": return XmlResourceParser.START_TAG;
                                                case "getName": return invalidMetadata ? "other" : tag;
                                                case "close": return null;
                                                default: throw new AssertionError(method);
                                            }
                                        });
                            }
                        };
                        result.serviceInfo.applicationInfo = new ApplicationInfo();
                        result.serviceInfo.applicationInfo.packageName = "test.tv";
                        result.serviceInfo.name = "test.tv." + name;
                        result.serviceInfo.packageName = "test.tv";
                        result.serviceInfo.permission = "android.permission." + permission;
                        result.serviceInfo.metaData = new Bundle();
                        result.serviceInfo.metaData.putInt(metadata, 1);
                        return Collections.singletonList(result);
                    }
                    @Override public Resources getResourcesForApplication(ApplicationInfo app) {
                        Resources base = context.getResources();
                        return new Resources(base.getAssets(), base.getDisplayMetrics(), base.getConfiguration()) {
                            @Override public TypedArray obtainAttributes(AttributeSet attrs, int[] ids) {
                                return new TypedArray(this) {
                                    @Override public CharSequence[] getTextArray(int index) {
                                        return new CharSequence[]{"HBBTV"};
                                    }
                                    @Override public String getString(int index) { return null; }
                                    @Override public boolean getBoolean(int index, boolean def) { return true; }
                                    @Override public int getInt(int index, int def) { return 2; }
                                };
                            }
                        };
                    }
                };
            }
            @Override public boolean bindService(Intent intent, ServiceConnection conn, int flags) {
                Service service;
                switch (intent.getAction()) {
                    case TvInputService.SERVICE_INTERFACE: service = new Tuner(); break;
                    case TvInteractiveAppService.SERVICE_INTERFACE: service = new Interactive(); break;
                    case TvAdService.SERVICE_INTERFACE: service = new Advertising(); break;
                    default: return false;
                }
                conn.onServiceConnected(intent.getComponent(), service.onBind(intent));
                return true;
            }
            @Override public void unbindService(ServiceConnection conn) { unbound++; }
        };
        video = new TvView(context);
    }

    @Override protected void tearDown() {
        if (video != null) video.reset();
        if (advertising != null) advertising.reset();
        if (interactive != null) interactive.reset();
    }

    private void drain() throws Exception {
        Method next = MessageQueue.class.getDeclaredMethod("next");
        next.setAccessible(true);
        boolean[] done = {false};
        main.post(() -> main.post(() -> done[0] = true));
        Runnable timeout = () -> fail("TV callback timeout");
        main.postDelayed(timeout, 10000);
        try {
            while (!done[0]) {
                Message message = (Message) next.invoke(Looper.myQueue());
                message.getTarget().dispatchMessage(message);
            }
        } finally {
            main.removeCallbacks(timeout);
        }
    }

    public void testManagerAvailabilityAndAppLinks() throws Exception {
        assertEquals(Context.TV_AD_SERVICE, SystemServiceRegistry.getSystemServiceName(TvAdManager.class));
        assertEquals(Context.TV_INTERACTIVE_APP_SERVICE,
                SystemServiceRegistry.getSystemServiceName(TvInteractiveAppManager.class));
        Context host = ActivityThread.currentApplication();
        assertNull(host.getSystemService(TvAdManager.class));
        assertNull(host.getSystemService(TvInteractiveAppManager.class));
        invalidMetadata = true;
        assertNull(TvAdManager.forContext(context));
        assertNull(TvInteractiveAppManager.forContext(context));
        invalidMetadata = false;
        TvAdManager ads = TvAdManager.forContext(context);
        TvInteractiveAppManager apps = TvInteractiveAppManager.forContext(context);
        assertNotNull(ads);
        assertNotNull(apps);
        String adId = ads.getTvAdServiceList().get(0).getId();
        String appId = apps.getTvInteractiveAppServiceList().get(0).getId();
        assertEquals("test.tv/.Advertising", adId);
        assertEquals("test.tv/.Interactive", appId);
        Bundle command = new Bundle();
        command.putInt("value", 9);
        ads.sendAppLinkCommand(adId, command);
        command.clear();
        AppLinkInfo link = new AppLinkInfo("test.tv", "test.tv.Activity", "content://tv/link");
        apps.registerAppLinkInfo(appId, link);
        apps.unregisterAppLinkInfo(appId, link);
        drain();
        assertEquals(Arrays.asList("ad link 9", "registered content://tv/link",
                "unregistered content://tv/link"), history);
        assertEquals(3, unbound);
    }

    public void testInputInfoParcelLabelsAndUpdates() throws Exception {
        TvInputManager manager = new TvInputManager(context);
        String id = "test.tv/.Tuner";
        TvInputInfo info = manager.getTvInputInfo(id);
        assertNotNull(info);
        assertEquals(2, info.getTunerCount());
        assertTrue(info.canPauseRecording());
        Parcel parcel = Parcel.obtain();
        try {
            info.writeToParcel(parcel, 0);
            parcel.setDataPosition(0);
            TvInputInfo copy = TvInputInfo.CREATOR.createFromParcel(parcel);
            assertEquals("test.tv.Tuner", copy.getServiceInfo().name);
            assertEquals(id, copy.getId());
        } finally {
            parcel.recycle();
        }
        String hidden = "atl.settings.secure.tv_input_hidden_inputs";
        String labels = "atl.settings.secure.tv_input_custom_labels";
        String oldHidden = System.getProperty(hidden), oldLabels = System.getProperty(labels);
        try {
            System.setProperty(hidden, "other:" + Uri.encode(id));
            System.setProperty(labels, Uri.encode(id) + "," + Uri.encode("HD, 2:1"));
            assertTrue(info.isHidden(context));
            assertEquals("HD, 2:1", info.loadCustomLabel(context));
        } finally {
            if (oldHidden == null) System.clearProperty(hidden);
            else System.setProperty(hidden, oldHidden);
            if (oldLabels == null) System.clearProperty(labels);
            else System.setProperty(labels, oldLabels);
        }
        TvInputManager.TvInputCallback callback = new TvInputManager.TvInputCallback() {
            @Override public void onTvInputInfoUpdated(TvInputInfo updated) {
                history.add(updated.getId() + " " + updated.getTunerCount());
            }
        };
        manager.registerCallback(callback, main);
        TvInputInfo updated = new TvInputInfo.Builder(context,
                android.content.ComponentName.unflattenFromString(id)).setTunerCount(3).build();
        manager.updateTvInputInfo(updated);
        assertTrue(history.isEmpty());
        drain();
        assertEquals(Collections.singletonList(id + " 3"), history);
        manager.unregisterCallback(callback);
        manager.updateTvInputInfo(info);
        drain();
        assertEquals(1, history.size());
    }

    public void testInputMetadataAndReset() throws Exception {
        video.setCallback(new TvView.TvInputCallback() {
            @Override public void onConnectionFailed(String id) { history.add("failed " + id); }
            @Override public void onTuned(String id, Uri uri) { history.add(id + " " + uri); }
            @Override public void onVideoSizeChanged(String id, int width, int height) {
                history.add(width + "x" + height);
            }
        });
        Uri channel = Uri.parse("content://tv/1");
        assertNull(video.getTracks(TvTrackInfo.TYPE_VIDEO));
        video.tune("missing", channel);
        video.tune("test.tv/.Tuner", channel);
        video.setCaptionEnabled(true);
        video.setStreamVolume(.25f);
        drain();
        assertEquals(Arrays.asList("volume 0.25", "cc true", "tune " + channel,
                "test.tv/.Tuner " + channel), history);
        history.clear();
        List<TvTrackInfo> tracks = new ArrayList<>();
        tracks.add(new TvTrackInfo.Builder(TvTrackInfo.TYPE_VIDEO, "v")
                .setVideoWidth(640).setVideoHeight(480).build());
        input.notifyTracksChanged(tracks);
        tracks.clear();
        drain();
        assertEquals(1, video.getTracks(TvTrackInfo.TYPE_VIDEO).size());
        video.selectTrack(TvTrackInfo.TYPE_VIDEO, "v");
        video.selectTrack(TvTrackInfo.TYPE_VIDEO, "missing");
        drain();
        assertEquals("v", video.getSelectedTrack(TvTrackInfo.TYPE_VIDEO));
        assertEquals(Collections.singletonList("640x480"), history);
        input.notifyTuned(channel);
        video.reset();
        drain();
        assertNull(video.getSelectedTrack(TvTrackInfo.TYPE_VIDEO));
        assertEquals(Arrays.asList("640x480", "released"), history);
        assertEquals(1, unbound);
        video.timeShiftPlay("missing", channel);
        drain();
        assertEquals("failed missing", history.get(2));
    }

    public void testLinkedViewsAndExecutorCancellation() throws Exception {
        interactive = new TvInteractiveAppView(context);
        advertising = new TvAdView(context);
        interactive.setCallback(callbacks::add, new TvInteractiveAppView.TvInteractiveAppCallback() {
            @Override public void onRequestStreamVolume(String id) {
                assertEquals("test.tv/.Interactive", id);
                interactive.sendStreamVolume(.5f);
            }
        });
        advertising.setCallback(callbacks::add, new TvAdView.TvAdCallback() {
            @Override public void onRequestCurrentChannelUri(String id) {
                assertEquals("test.tv/.Advertising", id);
                advertising.sendCurrentChannelUri(Uri.parse("content://tv/2"));
            }
        });
        assertFalse(advertising.setTvView(video));
        video.tune("test.tv/.Tuner", Uri.parse("content://tv/1"));
        interactive.prepareInteractiveApp("test.tv/.Interactive", 1);
        advertising.prepareAdService("test.tv/.Advertising", "video");
        drain();
        assertEquals(2, callbacks.size());
        history.clear();
        while (!callbacks.isEmpty()) callbacks.remove(0).run();
        assertEquals(Arrays.asList("app 0.5", "ad content://tv/2"), history);
        assertEquals(1, interactive.setTvView(video));
        assertTrue(advertising.setTvView(video));
        history.clear();
        input.notifyVideoAvailable();
        drain();
        assertTrue(history.isEmpty());
        video.setInteractiveAppNotificationEnabled(true);
        input.notifyVideoAvailable();
        app.requestBroadcastInfo(new TsRequest(8, BroadcastInfoRequest.REQUEST_OPTION_ONESHOT, 0));
        drain();
        assertEquals(Arrays.asList("video", "request 8", "reply 8"), history);
        history.clear();
        Bundle data = new Bundle();
        data.putInt("n", 5);
        input.sendTvInputSessionData("request", data);
        ad.sendTvAdSessionData("reply", data);
        data.clear();
        drain();
        assertEquals(Arrays.asList("to ad request5", "to input reply5"), history);
        assertTrue(advertising.setTvView(null));
        assertFalse(advertising.setTvView(null));
        assertEquals(3, interactive.setTvView(null));
        ad.requestCurrentChannelUri();
        app.requestStreamVolume();
        drain();
        advertising.clearCallback();
        interactive.reset();
        assertEquals(2, callbacks.size());
        while (!callbacks.isEmpty()) callbacks.remove(0).run();
        assertEquals(Arrays.asList("to ad request5", "to input reply5", "app released"), history);
    }

    public void testServiceSurfaceValidationAndUnhandledKey() throws Exception {
        advertising = new TvAdView(context);
        advertising.prepareAdService("test.tv/.Advertising", "video");
        drain();
        assertFalse(ad.isMediaViewEnabled());
        ad.setMediaViewEnabled(true);
        assertTrue(ad.isMediaViewEnabled());
        try {
            ad.layoutSurface(10, 0, 3, 1);
            fail("Inverted surface bounds");
        } catch (IllegalArgumentException expected) {}
        KeyEvent key = new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_DPAD_CENTER);
        TvAdView.OnUnhandledInputEventListener listener = event -> event == key;
        advertising.setOnUnhandledInputEventListener(listener);
        assertSame(listener, advertising.getOnUnhandledInputEventListener());
        assertTrue(advertising.dispatchUnhandledInputEvent(key));
        advertising.clearOnUnhandledInputEventListener();
        assertFalse(advertising.dispatchUnhandledInputEvent(key));
        advertising.reset();
        drain();
        assertEquals(1, unbound);
    }
}
