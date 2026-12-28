// SPDX-License-Identifier: GPL-3.0-only
package android.telecom;

import android.app.Service;
import android.content.Intent;
import android.net.Uri;
import android.os.Binder;
import android.os.Handler;
import android.os.IBinder;
import android.view.Surface;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.function.Consumer;

/** Receives the owning application's self-managed calls when explicitly opted in. */
public abstract class InCallService extends Service {
	public static final String SERVICE_INTERFACE = "android.telecom.InCallService";
	private final CopyOnWriteArrayList<Call> calls = new CopyOnWriteArrayList<>();

	final class LocalBinder extends Binder {
		InCallService service() { return InCallService.this; }
	}

	@Override public IBinder onBind(Intent intent) {
		return intent != null && SERVICE_INTERFACE.equals(intent.getAction()) ? new LocalBinder() : null;
	}

	@Override public boolean onUnbind(Intent intent) {
		for (Call call : calls) remove(call);
		return false;
	}

	final void add(Call call) {
		if (calls.addIfAbsent(call)) onCallAdded(call);
	}

	final void remove(Call call) {
		if (calls.remove(call)) onCallRemoved(call);
	}

	public final List<Call> getCalls() { return Collections.unmodifiableList(calls); }
	public void onCallAdded(Call call) {}
	public void onCallRemoved(Call call) {}

	public abstract static class VideoCall {
		public abstract static class Callback {
			public abstract void onSessionModifyRequestReceived(VideoProfile profile);
			public abstract void onSessionModifyResponseReceived(int status, VideoProfile request, VideoProfile response);
			public abstract void onCallSessionEvent(int event);
			public abstract void onPeerDimensionsChanged(int width, int height);
			public abstract void onVideoQualityChanged(int quality);
			public abstract void onCallDataUsageChanged(long bytes);
			public abstract void onCameraCapabilitiesChanged(VideoProfile.CameraCapabilities capabilities);
		}

		public abstract void destroy();
		public abstract void registerCallback(Callback callback);
		public abstract void registerCallback(Callback callback, Handler handler);
		public abstract void unregisterCallback(Callback callback);
		public abstract void setCamera(String cameraId);
		public abstract void setPreviewSurface(Surface surface);
		public abstract void setDisplaySurface(Surface surface);
		public abstract void setDeviceOrientation(int rotation);
		public abstract void setZoom(float zoom);
		public abstract void sendSessionModifyRequest(VideoProfile request);
		public abstract void sendSessionModifyResponse(VideoProfile response);
		public abstract void requestCameraCapabilities();
		public abstract void requestCallDataUsage();
		public abstract void setPauseImage(Uri uri);
	}

	static final class LocalVideoCall extends VideoCall {
		private final Call call;
		final Connection.VideoProvider provider;
		private final CopyOnWriteArrayList<CallbackRecord<Callback>> callbacks = new CopyOnWriteArrayList<>();
		private volatile boolean detached;

		LocalVideoCall(Call call, Connection.VideoProvider provider) {
			this.call = call;
			this.provider = provider;
			provider.clients.add(this);
		}

		@Override public void destroy() {
			detached = true;
			provider.clients.remove(this);
			callbacks.clear();
		}

		public void registerCallback(Callback callback) { registerCallback(callback, new Handler()); }

		public void registerCallback(Callback callback, Handler handler) {
			if (!detached && callback != null && handler != null) {
				unregisterCallback(callback);
				callbacks.add(new CallbackRecord<>(callback, handler));
			}
		}

		public void unregisterCallback(Callback callback) {
			callbacks.removeIf(record -> record.getCallback() == callback);
		}

		void received(Consumer<Callback> event) {
			for (CallbackRecord<Callback> record : callbacks)
				record.getHandler().post(() -> {
					if (callbacks.contains(record)) event.accept(record.getCallback());
				});
		}

		private void send(Runnable command) {
			if (!detached) provider.handler.post(() -> {
				if (!detached) command.run();
			});
		}

		public void setCamera(String cameraId) { send(() -> provider.onSetCamera(cameraId)); }
		public void setPreviewSurface(Surface surface) { send(() -> provider.onSetPreviewSurface(surface)); }
		public void setDisplaySurface(Surface surface) { send(() -> provider.onSetDisplaySurface(surface)); }
		public void setDeviceOrientation(int rotation) { send(() -> provider.onSetDeviceOrientation(rotation)); }
		public void setZoom(float zoom) { send(() -> provider.onSetZoom(zoom)); }
		public void sendSessionModifyRequest(VideoProfile profile) {
			send(() -> provider.onSendSessionModifyRequest(new VideoProfile(call.getDetails().getVideoState()), profile));
		}
		public void sendSessionModifyResponse(VideoProfile profile) {
			send(() -> provider.onSendSessionModifyResponse(profile));
		}
		public void requestCameraCapabilities() { send(provider::onRequestCameraCapabilities); }
		public void requestCallDataUsage() { send(provider::onRequestConnectionDataUsage); }
		public void setPauseImage(Uri uri) { send(() -> provider.onSetPauseImage(uri)); }
	}
}
