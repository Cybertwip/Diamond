package android.media.tv;

import android.content.AttributionSource;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.PorterDuff;
import android.graphics.Region;
import android.media.AudioPresentation;
import android.media.PlaybackParams;
import android.media.tv.interactive.TvInteractiveAppService;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.text.TextUtils;
import android.util.AttributeSet;
import android.util.Pair;
import android.view.InputEvent;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Objects;
import java.util.UUID;
import java.util.function.BiConsumer;
import java.util.function.Consumer;

public class TvView extends ViewGroup {
    private final Handler handler = new Handler();
    final TvSurface surface;
    final TvSurface.Links links = new TvSurface.Links();
    private TvInputCallback callback;
    private TimeShiftPositionCallback positions;
    private OnUnhandledInputEventListener listener;
    private TvServiceConnection<TvInputService> binding;
    private TvInputService.Session session;
    private String inputId;
    private AttributionSource attribution;
    private Float volume;
    private Boolean captions;
    private boolean interactiveEnabled;
    private boolean playRecording;
    private Uri channel;
    private Bundle tuneParams;
    private final List<Pair<String, Bundle>> pending = new ArrayList<>();
    private final List<TvTrackInfo> tracks = new ArrayList<>();
    private final String[] selection = new String[3];
    private int videoWidth, videoHeight;
    private final List<AudioPresentation> audio = new ArrayList<>();
    private int selectedPresentation = AudioPresentation.PRESENTATION_ID_UNKNOWN;
    private int selectedProgram = AudioPresentation.PROGRAM_ID_UNKNOWN;

    public TvView(Context context) { this(context, null, 0); }
    public TvView(Context context, AttributeSet attrs) { this(context, attrs, 0); }
    public TvView(Context context, AttributeSet attrs, int style) {
        super(context, attrs, style);
        surface = new TvSurface(this, attrs, style, false);
    }

    public void setCallback(TvInputCallback callback) { this.callback = callback; }

    void callback(BiConsumer<TvInputCallback, String> event) {
        if (callback != null) event.accept(callback, inputId);
    }

    boolean interactive(Consumer<TvInteractiveAppService.Session> event) {
        if (!interactiveEnabled || links.interactive == null) return false;
        event.accept(links.interactive);
        return true;
    }

    public void overrideTvAppAttributionSource(AttributionSource source) {
        if (source != null) attribution = source;
    }

    public void tune(String inputId, Uri channelUri) { tune(inputId, channelUri, null); }
    public void tune(String inputId, Uri channelUri, Bundle params) {
        connect(inputId, channelUri, params, false);
    }

    public void timeShiftPlay(String inputId, Uri recordedProgramUri) {
        connect(inputId, recordedProgramUri, null, true);
    }

    private void connect(String id, Uri uri, Bundle params, boolean playback) {
        if (TextUtils.isEmpty(id)) {
            throw new IllegalArgumentException("inputId cannot be null or an empty string");
        }
        if (!id.equals(inputId)) {
            reset();
            inputId = id;
        }
        playRecording = playback;
        channel = uri;
        tuneParams = params == null ? null : new Bundle(params);
        if (session != null) {
            tuneSession();
        } else if (binding == null) {
            binding = new TvServiceConnection<>(getContext(), TvInputService.class, handler,
                    this::connected, this::disconnected);
            binding.bind(id);
        }
    }

    private void connected(TvInputService service) {
        TvInputService.Session created = service == null ? null
                : service.onCreateSession(inputId, UUID.randomUUID().toString(),
                        attribution != null ? attribution : getContext().getAttributionSource());
        if (created == null || created instanceof TvInputService.HardwareSession) {
            if (created != null) created.onRelease();
            disconnected();
            return;
        }
        links.input = session = created;
        session.events.attach(handler, this);
        for (Pair<String, Bundle> command : pending) {
            session.onAppPrivateCommand(command.first, command.second);
        }
        pending.clear();
        surface.attach(session::onSetSurface, session::onSurfaceChanged,
                session::onCreateOverlayView, session::onOverlayViewSizeChanged);
        if (volume != null) setStreamVolume(volume);
        if (captions != null) session.onSetCaptionEnabled(captions);
        tuneSession();
        trackPositions();
    }

    private void tuneSession() {
        if (playRecording) session.onTimeShiftPlay(Objects.requireNonNull(channel));
        else {
            clearMetadata();
            session.onTune(Objects.requireNonNull(channel), tuneParams);
        }
    }

