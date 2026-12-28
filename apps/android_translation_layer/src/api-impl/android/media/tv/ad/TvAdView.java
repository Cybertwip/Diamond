package android.media.tv.ad;

import android.content.Context;
import android.graphics.Rect;
import android.media.tv.TvServiceConnection;
import android.media.tv.TvSurface;
import android.media.tv.TvTrackInfo;
import android.media.tv.TvView;
import android.media.tv.ad.TvAdService.Session;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.util.AttributeSet;
import android.view.InputEvent;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.Executor;

public class TvAdView extends ViewGroup {
    public static final String ERROR_KEY_ERROR_CODE = "error_code";
    public static final String ERROR_KEY_METHOD_NAME = "method_name";

    private final Handler handler = new Handler();
    private final TvSurface surface;
    private final TvSurface.Client<TvAdCallback> client;
    private TvServiceConnection<TvAdService> binding;
    private Session mSession;
    private OnUnhandledInputEventListener mOnUnhandledInputEventListener;

    public TvAdView(Context context) { this(context, null, 0); }
    public TvAdView(Context context, AttributeSet attrs) { this(context, attrs, 0); }
    public TvAdView(Context context, AttributeSet attrs, int style) {
        super(context, attrs, style);
        surface = new TvSurface(this, attrs, style, true);
        client = new TvSurface.Client<>(surface);
    }

    public void setCallback(Executor executor, TvAdCallback callback) {
        client.setCallback(executor, callback);
    }

    public void clearCallback() {
        client.clearCallback();
    }

    @Override public void onAttachedToWindow() {
        super.onAttachedToWindow();
        surface.setAttached(true);
    }

    @Override public void onDetachedFromWindow() {
        surface.setAttached(false);
        super.onDetachedFromWindow();
    }

    @Override public void onVisibilityChanged(View changedView, int visibility) {
        super.onVisibilityChanged(changedView, visibility);
        if (surface != null) surface.setVisibility(visibility);
    }

    @Override public void onLayout(boolean changed, int left, int top, int right, int bottom) {
        surface.layout(right - left, bottom - top);
    }

    @Override public void onMeasure(int width, int height) {
        surface.measure(width, height);
        setMeasuredDimension(surface.view.getMeasuredWidthAndState(), surface.view.getMeasuredHeightAndState());
    }

    public void setZOrderMediaOverlay(boolean mediaOverlay) {
        surface.view.setZOrderMediaOverlay(mediaOverlay);
    }

    public void setZOrderOnTop(boolean onTop) {
        surface.view.setZOrderOnTop(onTop);
    }

    public void prepareAdService(String serviceId, String type) {
        Objects.requireNonNull(serviceId);
        reset();
        client.begin(serviceId);
        binding = new TvServiceConnection<>(getContext(), TvAdService.class, handler,
                service -> {
                    mSession = service == null ? null : service.onCreateSession(serviceId, type);
                    if (mSession == null) {
                        reset();
                        return;
                    }
                    mSession.events.attach(handler, client);
                    surface.attach(mSession::onSetSurface, mSession::onSurfaceChanged,
                            mSession::onCreateMediaView, mSession::onMediaViewSizeChanged);
                }, this::reset);
        binding.bind(serviceId);
    }

    public void reset() {
        Session session = mSession;
        TvServiceConnection<TvAdService> previous = binding;
        binding = null;
        mSession = null;
        client.begin(null);
        try {
            if (session != null) {
                client.link(null, session);
                session.events.release();
                surface.release();
                session.onRelease();
            }
        } finally {
            if (previous != null) previous.close();
        }
    }

    @Override public boolean dispatchKeyEvent(KeyEvent event) {
        return super.dispatchKeyEvent(event) || (mSession != null
                && (event.dispatch(mSession, getKeyDispatcherState(), mSession)
                || dispatchUnhandledInputEvent(event)));
    }

    public boolean dispatchUnhandledInputEvent(InputEvent event) {
        return (mOnUnhandledInputEventListener != null
                && mOnUnhandledInputEventListener.onUnhandledInputEvent(event))
                || onUnhandledInputEvent(event);
    }

    public boolean onUnhandledInputEvent(InputEvent event) { return false; }

    public void setOnUnhandledInputEventListener(OnUnhandledInputEventListener listener) {
        mOnUnhandledInputEventListener = listener;
    }

    public OnUnhandledInputEventListener getOnUnhandledInputEventListener() {
        return mOnUnhandledInputEventListener;
    }

    public void clearOnUnhandledInputEventListener() {
        mOnUnhandledInputEventListener = null;
    }

    public boolean setTvView(TvView tvView) {
        return client.link(tvView, mSession);
    }

    public void startAdService() {
        if (mSession != null) mSession.onStartAdService();
    }

    public void stopAdService() {
        if (mSession != null) mSession.onStopAdService();
    }

    public void resetAdService() {
        if (mSession != null) mSession.onResetAdService();
    }

    public void sendCurrentChannelUri(Uri channelUri) {
        if (mSession != null) mSession.onCurrentChannelUri(channelUri);
    }

    public void sendCurrentTvInputId(String inputId) {
        if (mSession != null) mSession.onCurrentTvInputId(inputId);
    }

    public void sendCurrentVideoBounds(Rect bounds) {
        if (mSession != null) mSession.onCurrentVideoBounds(new Rect(bounds));
    }

    public void sendTrackInfoList(List<TvTrackInfo> tracks) {
        if (mSession != null) mSession.onTrackInfoList(tracks == null ? null : new ArrayList<>(tracks));
    }

    public void sendSigningResult(String signingId, byte[] result) {
        if (mSession != null) mSession.onSigningResult(signingId, result.clone());
    }

    public void notifyError(String message, Bundle params) {
        if (mSession != null) mSession.onError(message, new Bundle(params));
    }

    public void notifyTvMessage(int type, Bundle data) {
        if (mSession != null) mSession.onTvMessage(type, new Bundle(data));
    }

    public static interface OnUnhandledInputEventListener {
        boolean onUnhandledInputEvent(android.view.InputEvent arg0);
    }

    public abstract static class TvAdCallback {
        public TvAdCallback()  {}
        public void onRequestCurrentChannelUri(String arg0) {  }
        public void onRequestCurrentTvInputId(String arg0) {  }
        public void onRequestCurrentVideoBounds(String arg0) {  }
        public void onRequestSigning(String arg0, String arg1, String arg2, String arg3, byte[] arg4) {  }
        public void onRequestTrackInfoList(String arg0) {  }
        public void onStateChanged(String arg0, int arg1, int arg2) {  }
    }
}
