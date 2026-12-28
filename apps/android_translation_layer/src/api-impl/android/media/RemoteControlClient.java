package android.media;

import android.media.session.PlaybackState;
import android.media.session.MediaSession;
import android.media.session.MediaSessionLegacyHelper;
import android.os.Bundle;

import android.app.PendingIntent;
import android.graphics.Bitmap;

/* AOSP android.media.RemoteControlClient (deprecated since API 21): the lock screen's and the media routes' view of a
 * player. The legacy client publishes to the same MediaSession as its media button receiver. */
@Deprecated
public class RemoteControlClient {
	public static final int PLAYSTATE_STOPPED = 1;
	public static final int PLAYSTATE_PAUSED = 2;
	public static final int PLAYSTATE_PLAYING = 3;
	public static final int PLAYSTATE_FAST_FORWARDING = 4;
	public static final int PLAYSTATE_REWINDING = 5;
	public static final int PLAYSTATE_SKIPPING_FORWARDS = 6;
	public static final int PLAYSTATE_SKIPPING_BACKWARDS = 7;
	public static final int PLAYSTATE_BUFFERING = 8;
	public static final int PLAYSTATE_ERROR = 9;

	private final PendingIntent mediaIntent;
	private volatile MediaSession session;
	private volatile OnMetadataUpdateListener metadataListener;
	private volatile OnPlaybackPositionUpdateListener seekListener;
	private volatile OnGetPlaybackPositionListener positionProvider;
	private volatile int flags;
	private MediaMetadata metadata;
	private Bundle values = new Bundle();
	private Bitmap artwork;
	private long editableKeys;
	private PlaybackState playback;

	private final MediaSession.Callback listener = new MediaSession.Callback() {
		@Override public void onSeekTo(long position) {
			OnPlaybackPositionUpdateListener callback = seekListener;
			if (callback != null)
				callback.onPlaybackPositionUpdate(position);
		}

		@Override public void onSetRating(Rating rating) {
			OnMetadataUpdateListener callback = metadataListener;
			if (callback != null && (flags & FLAG_KEY_MEDIA_RATING) != 0)
				callback.onMetadataUpdate(MediaMetadataEditor.RATING_KEY_BY_USER, rating);
		}
	};

	public RemoteControlClient(PendingIntent mediaButtonIntent) {
		this(mediaButtonIntent, null);
	}

	public RemoteControlClient(PendingIntent mediaButtonIntent, android.os.Looper looper) {
		mediaIntent = mediaButtonIntent;
	}

	/** @hide */
	public PendingIntent getRcMediaIntent() {
		return mediaIntent;
	}

	/** @hide */
	public synchronized void registerWithSession(MediaSessionLegacyHelper helper) {
		if (session != null)
			return;
		session = helper.addRccListener(mediaIntent, listener);
		if (metadata != null)
			session.setMetadata(metadata);
		setTransportControlFlags(flags);
	}

	/** @hide */
	public synchronized void unregisterWithSession(MediaSessionLegacyHelper helper) {
		helper.removeRccListener(mediaIntent, listener);
		session = null;
	}

	public MediaSession getMediaSession() {
		return session;
	}

	public synchronized MetadataEditor editMetadata(boolean startEmpty) {
		MetadataEditor editor = new MetadataEditor();
		if (!startEmpty) {
			editor.mEditorMetadata = new Bundle(values);
			editor.mEditorArtwork = artwork;
			editor.mEditableKeys = editableKeys;
			if (metadata != null)
				editor.mMetadataBuilder = new MediaMetadata.Builder(metadata);
		}
		return editor;
	}

	public void setPlaybackState(int state) {
		setPlaybackState(state, PlaybackState.PLAYBACK_POSITION_UNKNOWN, 1f);
	}

