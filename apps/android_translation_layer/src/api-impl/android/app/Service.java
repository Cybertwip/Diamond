package android.app;

import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.IBinder;

public abstract class Service extends ContextWrapper implements android.content.ComponentCallbacks2 {

	private int notification_id;

	public Service() {
		super(null);
	}

	public void onCreate() {
		System.out.println("Service.onCreate() called");
	}

	public void onDestroy() {
		System.out.println("Service.onDestroy() called");
	}

	public abstract IBinder onBind(Intent intent);

	public static final int START_CONTINUATION_MASK = 0xf;
	public static final int START_STICKY_COMPATIBILITY = 0;
	public static final int START_STICKY = 1;
	public static final int START_NOT_STICKY = 2;
	public static final int START_REDELIVER_INTENT = 3;
	public static final int START_FLAG_REDELIVERY = 0x0001;
	public static final int START_FLAG_RETRY = 0x0002;

	/**
	 * @deprecated Implement {@link #onStartCommand(Intent, int, int)} instead.
	 */
	@Deprecated
	public void onStart(Intent intent, int startId) {
	}

	/* AOSP Service.onStartCommand(): the old onStart() of apps that have not moved on gets the start; the service is
	 * sticky, as a service of an app of the target SDK of today (START_STICKY_COMPATIBILITY is for apps before ECLAIR) */
	public int onStartCommand(Intent intent, int flags, int startId) {
		android.util.Log.d("Service", "Service.onStartCommand(" + intent + ", " + flags + ", " + startId + ") called");
		onStart(intent, startId);
		return START_STICKY;
	}

	public static final int STOP_FOREGROUND_LEGACY = 0;
	public static final int STOP_FOREGROUND_REMOVE = 1 << 0;
	public static final int STOP_FOREGROUND_DETACH = 1 << 1;

	/* the foreground services of the app (ActiveServices); while there are any, the app keeps running when
	 * its window is closed, as an Android app's process keeps running for its foreground service */
	private static int foreground_services = 0;
	private volatile boolean foreground;
	private int manifestForegroundTypes;
	private volatile int foregroundType;

	/** @hide Installed by ATLLoadedApp before the service receives onCreate. */
	public final void atlSetManifestForegroundTypes(int types) { manifestForegroundTypes = types; }

	/** @hide ActiveServices reports foreground state separately from the service type. */
	public final boolean atlIsForeground() { return foreground; }

	/* AOSP Service.startForeground(): ActiveServices.setServiceForegroundInnerLocked() posts the notification
	 * (ServiceRecord.postNotification()); a new id replaces the notification of the old one */
	public final void startForeground(int id, Notification notification) {
		startForeground(id, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MANIFEST);
	}

	public final void startForeground(int id, Notification notification, int foregroundServiceType) {
		android.util.Log.d("Service", "startForeground(" + id + ", " + notification + ") called");
		if (notification == null)
			throw new IllegalArgumentException("null notification");
		int type = foregroundServiceType == ServiceInfo.FOREGROUND_SERVICE_TYPE_MANIFEST
		    ? manifestForegroundTypes : foregroundServiceType;
		if ((type & ~manifestForegroundTypes) != 0)
			throw new IllegalArgumentException("foregroundServiceType");
		NotificationManager notificationManager = new NotificationManager();
		if (foreground && notification_id != id)
			notificationManager.cancel(notification_id);
		this.notification_id = id;
		notification.flags |= Notification.FLAG_FOREGROUND_SERVICE; // AOSP ActiveServices.setServiceForegroundInnerLocked()
		notificationManager.notify(id, notification);
		foregroundType = type;
		setForeground(true);
	}

	@Deprecated
	public final void stopForeground(boolean removeNotification) {
		stopForeground(removeNotification ? STOP_FOREGROUND_REMOVE : STOP_FOREGROUND_LEGACY);
	}

	/* AOSP Service.stopForeground(int): the notification stays unless STOP_FOREGROUND_REMOVE */
	public final void stopForeground(int notificationBehavior) {
		android.util.Log.d("Service", "stopForeground(" + notificationBehavior + ") called");
		if ((notificationBehavior & STOP_FOREGROUND_REMOVE) != 0)
			new NotificationManager().cancel(notification_id);
		if ((notificationBehavior & (STOP_FOREGROUND_REMOVE | STOP_FOREGROUND_DETACH)) != 0)
			notification_id = 0; // the service no longer owns the notification (ServiceRecord.foregroundId)
		setForeground(false);
	}

	public final int getForegroundServiceType() {
		return foreground ? foregroundType : ServiceInfo.FOREGROUND_SERVICE_TYPE_NONE;
	}

	private void setForeground(boolean foreground) {
		if (this.foreground == foreground)
			return;
		this.foreground = foreground;
		synchronized (Service.class) {
			foreground_services += foreground ? 1 : -1;
			nativeSetForegroundServices(foreground_services);
		}
	}

	private static native void nativeSetForegroundServices(int count);

	public Application getApplication() {
		return this.get_atl_loaded_app().getApplication();
	}

	/* AOSP Service.stopSelf(): ActivityManager.stopServiceToken(), see ATLLoadedApp.stopServiceToken() */
	public void stopSelf(int startId) {
		stopSelfResult(startId);
	}

	public void stopSelf() {
		stopSelf(-1);
	}

	public boolean stopSelfResult(int startId) {
		return get_atl_loaded_app().stopServiceToken(this, startId);
	}

	/* ActiveServices.bringDownServiceLocked(): the service stops being a foreground service and its notification
	 * goes (unless stopForeground() detached it), then ActivityThread.handleStopService() calls onDestroy() */
	public final void atl_destroy() {
		if (notification_id != 0) {
			new NotificationManager().cancel(notification_id);
			notification_id = 0;
		}
		setForeground(false);
		onDestroy();
	}

	public boolean onUnbind(Intent intent) {
		return false;
	}

	public void attachBaseContext(Context newBase) {
		super.attachBaseContext(newBase);
		System.out.println("Service.attachBaseContext(" + newBase + ") called");
	}

	public void onTaskRemoved(Intent rootIntent) {
	}

	/* AOSP Service: empty hooks (ActivityThread calls them for the configuration change, low memory, trim
	 * memory, the rebind after onUnbind() returned true and the foreground service timeouts) */
	public void onConfigurationChanged(android.content.res.Configuration newConfig) {}

	public void onLowMemory() {}

	public void onTrimMemory(int level) {}

	public void onRebind(Intent intent) {}

	public void onTimeout(int startId) {}

	public void onTimeout(int startId, int fgsType) {}

	/* AOSP Service.dump(): there is nothing to dump */
	protected void dump(java.io.FileDescriptor fd, java.io.PrintWriter writer, String[] args) {
		writer.println("nothing to dump");
	}
}
