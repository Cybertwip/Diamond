package android.media.tv;

import android.content.Context;
import android.media.tv.interactive.TvInteractiveAppView;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.util.Pair;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.UUID;

/** Recording state and callback ordering follow AOSP TvRecordingClient. */
public class TvRecordingClient {
    private final Context context;
    private final RecordingCallback callback;
    private final Handler handler;
    private final List<Pair<String, Bundle>> pending = new ArrayList<>();
    private TvServiceConnection<TvInputService> binding;
    private TvInputService.RecordingSession session;
    private TvInteractiveAppView interactive;
    private String recordingId;
    private String inputId;
    private Uri channel;
    private Bundle tuneParams;
    private boolean tuned, started, paused, stopping;

    public TvRecordingClient(Context context, String tag, RecordingCallback callback, Handler handler) {
        this.context = context;
        this.callback = callback;
        this.handler = handler == null ? new Handler(Looper.getMainLooper()) : handler;
    }

    public void setTvInteractiveAppView(TvInteractiveAppView view, String recordingId) {
        if ((view == null) != (recordingId == null)) {
            throw new IllegalArgumentException("view and recordingId must both be set or both be null");
        }
        interactive = view;
        this.recordingId = recordingId;
    }

    public void tune(String inputId, Uri channelUri) { tune(inputId, channelUri, null); }

    public void tune(String inputId, Uri channelUri, Bundle params) {
        if (TextUtils.isEmpty(inputId)) {
            throw new IllegalArgumentException("inputId cannot be null or an empty string");
        }
        if (started && !paused) throw new IllegalStateException("tune failed - recording already started");
        if (!inputId.equals(this.inputId)) {
            if (paused) throw new IllegalStateException("tune failed - inputId is changed during pause");
            release();
            this.inputId = inputId;
        }
        channel = channelUri;
        tuneParams = params == null ? null : new Bundle(params);
        tuned = false;
        if (session != null) {
            session.onTune(channel, tuneParams);
        } else if (binding == null) {
            binding = new TvServiceConnection<>(context, TvInputService.class, handler,
                    this::connected, this::disconnected);
            binding.bind(inputId);
        }
    }

    private void connected(TvInputService service) {
        session = service == null ? null
                : service.onCreateRecordingSession(inputId, UUID.randomUUID().toString());
        if (session == null) {
            disconnected();
            return;
        }
        session.events.attach(handler, this);
        for (Pair<String, Bundle> command : pending) {
            session.onAppPrivateCommand(command.first, command.second);
        }
        pending.clear();
        session.onTune(channel, tuneParams);
    }

    private void disconnected() {
        String id = inputId;
        boolean failed = session == null;
        release();
        if (callback != null) {
            if (failed) callback.onConnectionFailed(id);
            else callback.onDisconnected(id);
        }
        if (interactive != null) {
            if (failed) interactive.notifyRecordingConnectionFailed(recordingId, id);
            else interactive.notifyRecordingDisconnected(recordingId, id);
        }
    }

    public void release() {
        TvInputService.RecordingSession previous = session;
        TvServiceConnection<TvInputService> previousBinding = binding;
        binding = null;
        session = null;
        inputId = null;
        tuneParams = null;
        channel = null;
        pending.clear();
        tuned = started = paused = stopping = false;
        try {
            if (previous != null) {
                previous.events.release();
                previous.onRelease();
            }
        } finally {
            if (previousBinding != null) previousBinding.close();
        }
    }

    public void startRecording(Uri programUri) { startRecording(programUri, Bundle.EMPTY); }
    public void startRecording(Uri programUri, Bundle params) {
        if (stopping || !tuned || paused) {
            throw new IllegalStateException("startRecording failed - recording not yet stopped or not yet tuned or paused");
        }
        session.onStartRecording(programUri, params);
        started = true;
    }

    public void stopRecording() {
        if (session != null) {
            session.onStopRecording();
            if (started) stopping = true;
        }
    }

    public void pauseRecording() { pauseRecording(Bundle.EMPTY); }
    public void pauseRecording(Bundle params) {
        if (!started || stopping) {
            throw new IllegalStateException("pauseRecording failed - recording not yet started or stopping");
        }
        TvInputManager manager = (TvInputManager) context.getSystemService(Context.TV_INPUT_SERVICE);
        TvInputInfo info = manager == null ? null : manager.getTvInputInfo(inputId);
        if (info == null || !info.canPauseRecording()) {
            throw new UnsupportedOperationException("pauseRecording failed - operation not supported");
        }
        session.onPauseRecording(params);
        paused = true;
    }

    public void resumeRecording() { resumeRecording(Bundle.EMPTY); }
    public void resumeRecording(Bundle params) {
        if (!started || stopping || !tuned) {
            throw new IllegalStateException("resumeRecording failed - recording not yet started or stopping or not yet tuned");
        }
        session.onResumeRecording(params);
        paused = false;
    }

    public void sendAppPrivateCommand(String action, Bundle data) {
        if (TextUtils.isEmpty(action)) {
            throw new IllegalArgumentException("action cannot be null or an empty string");
        }
        if (session != null) session.onAppPrivateCommand(action, data);
        else pending.add(Pair.create(action, data == null ? null : new Bundle(data)));
    }

    void tuned(Uri uri) {
        if (tuned || !Objects.equals(channel, uri)) return;
        tuned = true;
        if (callback != null) callback.onTuned(uri);
        if (interactive != null) interactive.notifyRecordingTuned(recordingId, uri);
    }

    void stopped(Uri uri) {
        if (!started) return;
        started = paused = stopping = false;
        if (callback != null) callback.onRecordingStopped(uri);
        if (interactive != null) interactive.notifyRecordingStopped(recordingId);
    }

    void error(int error) {
        if (callback != null) callback.onError(error);
        if (interactive != null) interactive.notifyRecordingError(recordingId, error);
    }

    public abstract static class RecordingCallback {
        public RecordingCallback()  {}
        public void onConnectionFailed(String arg0) {  }
        public void onDisconnected(String arg0) {  }
        public void onError(int arg0) {  }
        public void onRecordingStopped(android.net.Uri arg0) {  }
        public void onTuned(android.net.Uri arg0) {  }
    }
}
