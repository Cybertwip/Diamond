package android.media.tv.interactive;

import android.app.ActivityThread;
import android.content.Context;
import android.media.tv.TvServiceConnection;
import android.os.Bundle;

import java.util.ArrayList;
import java.util.List;
import java.util.WeakHashMap;
import java.util.Objects;
import java.util.concurrent.Executor;

public final class TvInteractiveAppManager {
    private final Context context;

    public TvInteractiveAppManager() { this(null); }

    private TvInteractiveAppManager(Context context) { this.context = context; }

    private Context context() {
        return context == null ? ActivityThread.currentApplication() : context;
    }

    /** @hide Only offer the manager for a local provider with valid service metadata. */
    public static TvInteractiveAppManager forContext(Context context) {
        TvInteractiveAppManager manager = new TvInteractiveAppManager(context);
        return manager.getTvInteractiveAppServiceList().isEmpty() ? null : manager;
    }

    private static final WeakHashMap<TvInteractiveAppManager, Boolean> listeners = new WeakHashMap<>();
    private final TvServiceConnection.Catalog<TvInteractiveAppServiceInfo, TvInteractiveAppCallback> services =
            new TvServiceConnection.Catalog<>(TvInteractiveAppService.class, TvInteractiveAppServiceInfo::new,
                    TvInteractiveAppCallback::onInteractiveAppServiceAdded,
                    TvInteractiveAppCallback::onInteractiveAppServiceRemoved);

    public List<TvInteractiveAppServiceInfo> getTvInteractiveAppServiceList() {
        return services.list(context());
    }

    public void registerCallback(Executor executor, TvInteractiveAppCallback callback) {
        Objects.requireNonNull(callback);
        Objects.requireNonNull(executor);
        getTvInteractiveAppServiceList();
        services.callbacks.add(callback, executor);
        synchronized (listeners) {
            listeners.put(this, Boolean.TRUE);
        }
    }

    public void unregisterCallback(TvInteractiveAppCallback callback) {
        services.callbacks.remove(callback);
    }

    static void stateChanged(String serviceId, int type, int state, int error) {
        List<TvInteractiveAppManager> snapshot;
        synchronized (listeners) {
            snapshot = new ArrayList<>(listeners.keySet());
        }
        for (TvInteractiveAppManager manager : snapshot) {
            if (manager.services.contains(serviceId)) {
                manager.services.callbacks.dispatch(
                        cb -> cb.onTvInteractiveAppServiceStateChanged(serviceId, type, state, error));
            }
        }
    }

    public void sendAppLinkCommand(String serviceId, Bundle command) {
        Bundle copy = new Bundle(command);
        TvServiceConnection.send(context(), TvInteractiveAppService.class,
                serviceId, service -> service.onAppLinkCommand(copy));
    }

    public List<AppLinkInfo> getAppLinkInfoList() { return new java.util.ArrayList<>(); }

    public void registerAppLinkInfo(String serviceId, AppLinkInfo link) {
        Objects.requireNonNull(link);
        TvServiceConnection.send(context(), TvInteractiveAppService.class,
                serviceId, service -> service.onRegisterAppLinkInfo(link));
    }

    public void unregisterAppLinkInfo(String serviceId, AppLinkInfo link) {
        Objects.requireNonNull(link);
        TvServiceConnection.send(context(), TvInteractiveAppService.class,
                serviceId, service -> service.onUnregisterAppLinkInfo(link));
    }

    public static final String ACTION_APP_LINK_COMMAND = "android.media.tv.interactive.action.APP_LINK_COMMAND";
    public static final String APP_LINK_KEY_BACK_URI = "back_uri";
    public static final String APP_LINK_KEY_CLASS_NAME = "class_name";
    public static final String APP_LINK_KEY_COMMAND_TYPE = "command_type";
    public static final String APP_LINK_KEY_PACKAGE_NAME = "package_name";
    public static final String APP_LINK_KEY_SERVICE_ID = "service_id";
    public static final int ERROR_BLOCKED = 5; // 0x5;
    public static final int ERROR_ENCRYPTED = 6; // 0x6;
    public static final int ERROR_NONE = 0; // 0x0;
    public static final int ERROR_NOT_SUPPORTED = 2; // 0x2;
    public static final int ERROR_RESOURCE_UNAVAILABLE = 4; // 0x4;
    public static final int ERROR_UNKNOWN = 1; // 0x1;
    public static final int ERROR_UNKNOWN_CHANNEL = 7; // 0x7;
    public static final int ERROR_WEAK_SIGNAL = 3; // 0x3;
    public static final String INTENT_KEY_BI_INTERACTIVE_APP_TYPE = "bi_interactive_app_type";
    public static final String INTENT_KEY_BI_INTERACTIVE_APP_URI = "bi_interactive_app_uri";
    public static final String INTENT_KEY_CHANNEL_URI = "channel_uri";
    public static final String INTENT_KEY_COMMAND_TYPE = "command_type";
    public static final String INTENT_KEY_INTERACTIVE_APP_SERVICE_ID = "interactive_app_id";
    public static final String INTENT_KEY_TV_INPUT_ID = "tv_input_id";
    public static final int INTERACTIVE_APP_STATE_ERROR = 3; // 0x3;
    public static final int INTERACTIVE_APP_STATE_RUNNING = 2; // 0x2;
    public static final int INTERACTIVE_APP_STATE_STOPPED = 1; // 0x1;
    public static final int SERVICE_STATE_ERROR = 4; // 0x4;
    public static final int SERVICE_STATE_PREPARING = 2; // 0x2;
    public static final int SERVICE_STATE_READY = 3; // 0x3;
    public static final int SERVICE_STATE_UNREALIZED = 1; // 0x1;
    public static final int TELETEXT_APP_STATE_ERROR = 3; // 0x3;
    public static final int TELETEXT_APP_STATE_HIDE = 2; // 0x2;
    public static final int TELETEXT_APP_STATE_SHOW = 1; // 0x1;

    public abstract static class TvInteractiveAppCallback {
        public TvInteractiveAppCallback()  {}
        public void onInteractiveAppServiceAdded(String arg0) {  }
        public void onInteractiveAppServiceRemoved(String arg0) {  }
        public void onInteractiveAppServiceUpdated(String arg0) {  }
        public void onTvInteractiveAppServiceStateChanged(String arg0, int arg1, int arg2, int arg3) {  }
    }
}