    private void disconnected() {
        boolean failed = session == null;
        String id = inputId;
        reset();
        if (callback != null) {
            if (failed) callback.onConnectionFailed(id);
            else callback.onDisconnected(id);
        }
    }

    private void clearMetadata() {
        tracks.clear();
        Arrays.fill(selection, null);
        videoWidth = videoHeight = 0;
        audio.clear();
        selectedPresentation = AudioPresentation.PRESENTATION_ID_UNKNOWN;
        selectedProgram = AudioPresentation.PROGRAM_ID_UNKNOWN;
    }

    public void reset() {
        TvInputService.Session previous = session;
        TvServiceConnection<TvInputService> oldBinding = binding;
        binding = null;
        session = null;
        inputId = null;
        channel = null;
        tuneParams = null;
        interactiveEnabled = false;
        pending.clear();
        links.clear();
        clearMetadata();
        trackPositions();
        try {
            if (previous != null) {
                previous.events.release();
                surface.release();
                previous.onRelease();
            }
        } finally {
            if (oldBinding != null) oldBinding.close();
        }
    }

    public void sendAppPrivateCommand(String action, Bundle data) {
        if (TextUtils.isEmpty(action)) {
            throw new IllegalArgumentException("action cannot be null or an empty string");
        }
        if (session != null) session.onAppPrivateCommand(action, data);
        else pending.add(Pair.create(action, data == null ? null : new Bundle(data)));
    }

    public void setCaptionEnabled(boolean enabled) {
        captions = enabled;
        if (session != null) session.onSetCaptionEnabled(enabled);
    }

    public void setStreamVolume(float volume) {
        this.volume = volume;
        if (session != null) {
            if (volume < 0 || volume > 1) {
                throw new IllegalArgumentException("volume should be between 0.0f and 1.0f");
            }
            session.onSetStreamVolume(volume);
        }
    }

    public void setInteractiveAppNotificationEnabled(boolean enabled) {
        if (session != null) {
            interactiveEnabled = enabled;
            session.onSetInteractiveAppNotificationEnabled(enabled);
        }
    }

    private static void checkTrackType(int type) {
        if (type < TvTrackInfo.TYPE_AUDIO || type > TvTrackInfo.TYPE_SUBTITLE) {
            throw new IllegalArgumentException("invalid type: " + type);
        }
    }

    public List<TvTrackInfo> getTracks(int type) {
        if (session == null) return null;
        checkTrackType(type);
        List<TvTrackInfo> result = new ArrayList<>();
        for (TvTrackInfo track : tracks) {
            if (track.getType() == type) result.add(track);
        }
        return result;
    }

    public String getSelectedTrack(int type) {
        if (session == null) return null;
        checkTrackType(type);
        return selection[type];
    }

    public void selectTrack(int type, String trackId) {
        if (session == null) return;
        checkTrackType(type);
        if (trackId == null) session.onSelectTrack(type, null);
        else for (TvTrackInfo track : tracks) {
            if (track.getType() == type && trackId.equals(track.getId())) {
                session.onSelectTrack(type, trackId);
                return;
            }
        }
    }

    void tracksChanged(List<TvTrackInfo> list) {
        tracks.clear();
        tracks.addAll(list);
        if (list.isEmpty()) return;
        callback((cb, id) -> cb.onTracksChanged(id, list));
        interactive(app -> app.onTracksChanged(new ArrayList<>(tracks)));
        reportVideoSize();
    }

    void trackSelected(int type, String trackId) {
        if (type < 0 || type >= selection.length || Objects.equals(selection[type], trackId)) return;
        selection[type] = trackId;
        callback((cb, id) -> cb.onTrackSelected(id, type, trackId));
        interactive(app -> app.onTrackSelected(type, trackId));
        reportVideoSize();
    }

    private void reportVideoSize() {
        for (TvTrackInfo track : tracks) {
            if (track.getType() != TvTrackInfo.TYPE_VIDEO
                    || !track.getId().equals(selection[TvTrackInfo.TYPE_VIDEO])) continue;
            if (videoWidth != track.getVideoWidth() || videoHeight != track.getVideoHeight()) {
                videoWidth = track.getVideoWidth();
                videoHeight = track.getVideoHeight();
                callback((cb, id) -> cb.onVideoSizeChanged(id, videoWidth, videoHeight));
            }
            return;
        }
    }

    public List<AudioPresentation> getAudioPresentations() { return new ArrayList<>(audio); }

