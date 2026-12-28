package com.android.providers.telephony;

import android.atl.ATLLoadedAppManager;
import android.content.Context;
import android.app.SharedPreferencesImpl;
import android.content.ContextWrapper;
import android.content.SharedPreferences;
import java.io.File;
import java.util.HashMap;

/**
 * ATL: the Context of the telephony providers. In AOSP they live in the package
 * com.android.providers.telephony, whose data (databases/mmssms.db, app_parts) all apps share. ATL runs
 * them in the app's process, so this wrapper moves the data directory to that package's, the same for
 * every app: <code>ATLLoadedAppManager.getDataDir("com.android.providers.telephony")</code>.
 * The provider starts in device storage. Contexts retain their requested storage mode even
 * on ATL, where file-based encryption is absent and the provider uses one shared database.
 */
public class TelephonyProviderContext extends ContextWrapper {
	private static final String PACKAGE = "com.android.providers.telephony";

	private final boolean deviceProtected;

	public TelephonyProviderContext(Context base) {
		this(base, true);
	}

	private TelephonyProviderContext(Context base, boolean deviceProtected) {
		super(base);
		this.deviceProtected = deviceProtected;
	}

	private static File dir(File dir) {
		dir.mkdirs();
		return dir;
	}

	@Override
	public File getDataDir() {
		return dir(ATLLoadedAppManager.getDataDir(PACKAGE));
	}

	@Override
	public File getFilesDir() {
		return dir(new File(getDataDir(), "files"));
	}

	/* as Context.getDatabasePath(): an absolute name is kept, a relative one is in <data dir>/databases */
	@Override
	public File getDatabasePath(String name) {
		if (name.charAt(0) == File.separatorChar) {
			return super.getDatabasePath(name);
		}
		return new File(dir(new File(getDataDir(), "databases")), name);
	}

	/* as ContextImpl.getDir(): <data dir>/app_<name> */
	@Override
	public File getDir(String name, int mode) {
		return dir(new File(getDataDir(), "app_" + name));
	}

	/* the preferences (initial_create_done) belong to the shared database, so they are shared too */
	private static final HashMap<String, SharedPreferences> prefs = new HashMap<>();

	@Override
	public SharedPreferences getSharedPreferences(String name, int mode) {
		File file = new File(dir(new File(getDataDir(), "shared_prefs")), name + ".xml");
		synchronized (prefs) {
			SharedPreferences p = prefs.get(file.getPath());
			if (p == null) {
				p = new SharedPreferencesImpl(file, mode);
				prefs.put(file.getPath(), p);
			}
			return p;
		}
	}

	@Override
	public String getPackageName() {
		return PACKAGE;
	}

	@Override
	public boolean isDeviceProtectedStorage() {
		return deviceProtected;
	}

	@Override
	public boolean isCredentialProtectedStorage() {
		return !deviceProtected;
	}

	@Override
	public Context createDeviceProtectedStorageContext() {
		return new TelephonyProviderContext(getBaseContext(), true);
	}

	@Override
	public Context createCredentialProtectedStorageContext() {
		return new TelephonyProviderContext(getBaseContext(), false);
	}
}