	public synchronized void setPlaybackState(int state, long timeInMs, float playbackSpeed) {
		long position = timeInMs < 0 ? PlaybackState.PLAYBACK_POSITION_UNKNOWN : timeInMs;
		playback = new PlaybackState.Builder().setActions(actions(flags))
		    .setState(playbackState(state), position, playbackSpeed).build();
		if (session != null)
			session.setPlaybackState(playback);
	}

	private static int playbackState(int state) {
		switch (state) {
			case PLAYSTATE_STOPPED: return PlaybackState.STATE_STOPPED;
			case PLAYSTATE_PAUSED: return PlaybackState.STATE_PAUSED;
			case PLAYSTATE_PLAYING: return PlaybackState.STATE_PLAYING;
			case PLAYSTATE_FAST_FORWARDING: return PlaybackState.STATE_FAST_FORWARDING;
			case PLAYSTATE_REWINDING: return PlaybackState.STATE_REWINDING;
			case PLAYSTATE_SKIPPING_FORWARDS: return PlaybackState.STATE_SKIPPING_TO_NEXT;
			case PLAYSTATE_SKIPPING_BACKWARDS: return PlaybackState.STATE_SKIPPING_TO_PREVIOUS;
			case PLAYSTATE_BUFFERING: return PlaybackState.STATE_BUFFERING;
			case PLAYSTATE_ERROR: return PlaybackState.STATE_ERROR;
			default: return PlaybackState.STATE_NONE;
		}
	}

	private static long actions(int flags) {
		long value = 0;
		if ((flags & FLAG_KEY_MEDIA_PREVIOUS) != 0) value |= PlaybackState.ACTION_SKIP_TO_PREVIOUS;
		if ((flags & FLAG_KEY_MEDIA_REWIND) != 0) value |= PlaybackState.ACTION_REWIND;
		if ((flags & FLAG_KEY_MEDIA_PLAY) != 0) value |= PlaybackState.ACTION_PLAY;
		if ((flags & FLAG_KEY_MEDIA_PLAY_PAUSE) != 0) value |= PlaybackState.ACTION_PLAY_PAUSE;
		if ((flags & FLAG_KEY_MEDIA_PAUSE) != 0) value |= PlaybackState.ACTION_PAUSE;
		if ((flags & FLAG_KEY_MEDIA_STOP) != 0) value |= PlaybackState.ACTION_STOP;
		if ((flags & FLAG_KEY_MEDIA_FAST_FORWARD) != 0) value |= PlaybackState.ACTION_FAST_FORWARD;
		if ((flags & FLAG_KEY_MEDIA_NEXT) != 0) value |= PlaybackState.ACTION_SKIP_TO_NEXT;
		if ((flags & FLAG_KEY_MEDIA_POSITION_UPDATE) != 0) value |= PlaybackState.ACTION_SEEK_TO;
		if ((flags & FLAG_KEY_MEDIA_RATING) != 0) value |= PlaybackState.ACTION_SET_RATING;
		return value;
	}

	public synchronized void setTransportControlFlags(int flags) {
		this.flags = flags;
		PlaybackState.Builder builder = playback == null ? new PlaybackState.Builder() : new PlaybackState.Builder(playback);
		playback = builder.setActions(actions(flags)).build();
		if (session != null)
			session.setPlaybackState(playback);
	}

	public void setMetadataUpdateListener(OnMetadataUpdateListener listener) {
		metadataListener = listener;
	}

	public void setPlaybackPositionUpdateListener(OnPlaybackPositionUpdateListener listener) {
		seekListener = listener;
	}

	public void setOnGetPlaybackPositionListener(OnGetPlaybackPositionListener listener) {
		positionProvider = listener;
	}

	public class MetadataEditor extends MediaMetadataEditor {
		public static final int BITMAP_KEY_ARTWORK = MediaMetadataEditor.BITMAP_KEY_ARTWORK;

		public MetadataEditor() {
			mEditorMetadata = new Bundle();
			mMetadataBuilder = new MediaMetadata.Builder();
		}