    public void selectAudioPresentation(int presentationId, int programId) {
        if (session == null) return;
        if (presentationId != AudioPresentation.PRESENTATION_ID_UNKNOWN) {
            boolean found = false;
            for (AudioPresentation ap : audio) {
                if (ap.getPresentationId() == presentationId) found = true;
            }
            if (!found) return;
        }
        session.onSelectAudioPresentation(presentationId, programId);
    }

    void audioChanged(List<AudioPresentation> list) {
        audio.clear();
        audio.addAll(list);
        if (!list.isEmpty()) callback((cb, id) -> cb.onAudioPresentationsChanged(id, list));
    }

    void audioSelected(int presentationId, int programId) {
        if (presentationId == selectedPresentation && programId == selectedProgram) return;
        selectedPresentation = presentationId;
        selectedProgram = programId;
        callback((cb, id) -> cb.onAudioPresentationSelected(id, presentationId, programId));
    }

    public void setTvMessageEnabled(int type, boolean enabled) {
        if (session != null) session.onSetTvMessageEnabled(type, enabled);
    }
    public void setVideoFrozen(boolean frozen) {
        if (session != null) session.onSetVideoFrozen(frozen);
    }
    public void stopPlayback(int mode) {
        if (session != null) session.onStopPlayback(mode);
    }
    public void resumePlayback() {
        if (session != null) session.onResumePlayback();
    }
    public void timeShiftPause() {
        if (session != null) session.onTimeShiftPause();
    }
    public void timeShiftResume() {
        if (session != null) session.onTimeShiftResume();
    }
    public void timeShiftSeekTo(long timeMs) {
        if (session != null) session.onTimeShiftSeekTo(timeMs);
    }
    public void timeShiftSetMode(int mode) {
        if (session != null) session.onTimeShiftSetMode(mode);
    }
    public void timeShiftSetPlaybackParams(PlaybackParams params) {
        if (session != null) session.onTimeShiftSetPlaybackParams(Objects.requireNonNull(params));
    }

    private long startPosition, currentPosition;
    private final Runnable poll = new Runnable() {
        @Override public void run() {
            TvInputService.Session current = session;
            TimeShiftPositionCallback client = positions;
            if (current == null || client == null) return;
            long start = current.onTimeShiftGetStartPosition();
            if (startPosition != start) {
                startPosition = start;
                client.onTimeShiftStartPositionChanged(inputId, start);
            }
            if (current != session || client != positions) return;
            long time = Math.max(start, current.onTimeShiftGetCurrentPosition());
            if (currentPosition != time) {
                currentPosition = time;
                client.onTimeShiftCurrentPositionChanged(inputId, time);
            }
            if (current == session && client == positions) handler.postDelayed(this, 1000);
        }
    };

    public void setTimeShiftPositionCallback(TimeShiftPositionCallback callback) {
        positions = callback;
        trackPositions();
    }

    private void trackPositions() {
        handler.removeCallbacks(poll);
        startPosition = currentPosition = TvInputManager.TIME_SHIFT_INVALID_TIME;
        if (session != null && positions != null) handler.post(poll);
    }

    void timeShiftStatus(int status) {
        handler.removeCallbacks(poll);
        if (status == TvInputManager.TIME_SHIFT_STATUS_AVAILABLE) trackPositions();
        callback((cb, id) -> cb.onTimeShiftStatusChanged(id, status));
    }

    public void setOnUnhandledInputEventListener(OnUnhandledInputEventListener listener) {
        this.listener = listener;
    }

    public boolean dispatchUnhandledInputEvent(InputEvent event) {
        return (listener != null && listener.onUnhandledInputEvent(event)) || onUnhandledInputEvent(event);
    }

    public boolean onUnhandledInputEvent(InputEvent event) { return false; }

