/*
 * Copyright (C) 2019 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.service.voice;

import android.annotation.NonNull;
import android.app.Service;
import android.app.Activity;
import android.app.VoiceInteractor;
import android.content.ServiceConnection;
import android.content.pm.ServiceInfo;
import android.content.pm.PackageManager;
import android.content.res.XmlResourceParser;
import android.content.res.TypedArray;
import com.android.internal.R;
import org.xmlpull.v1.XmlPullParser;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.IBinder;
import java.util.Collections;
import java.util.Set;

/**
 * Top-level service of the current global voice interactor, which is providing support for hotwording,
 * the back-end of a {@link android.app.VoiceInteractor}, etc.
 * Local interaction requires an explicitly selected provider and an in-process session service.
 */
public class VoiceInteractionService extends Service {

	public static final String SERVICE_INTERFACE = "android.service.voice.VoiceInteractionService";

	public static final String SERVICE_META_DATA = "android.voice_interaction";

	public void onLaunchVoiceAssistFromKeyguard() {
	}

	public void onPrepareToShowSession(@NonNull Bundle args, int flags) {
	}

	public void onShowSessionFailed(@NonNull Bundle args) {
	}

	private static volatile VoiceInteractionService active;
	private final android.os.Binder binder = new android.os.Binder("com.android.internal.app.IVoiceInteractionService");
	private VoiceInteractionSessionService.SessionBinder sessions;
	private VoiceInteractionSession current;
	private boolean bound;
	private boolean ready;
	private boolean localSupported;
	private int disabledContext;
	private boolean invocationEffectEnabled = true;
	private Bundle uiHints;
	private final ServiceConnection connection = new ServiceConnection() {
		public void onServiceConnected(ComponentName name, IBinder service) {
			if (service instanceof VoiceInteractionSessionService.SessionBinder)
				sessions = (VoiceInteractionSessionService.SessionBinder) service;
		}
		public void onServiceDisconnected(ComponentName name) {
			sessions = null;
			if (current != null)
				current.finish();
			current = null;
		}
	};

	public static boolean isActiveService(Context context, ComponentName service) {
		String value = System.getProperty("atl.settings.secure.voice_interaction_service");
		return value != null && service != null && service.equals(ComponentName.unflattenFromString(value));
	}

	private boolean available(Activity activity) {
		return ready && localSupported && sessions != null
		    && activity.getPackageName().equals(getPackageName())
		    && isActiveService(this, new ComponentName(this, getClass()));
	}

	/** @hide */
	public static boolean isLocalInteractionSupported(Activity activity) {
		VoiceInteractionService provider = active;
		return provider != null && provider.available(activity);
	}

	/** @hide */
	public static VoiceInteractor createLocalInteraction(Activity activity, Bundle options) {
		VoiceInteractionService provider = active;
		if (provider == null || !provider.available(activity))
			return null;
		VoiceInteractionSession session = provider.open(options, VoiceInteractionSession.SHOW_SOURCE_ACTIVITY);
		return session == null ? null : session.createInteractor(activity);
	}

	public void setDisabledShowContext(int flags) {
		disabledContext = flags;
	}

	public int getDisabledShowContext() {
		return disabledContext;
	}

	public final void setUiHints(@NonNull Bundle hints) {
		if (hints == null)
			throw new IllegalArgumentException("Hints must be non-null");
		uiHints = new Bundle(hints);
	}

	public final void setInvocationEffectEnabled(boolean enabled) {
		invocationEffectEnabled = enabled;
	}

	private VoiceInteractionSession open(Bundle args, int flags) {
		Bundle options = args == null ? new Bundle() : new Bundle(args);
		onPrepareToShowSession(options, flags);
		if (sessions == null || (current = sessions.open(this, options)) == null) {
			onShowSessionFailed(options);
			return null;
		}
		current.show(options, flags);
		return current;
	}

	public void showSession(Bundle args, int flags) {
		if (!ready)
			throw new IllegalStateException("Not available until onReady() is called");
		open(args, flags);
	}

	public Set<String> onGetSupportedVoiceActions(@NonNull Set<String> voiceActions) {
		return Collections.emptySet();
	}

	@Override
	public IBinder onBind(Intent intent) {
		if (!SERVICE_INTERFACE.equals(intent.getAction()))
			return null;
		if (getBaseContext() != null && isActiveService(this, new ComponentName(this, getClass())) && !ready)
			onReady();
		return binder;
	}

	public void onReady() {
		if (ready || getBaseContext() == null)
			return;
		ComponentName component = new ComponentName(this, getClass());
		if (!isActiveService(this, component))
			return;
		PackageManager pm = getPackageManager();
		ComponentName target;
		try {
			ServiceInfo info = pm.getServiceInfo(component, PackageManager.GET_META_DATA);
			if (!"android.permission.BIND_VOICE_INTERACTION".equals(info.permission))
				return;
			try (XmlResourceParser xml = info.loadXmlMetaData(pm, SERVICE_META_DATA)) {
				if (xml == null || xml.nextTag() != XmlPullParser.START_TAG || !"voice-interaction-service".equals(xml.getName()))
					return;
				TypedArray attrs = getResources().obtainAttributes(xml, R.styleable.VoiceInteractionService);
				try {
					String name = attrs.getString(R.styleable.VoiceInteractionService_sessionService);
					if (name == null)
						return;
					target = ComponentName.createRelative(getPackageName(), name);
					localSupported = attrs.getBoolean(R.styleable.VoiceInteractionService_supportsLocalInteraction, false);
				} finally {
					attrs.recycle();
				}
			}
			ServiceInfo host = pm.getServiceInfo(target, 0);
			if (!"android.permission.BIND_VOICE_INTERACTION".equals(host.permission)
			    || !java.util.Objects.equals(info.processName, host.processName))
				return;
		} catch (Exception invalidMetadata) {
			return;
		}
		bound = bindService(new Intent().setComponent(target), connection, Context.BIND_AUTO_CREATE);
		if (bound) {
			ready = true;
			active = this;
		}
	}

	@Override
	public void onDestroy() {
		if (active == this)
			active = null;
		if (ready)
			onShutdown();
		ready = false;
		connection.onServiceDisconnected(null);
		if (bound)
			unbindService(connection);
		bound = false;
		super.onDestroy();
	}

	public void onShutdown() {}
}