		@Override public synchronized MetadataEditor putString(int key, String value) {
			super.putString(key, value);
			if (!mApplied)
				mMetadataBuilder.putString(MediaMetadata.getKeyFromMetadataEditorKey(key), value);
			return this;
		}

		@Override public synchronized MetadataEditor putLong(int key, long value) {
			super.putLong(key, value);
			if (!mApplied)
				mMetadataBuilder.putLong(MediaMetadata.getKeyFromMetadataEditorKey(key), value);
			return this;
		}

		@Override public synchronized MetadataEditor putBitmap(int key, Bitmap bitmap) {
			super.putBitmap(key, bitmap);
			if (!mApplied)
				mMetadataBuilder.putBitmap(MediaMetadata.METADATA_KEY_ART, bitmap);
			return this;
		}

		@Override public synchronized MetadataEditor putObject(int key, Object value) {
			if (!mApplied && (key == RATING_KEY_BY_USER || key == RATING_KEY_BY_OTHERS)) {
				if (value != null && !(value instanceof Rating))
					throw new IllegalArgumentException("Expected Rating");
				mMetadataBuilder.putRating(MediaMetadata.getKeyFromMetadataEditorKey(key), (Rating)value);
			}
			// Other types dispatch through putLong, putString or putBitmap.
			super.putObject(key, value);
			return this;
		}

		public synchronized void removeEditableKeyBit(int key) {
			if (!mApplied && key == RATING_KEY_BY_USER)
				removeEditableKeys();
		}

		@Override public synchronized void apply() {
			if (mApplied)
				return;
			synchronized (RemoteControlClient.this) {
				values = new Bundle(mEditorMetadata);
				artwork = mEditorArtwork;
				editableKeys = mEditableKeys;
				metadata = mMetadataBuilder.build();
				mApplied = true;
				if (session != null)
					session.setMetadata(metadata);
			}
		}

		@Override public Object clone() throws CloneNotSupportedException {
			throw new CloneNotSupportedException();
		}
	}

	public interface OnMetadataUpdateListener {
		void onMetadataUpdate(int key, Object newValue);
	}

	public interface OnPlaybackPositionUpdateListener {
		void onPlaybackPositionUpdate(long newPositionMs);
	}

	public interface OnGetPlaybackPositionListener {
		long onGetPlaybackPosition();
	}
    /* AOSP android/media/RemoteControlClient.java: public final static int PLAYSTATE_NONE */
    public final static int PLAYSTATE_NONE               = 0;

    /* AOSP android/media/RemoteControlClient.java: public final static int FLAG_KEY_MEDIA_PREVIOUS */
    public final static int FLAG_KEY_MEDIA_PREVIOUS = 1 << 0;

    /* AOSP android/media/RemoteControlClient.java: public final static int FLAG_KEY_MEDIA_REWIND */
    public final static int FLAG_KEY_MEDIA_REWIND = 1 << 1;

    /* AOSP android/media/RemoteControlClient.java: public final static int FLAG_KEY_MEDIA_PLAY */
    public final static int FLAG_KEY_MEDIA_PLAY = 1 << 2;

    /* AOSP android/media/RemoteControlClient.java: public final static int FLAG_KEY_MEDIA_PLAY_PAUSE */
    public final static int FLAG_KEY_MEDIA_PLAY_PAUSE = 1 << 3;

    /* AOSP android/media/RemoteControlClient.java: public final static int FLAG_KEY_MEDIA_PAUSE */
    public final static int FLAG_KEY_MEDIA_PAUSE = 1 << 4;

    /* AOSP android/media/RemoteControlClient.java: public final static int FLAG_KEY_MEDIA_STOP */
    public final static int FLAG_KEY_MEDIA_STOP = 1 << 5;

    /* AOSP android/media/RemoteControlClient.java: public final static int FLAG_KEY_MEDIA_FAST_FORWARD */
    public final static int FLAG_KEY_MEDIA_FAST_FORWARD = 1 << 6;