    @Override public boolean dispatchKeyEvent(KeyEvent event) {
        return super.dispatchKeyEvent(event) || (session != null
                && (event.dispatch(session, getKeyDispatcherState(), session) || dispatchUnhandledInputEvent(event)));
    }

    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        return super.dispatchTouchEvent(event) || (session != null
                && (session.onTouchEvent(event) || dispatchUnhandledInputEvent(event)));
    }

    @Override public boolean dispatchGenericMotionEvent(MotionEvent event) {
        return super.dispatchGenericMotionEvent(event) || (session != null
                && (session.onGenericMotionEvent(event) || dispatchUnhandledInputEvent(event)));
    }

    @Override public boolean dispatchTrackballEvent(MotionEvent event) {
        return super.dispatchTrackballEvent(event) || (session != null
                && (session.onTrackballEvent(event) || dispatchUnhandledInputEvent(event)));
    }

    public void setZOrderMediaOverlay(boolean mediaOverlay) {
        surface.setOverlayAllowed(!mediaOverlay);
        surface.view.setZOrderMediaOverlay(mediaOverlay);
    }

    public void setZOrderOnTop(boolean onTop) {
        surface.setOverlayAllowed(!onTop);
        surface.view.setZOrderOnTop(onTop);
    }

    public boolean gatherTransparentRegion(Region region) {
        if (!surface.view.isZOrderedOnTop() && region != null && getWidth() > 0 && getHeight() > 0) {
            int[] location = new int[2];
            getLocationInWindow(location);
            region.op(location[0], location[1], location[0] + getWidth(), location[1] + getHeight(),
                    Region.Op.UNION);
        }
        // The TV input surface uses SurfaceView's default opaque format.
        return !surface.view.isZOrderedOnTop() || isOpaque();
    }

    @Override public void draw(Canvas canvas) {
        if (!surface.view.isZOrderedOnTop()) canvas.drawColor(0, PorterDuff.Mode.CLEAR);
        super.draw(canvas);
    }

    @Override protected void dispatchDraw(Canvas canvas) {
        if (!surface.view.isZOrderedOnTop()) canvas.drawColor(0, PorterDuff.Mode.CLEAR);
        super.dispatchDraw(canvas);
    }

    @Override protected void onMeasure(int width, int height) {
        surface.measure(width, height);
        setMeasuredDimension(surface.view.getMeasuredWidthAndState(), surface.view.getMeasuredHeightAndState());
    }

    @Override protected void onLayout(boolean changed, int left, int top, int right, int bottom) {
        surface.layout(right - left, bottom - top);
    }

    @Override protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        surface.setAttached(true);
    }

    @Override protected void onDetachedFromWindow() {
        surface.setAttached(false);
        super.onDetachedFromWindow();
    }

    @Override protected void onVisibilityChanged(View changedView, int visibility) {
        super.onVisibilityChanged(changedView, visibility);
        if (surface != null) surface.setVisibility(visibility);
    }

    public static interface OnUnhandledInputEventListener {
        boolean onUnhandledInputEvent(android.view.InputEvent arg0);
    }

    public abstract static class TimeShiftPositionCallback {
        public TimeShiftPositionCallback()  {}
        public void onTimeShiftCurrentPositionChanged(String arg0, long arg1) {  }
        public void onTimeShiftStartPositionChanged(String arg0, long arg1) {  }
    }

    public abstract static class TvInputCallback {
        public TvInputCallback()  {}
        public void onAitInfoUpdated(String arg0, android.media.tv.AitInfo arg1) {  }
        public void onAudioPresentationSelected(String arg0, int arg1, int arg2) {  }
        public void onAudioPresentationsChanged(String arg0, java.util.List<android.media.AudioPresentation> arg1) {  }
        public void onAvailableSpeeds(String arg0, float[] arg1) {  }
        public void onChannelRetuned(String arg0, android.net.Uri arg1) {  }
        public void onConnectionFailed(String arg0) {  }
        public void onContentAllowed(String arg0) {  }
        public void onContentBlocked(String arg0, android.media.tv.TvContentRating arg1) {  }
        public void onCueingMessageAvailability(String arg0, boolean arg1) {  }
        public void onDisconnected(String arg0) {  }
        public void onSignalStrengthUpdated(String arg0, int arg1) {  }
        public void onTimeShiftMode(String arg0, int arg1) {  }
        public void onTimeShiftStatusChanged(String arg0, int arg1) {  }
        public void onTrackSelected(String arg0, int arg1, String arg2) {  }
        public void onTracksChanged(String arg0, java.util.List<android.media.tv.TvTrackInfo> arg1) {  }
        public void onTuned(String arg0, android.net.Uri arg1) {  }
        public void onTvMessage(String arg0, int arg1, android.os.Bundle arg2) {  }
        public void onVideoAvailable(String arg0) {  }
        public void onVideoFreezeUpdated(String arg0, boolean arg1) {  }
        public void onVideoSizeChanged(String arg0, int arg1, int arg2) {  }
        public void onVideoUnavailable(String arg0, int arg1) {  }
    }
}
