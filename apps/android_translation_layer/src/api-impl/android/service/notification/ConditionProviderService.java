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

package android.service.notification;

import android.app.AutomaticZenRule;
import android.app.NotificationManager;
import android.app.Service;
import android.content.ComponentName;
import android.content.Intent;
import android.net.Uri;
import android.os.IBinder;
import android.util.Log;
import java.util.Map;

/**
 * A service that provides conditions about boolean state.
 * A provider can publish conditions only for its own enabled rules.
 */
@Deprecated
public abstract class ConditionProviderService extends Service {
	private final String TAG = ConditionProviderService.class.getSimpleName()
			+ "[" + getClass().getSimpleName() + "]";

	private volatile NotificationBinding binding;
	private NotificationBinding.Endpoint endpoint;
	private final NotificationManager manager = new NotificationManager();

	public static final String SERVICE_INTERFACE = "android.service.notification.ConditionProviderService";

	@Deprecated
	public static final String META_DATA_RULE_TYPE = "android.service.zen.automatic.ruleType";

	@Deprecated
	public static final String META_DATA_CONFIGURATION_ACTIVITY =
			"android.service.zen.automatic.configurationActivity";

	@Deprecated
	public static final String META_DATA_RULE_INSTANCE_LIMIT =
			"android.service.zen.automatic.ruleInstanceLimit";

	@Deprecated
	public static final String EXTRA_RULE_ID = "android.service.notification.extra.RULE_ID";

	abstract public void onConnected();

	public void onRequestConditions(int relevance) {}

	abstract public void onSubscribe(Uri conditionId);

	abstract public void onUnsubscribe(Uri conditionId);

	@Deprecated
	public final void notifyCondition(Condition condition) {
		if (condition == null) return;
		notifyConditions(new Condition[]{ condition });
	}

	@Deprecated
	public final void notifyConditions(Condition... conditions) {
		NotificationBinding current = binding;
		if (current == null || conditions == null || conditions.length == 0) return;
		if (!current.approved()) {
			current.close();
			return;
		}
		try {
			for (Map.Entry<String, AutomaticZenRule> entry : manager.getAutomaticZenRules().entrySet()) {
				AutomaticZenRule rule = entry.getValue();
				if (!rule.isEnabled() || !current.component.equals(rule.getOwner())) continue;
				for (Condition condition : conditions) {
					if (condition != null && condition.id.equals(rule.getConditionId()) && binding == current)
						manager.setAutomaticZenRuleState(entry.getKey(), condition);
				}
			}
		} catch (SecurityException revoked) {
			current.close();
		}
	}

	@Deprecated
	public static final void requestRebind(ComponentName componentName) {
		NotificationBinding.rebind(componentName, false);
	}

	@Deprecated
	public final void requestUnbind() {
		NotificationBinding current = binding;
		if (current != null) {
			binding = null;
			current.close();
		}
	}

	@Override
	public synchronized IBinder onBind(Intent intent) {
		if (endpoint == null)
			endpoint = new NotificationBinding.Endpoint(this, "android.service.notification.IConditionProvider");
		return endpoint;
	}

	void connected(NotificationBinding connection) {
		Map<String, AutomaticZenRule> rules;
		try {
			rules = manager.getAutomaticZenRules();
		} catch (SecurityException denied) {
			connection.close();
			return;
		}
		binding = connection;
		onConnected();
		for (AutomaticZenRule rule : rules.values()) {
			if (binding != connection) return;
			if (rule.isEnabled() && connection.component.equals(rule.getOwner()) && rule.getConditionId() != null)
				onSubscribe(rule.getConditionId());
		}
	}

	void disconnected(NotificationBinding connection) {
		if (binding == connection) binding = null;
	}

	@Override
	public void onDestroy() {
		requestUnbind();
		super.onDestroy();
	}

	/* AOSP ConditionProviderService.isBound */
	public boolean isBound() {
		if (binding == null) {
			Log.w(TAG, "Condition provider service not yet bound.");
			return false;
		}
		return true;
	}
}