    /* AOSP android/media/RemoteControlClient.java: public final static int FLAG_KEY_MEDIA_NEXT */
    public final static int FLAG_KEY_MEDIA_NEXT = 1 << 7;

    /* AOSP android/media/RemoteControlClient.java: public final static int FLAG_KEY_MEDIA_POSITION_UPDATE */
    public final static int FLAG_KEY_MEDIA_POSITION_UPDATE = 1 << 8;

    /* AOSP android/media/RemoteControlClient.java: public final static int FLAG_KEY_MEDIA_RATING */
    public final static int FLAG_KEY_MEDIA_RATING = 1 << 9;

    /* AOSP android/media/RemoteControlClient.java: static int getRccStateFromState */
    static int getRccStateFromState(int state) {
        switch (state) {
            case PlaybackState.STATE_BUFFERING:
                return PLAYSTATE_BUFFERING;
            case PlaybackState.STATE_ERROR:
                return PLAYSTATE_ERROR;
            case PlaybackState.STATE_FAST_FORWARDING:
                return PLAYSTATE_FAST_FORWARDING;
            case PlaybackState.STATE_NONE:
                return PLAYSTATE_NONE;
            case PlaybackState.STATE_PAUSED:
                return PLAYSTATE_PAUSED;
            case PlaybackState.STATE_PLAYING:
                return PLAYSTATE_PLAYING;
            case PlaybackState.STATE_REWINDING:
                return PLAYSTATE_REWINDING;
            case PlaybackState.STATE_SKIPPING_TO_PREVIOUS:
                return PLAYSTATE_SKIPPING_BACKWARDS;
            case PlaybackState.STATE_SKIPPING_TO_NEXT:
                return PLAYSTATE_SKIPPING_FORWARDS;
            case PlaybackState.STATE_STOPPED:
                return PLAYSTATE_STOPPED;
            default:
                return -1;
        }
    }

    /* AOSP android/media/RemoteControlClient.java: static int getRccControlFlagsFromActions */
    static int getRccControlFlagsFromActions(long actions) {
        int rccFlags = 0;
        long action = 1;
        while (action <= actions && action < Integer.MAX_VALUE) {
            if ((action & actions) != 0) {
                rccFlags |= getRccFlagForAction(action);
            }
            action = action << 1;
        }
        return rccFlags;
    }

    /* AOSP android/media/RemoteControlClient.java: private static int getRccFlagForAction */
    private static int getRccFlagForAction(long action) {
        // We only care about the lower set of actions that can map to rcc
        // flags.
        int testAction = action < Integer.MAX_VALUE ? (int) action : 0;
        switch (testAction) {
            case (int) PlaybackState.ACTION_SKIP_TO_PREVIOUS:
                return FLAG_KEY_MEDIA_PREVIOUS;
            case (int) PlaybackState.ACTION_REWIND:
                return FLAG_KEY_MEDIA_REWIND;
            case (int) PlaybackState.ACTION_PLAY:
                return FLAG_KEY_MEDIA_PLAY;
            case (int) PlaybackState.ACTION_PLAY_PAUSE:
                return FLAG_KEY_MEDIA_PLAY_PAUSE;
            case (int) PlaybackState.ACTION_PAUSE:
                return FLAG_KEY_MEDIA_PAUSE;
            case (int) PlaybackState.ACTION_STOP:
                return FLAG_KEY_MEDIA_STOP;
            case (int) PlaybackState.ACTION_FAST_FORWARD:
                return FLAG_KEY_MEDIA_FAST_FORWARD;
            case (int) PlaybackState.ACTION_SKIP_TO_NEXT:
                return FLAG_KEY_MEDIA_NEXT;
            case (int) PlaybackState.ACTION_SEEK_TO:
                return FLAG_KEY_MEDIA_POSITION_UPDATE;
            case (int) PlaybackState.ACTION_SET_RATING:
                return FLAG_KEY_MEDIA_RATING;
        }
        return 0;
    }
}
