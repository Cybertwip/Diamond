package android.media.tv.ad;

import android.graphics.Rect;
import android.media.tv.TvServiceConnection;
import android.media.tv.TvSurface;
import android.media.tv.ad.TvAdView.TvAdCallback;
import android.net.Uri;
import android.os.Bundle;

import java.util.function.BiConsumer;

public abstract class TvAdService extends android.app.Service {
    public TvAdService()  {}
    public void onAppLinkCommand(android.os.Bundle arg0) {  }
    public final android.os.IBinder onBind(android.content.Intent intent) {
        return TvServiceConnection.endpoint(this);
    }
    public abstract android.media.tv.ad.TvAdService.Session onCreateSession(String arg0, String arg1);
    public static final String SERVICE_INTERFACE = "android.media.tv.ad.TvAdService";
    public static final String SERVICE_META_DATA = "android.media.tv.ad.service";

    public abstract static class Session implements android.view.KeyEvent.Callback {
        final TvServiceConnection.Events<TvSurface.Client<TvAdCallback>> events =
                new TvServiceConnection.Events<>();
        private volatile boolean mediaEnabled;

        public Session(android.content.Context context) {}

        private void request(BiConsumer<TvAdCallback, String> event) {
            events.post(client -> client.dispatch(event));
        }

        public boolean isMediaViewEnabled() {
            return mediaEnabled;
        }

        public void setMediaViewEnabled(boolean enabled) {
            if (mediaEnabled == enabled) return;
            mediaEnabled = enabled;
            events.post(client -> client.surface.setEnabled(enabled));
        }

        public void layoutSurface(int left, int top, int right, int bottom) {
            Rect frame = TvSurface.frame(left, top, right, bottom);
            events.post(client -> client.surface.setFrame(frame));
        }

        public void notifySessionStateChanged(int state, int error) {
            request((callback, id) -> callback.onStateChanged(id, state, error));
        }

        public android.view.View onCreateMediaView() { return null; }
        public void onCurrentChannelUri(android.net.Uri arg0) {  }
        public void onCurrentTvInputId(String arg0) {  }
        public void onCurrentVideoBounds(android.graphics.Rect arg0) {  }
        public void onError(String arg0, android.os.Bundle arg1) {  }
        public boolean onGenericMotionEvent(android.view.MotionEvent arg0) { return false; }
        public boolean onKeyDown(int arg0, android.view.KeyEvent arg1) { return false; }
        public boolean onKeyLongPress(int arg0, android.view.KeyEvent arg1) { return false; }
        public boolean onKeyMultiple(int arg0, int arg1, android.view.KeyEvent arg2) { return false; }
        public boolean onKeyUp(int arg0, android.view.KeyEvent arg1) { return false; }
        public void onMediaViewSizeChanged(int arg0, int arg1) {  }
        public abstract void onRelease();
        public void onResetAdService() {  }
        public abstract boolean onSetSurface(android.view.Surface arg0);
        public void onSigningResult(String arg0, byte[] arg1) {  }
        public void onStartAdService() {  }
        public void onStopAdService() {  }
        public void onSurfaceChanged(int arg0, int arg1, int arg2) {  }
        public boolean onTouchEvent(android.view.MotionEvent arg0) { return false; }
        public void onTrackInfoList(java.util.List<android.media.tv.TvTrackInfo> arg0) {  }
        public boolean onTrackballEvent(android.view.MotionEvent arg0) { return false; }
        public void onTvInputSessionData(String arg0, android.os.Bundle arg1) {  }
        public void onTvMessage(int arg0, android.os.Bundle arg1) {  }
        public void requestCurrentChannelUri() {
            request(TvAdCallback::onRequestCurrentChannelUri);
        }

        public void requestCurrentTvInputId() {
            request(TvAdCallback::onRequestCurrentTvInputId);
        }

        public void requestCurrentVideoBounds() {
            request(TvAdCallback::onRequestCurrentVideoBounds);
        }

        public void requestTrackInfoList() {
            request(TvAdCallback::onRequestTrackInfoList);
        }

        public void requestSigning(String signingId, String algorithm, String alias, byte[] data) {
            byte[] copy = data.clone();
            request((cb, id) -> cb.onRequestSigning(id, signingId, algorithm, alias, copy));
        }

        public void sendTvAdSessionData(String type, Bundle data) {
            Bundle copy = new Bundle(data);
            events.post(client -> client.input(input -> input.onTvAdSessionData(type, copy)));
        }
    }
}
