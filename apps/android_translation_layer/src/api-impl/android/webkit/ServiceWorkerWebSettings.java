package android.webkit;

import android.content.Context;
import android.content.pm.PackageManager;

public class ServiceWorkerWebSettings {
	private final Context application;
	private volatile int cacheMode = WebSettings.LOAD_DEFAULT;
	private volatile boolean allowContentAccess = true;
	private volatile boolean allowFileAccess;
	private volatile boolean blockNetworkLoads;

	ServiceWorkerWebSettings() {
		this(android.app.ActivityThread.currentApplication());
	}

	ServiceWorkerWebSettings(Context app) {
		application = app;
		allowFileAccess = app != null && app.getApplicationInfo().targetSdkVersion < android.os.Build.VERSION_CODES.R;
		blockNetworkLoads = !canUseNetwork();
	}

	private boolean canUseNetwork() {
		return application != null && application.checkSelfPermission(android.Manifest.permission.INTERNET)
				== PackageManager.PERMISSION_GRANTED;
	}

	public void setCacheMode(int mode) { cacheMode = mode; }
	public int getCacheMode() { return cacheMode; }
	public void setAllowContentAccess(boolean allow) { allowContentAccess = allow; }
	public boolean getAllowContentAccess() { return allowContentAccess; }
	public void setAllowFileAccess(boolean allow) { allowFileAccess = allow; }
	public boolean getAllowFileAccess() { return allowFileAccess; }
	public void setBlockNetworkLoads(boolean flag) {
		if (!flag && !canUseNetwork()) throw new SecurityException("Requires android.permission.INTERNET");
		blockNetworkLoads = flag;
	}
	public boolean getBlockNetworkLoads() { return blockNetworkLoads; }
}
