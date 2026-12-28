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

package android.service.controls;

import android.annotation.NonNull;
import android.annotation.Nullable;
import android.app.Service;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.IBinder;
import android.service.controls.actions.ControlAction;
import android.service.controls.templates.ControlTemplate;
import android.text.TextUtils;
import com.android.internal.util.Preconditions;
import android.os.Binder;
import android.os.Handler;
import android.os.Looper;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.Flow.Publisher;
import java.util.concurrent.Flow.Subscriber;
import java.util.concurrent.Flow.Subscription;
import java.util.function.Supplier;
import java.util.function.Consumer;

/**
 * Service implementation allowing applications to contribute controls to the System UI.
 * A client in the same process can bind to the provider using its callback token.
 */
public abstract class ControlsProviderService extends Service {

	public static final String SERVICE_CONTROLS = "android.service.controls.ControlsProviderService";

	public static final String META_DATA_PANEL_ACTIVITY = "android.service.controls.META_DATA_PANEL_ACTIVITY";

	public static final String EXTRA_LOCKSCREEN_ALLOW_TRIVIAL_CONTROLS =
			"android.service.controls.extra.LOCKSCREEN_ALLOW_TRIVIAL_CONTROLS";

	private ProviderBinder provider;

	public @interface ControlsSurface {
	}

	public static final int CONTROLS_SURFACE_ACTIVITY_PANEL = 0;
	public static final int CONTROLS_SURFACE_DREAM = 1;

	public static final String EXTRA_CONTROLS_SURFACE = "android.service.controls.extra.CONTROLS_SURFACE";

	public static final String ACTION_ADD_CONTROL = "android.service.controls.action.ADD_CONTROL";

	public static final String EXTRA_CONTROL = "android.service.controls.extra.CONTROL";

	public static final String CALLBACK_BUNDLE = "CALLBACK_BUNDLE";
	public static final String CALLBACK_TOKEN = "CALLBACK_TOKEN";

	public static final @NonNull String TAG = "ControlsProviderService";

	@NonNull
	public abstract Publisher<Control> createPublisherForAllAvailable();

	@Nullable
	public Publisher<Control> createPublisherForSuggested() {
		return null;
	}

	@NonNull
	public abstract Publisher<Control> createPublisherFor(@NonNull List<String> controlIds);

	public abstract void performControlAction(@NonNull String controlId,
	                                          @NonNull ControlAction action, @NonNull Consumer<Integer> consumer);

	/** @hide Local implementation of IControlsProvider. */
	public final class ProviderBinder extends Binder {
		private final Handler handler = new Handler(Looper.getMainLooper());
		private final IBinder token;
		private final CopyOnWriteArrayList<Subscription> subscriptions = new CopyOnWriteArrayList<>();
		private volatile boolean closed;

		private ProviderBinder(IBinder token) {
			this.token = Objects.requireNonNull(token);
		}

		public IBinder getToken() { return token; }

		public void load(Subscriber<? super Control> observer) {
			publish(ControlsProviderService.this::createPublisherForAllAvailable, observer, true);
		}

		public void loadSuggested(Subscriber<? super Control> observer) {
			publish(ControlsProviderService.this::createPublisherForSuggested, observer, true);
		}

		public void subscribe(List<String> ids, Subscriber<? super Control> observer) {
			List<String> snapshot = new ArrayList<>(ids);
			publish(() -> createPublisherFor(snapshot), observer, false);
		}

		public void action(String id, ControlAction action, Consumer<Integer> reply) {
			Objects.requireNonNull(id);
			Objects.requireNonNull(action);
			Objects.requireNonNull(reply);
			handler.post(() -> {
				if (closed)
					return;
				performControlAction(id, action, response -> {
					if (!closed)
						reply.accept(ControlAction.isValidResponse(response) ? response : ControlAction.RESPONSE_UNKNOWN);
				});
			});
		}

		private void publish(Supplier<Publisher<Control>> source, Subscriber<? super Control> observer, boolean stateless) {
			Objects.requireNonNull(observer);
			handler.post(() -> {
				if (closed)
					return;
				Publisher<Control> publisher = source.get();
				if (publisher == null) {
					// An optional suggested-controls publisher can be absent.
					observer.onComplete();
					return;
				}
				publisher.subscribe(new Subscriber<Control>() {
					private Subscription upstream;
					private volatile boolean finished;

					@Override public void onSubscribe(Subscription subscription) {
						if (closed || finished || upstream != null) {
							subscription.cancel();
							return;
						}
						upstream = subscription;
						subscriptions.add(subscription);
						if (closed) {
							if (subscriptions.remove(subscription))
								subscription.cancel();
							return;
						}
						observer.onSubscribe(new Subscription() {
							public void request(long n) {
								if (!closed && !finished)
									subscription.request(n);
							}
							public void cancel() {
								finished = true;
								if (subscriptions.remove(subscription))
									subscription.cancel();
							}
						});
					}

					@Override public void onNext(Control control) {
						if (closed || finished)
							return;
						if (stateless && !isStatelessControl(control))
							control = new Control.StatelessBuilder(control).build();
						if (!stateless)
							control.getControlTemplate().prepareTemplateForBinder(ControlsProviderService.this);
						observer.onNext(control);
					}

					@Override public void onError(Throwable failure) {
						if (!closed && !finished) {
							finished = true;
							subscriptions.remove(upstream);
							observer.onError(failure);
						}
					}

					@Override public void onComplete() {
						if (!closed && !finished) {
							finished = true;
							subscriptions.remove(upstream);
							observer.onComplete();
						}
					}
				});
			});
		}

		private void close() {
			closed = true;
			handler.removeCallbacksAndMessages(null);
			for (Subscription subscription : subscriptions)
				if (subscriptions.remove(subscription))
					subscription.cancel();
		}
	}

	@Override
	public final IBinder onBind(@NonNull Intent intent) {
		android.os.Bundle callback = intent.getBundleExtra(CALLBACK_BUNDLE);
		if (callback == null || callback.getBinder(CALLBACK_TOKEN) == null)
			return null;
		if (provider != null)
			provider.close();
		provider = new ProviderBinder(callback.getBinder(CALLBACK_TOKEN));
		return provider;
	}

	@Override
	public final boolean onUnbind(@NonNull Intent intent) {
		if (provider != null)
			provider.close();
		provider = null;
		return true;
	}

	/* AOSP ControlsProviderService.requestAddControl(): the broadcast to config_controlsPackage (System UI,
	 * permission BIND_CONTROLS) is not sent: a desktop has no such package, so nobody would receive it */
	public static void requestAddControl(@NonNull Context context, @NonNull ComponentName componentName,
	                                     @NonNull Control control) {
		Preconditions.checkNotNull(context);
		Preconditions.checkNotNull(componentName);
		Preconditions.checkNotNull(control);
		Intent intent = new Intent(ACTION_ADD_CONTROL);
		intent.putExtra(Intent.EXTRA_COMPONENT_NAME, componentName);
		if (isStatelessControl(control)) {
			intent.putExtra(EXTRA_CONTROL, control);
		} else {
			intent.putExtra(EXTRA_CONTROL, new Control.StatelessBuilder(control).build());
		}
	}

	private static boolean isStatelessControl(Control control) {
		return (control.getStatus() == Control.STATUS_UNKNOWN
				&& control.getControlTemplate().getTemplateType() == ControlTemplate.TYPE_NO_TEMPLATE
				&& TextUtils.isEmpty(control.getStatusText()));
	}
}
