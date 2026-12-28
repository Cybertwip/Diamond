package android.media;

import android.content.Context;
import android.media.audiofx.HapticGenerator;
import android.net.Uri;
import android.database.Cursor;
import android.provider.MediaStore;
import com.android.internal.R;
import java.io.IOException;

/* AOSP media/java/android/media/Ringtone.java: the ringtone is played by a local MediaPlayer opened on the
 * URI. ATL has no remote ringtone player (the system's IRingtonePlayer); a URI that cannot be opened
 * locally stays silent, as AOSP's play() does when neither player is available. */
public class Ringtone {
	private final Context mContext;
	private Uri mUri;
	private MediaPlayer mLocalPlayer;
	private AudioAttributes mAudioAttributes = new AudioAttributes.Builder()
	    .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
	    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
	    .build();
	private boolean mIsLooping;
	private float mVolume = 1.0f;

	public Ringtone(Context context, boolean allowRemote) {
		mContext = context;
	}

	/* AOSP setStreamType(): the stream becomes the legacy stream type of the attributes */
	public void setStreamType(int streamType) {
		setAudioAttributes(new AudioAttributes.Builder().setInternalLegacyStreamType(streamType).build());
	}

	public int getStreamType() {
		return AudioAttributes.toLegacyStreamType(mAudioAttributes);
	}

	/* AOSP setAudioAttributes(): a prepared local player is reopened with the new attributes */
	public void setAudioAttributes(AudioAttributes attributes) throws IllegalArgumentException {
		if (attributes == null)
			throw new IllegalArgumentException("Invalid null AudioAttributes for Ringtone");
		mAudioAttributes = attributes;
		if (mLocalPlayer != null)
			createLocalMediaPlayer();
	}

	public AudioAttributes getAudioAttributes() {
		return mAudioAttributes;
	}

	public void setLooping(boolean looping) {
		mIsLooping = looping;
		if (mLocalPlayer != null)
			mLocalPlayer.setLooping(looping);
	}

	public boolean isLooping() {
		return mIsLooping;
	}

	public void setVolume(float volume) {
		mVolume = Math.max(0.0f, Math.min(volume, 1.0f));
		if (mLocalPlayer != null)
			mLocalPlayer.setVolume(mVolume, mVolume);
	}

	public float getVolume() {
		return mVolume;
	}

	public String getTitle(Context context) {
		if (mUri == null) return context.getString(R.string.ringtone_silent);
		if (RingtoneManager.isDefault(mUri)) {
			Uri actual = RingtoneManager.getActualDefaultRingtoneUri(context, RingtoneManager.getDefaultType(mUri));
			String title = actual == null ? context.getString(R.string.ringtone_silent) : titleFor(context, actual);
			return context.getString(R.string.ringtone_default_with_actual, title);
		}
		return titleFor(context, mUri);
	}

	private static String titleFor(Context context, Uri uri) {
		if (MediaStore.AUTHORITY.equals(uri.getAuthority())) {
			try (Cursor rows = context.getContentResolver().query(uri, new String[]{"_id", "title"}, null, null, null)) {
				if (rows != null && rows.getCount() == 1 && rows.moveToFirst() && !rows.isNull(1))
					return rows.getString(1);
			} catch (SecurityException unavailable) {
				// As with an unavailable media provider, fall back to the last path component.
			}
		}
		String name = uri.getLastPathSegment();
		return name != null ? name : context.getString(R.string.ringtone_unknown);
	}

	public void setUri(Uri uri) {
		if (!java.util.Objects.equals(mUri, uri)) destroyLocalPlayer();
		mUri = uri;
	}

	public Uri getUri() {
		return mUri;
	}

	/* AOSP createLocalMediaPlayer(): open and prepare the URI; on failure there is no local player */
	boolean createLocalMediaPlayer() {
		if (mUri == null)
			return false;
		destroyLocalPlayer();
		try {
			Uri source = RingtoneManager.isDefault(mUri)
			    ? RingtoneManager.getActualDefaultRingtoneUri(mContext, RingtoneManager.getDefaultType(mUri)) : mUri;
			if (source == null || RingtoneManager.isDefault(source)) return false;
			mLocalPlayer = new MediaPlayer();
			mLocalPlayer.setDataSource(mContext, source);
			mLocalPlayer.setAudioAttributes(mAudioAttributes);
			mLocalPlayer.setLooping(mIsLooping);
			mLocalPlayer.setVolume(mVolume, mVolume);
			mLocalPlayer.prepare();
			applyHapticGenerator();
		} catch (IOException | RuntimeException e) {
			/* AOSP catches SecurityException and IOException; ATL's MediaPlayer also fails some URIs it
			 * cannot resolve with runtime exceptions */
			destroyLocalPlayer();
		}
		return mLocalPlayer != null;
	}

	/* AOSP play(): starts the local player if the stream volume is not 0; without one there is nothing
	 * to play */
	public void play() {
		if (mLocalPlayer == null && !createLocalMediaPlayer()) return;
		AudioManager am = (AudioManager)mContext.getSystemService(Context.AUDIO_SERVICE);
		if (am == null || am.getStreamVolume(AudioAttributes.toLegacyStreamType(mAudioAttributes)) != 0)
			mLocalPlayer.start();
	}

	public void stop() {
		destroyLocalPlayer();
	}

	public boolean isPlaying() {
		if (mLocalPlayer != null)
			return mLocalPlayer.isPlaying();
		android.util.Log.w("Ringtone", "Neither local nor remote playback available");
		return false;
	}

	private synchronized void destroyLocalPlayer() {
		if (hapticGenerator != null) {
			hapticGenerator.release();
			hapticGenerator = null;
		}
		if (mLocalPlayer != null) {
			MediaPlayer player = mLocalPlayer;
			mLocalPlayer = null;
			player.setOnCompletionListener(null);
			player.release();
		}
	}

	@Override protected void finalize() {
		destroyLocalPlayer();
	}
	private HapticGenerator hapticGenerator;
	private boolean hapticGeneratorEnabled;

	private synchronized void applyHapticGenerator() {
		if (mLocalPlayer == null) return;
		if (hapticGenerator == null && hapticGeneratorEnabled)
			hapticGenerator = HapticGenerator.create(mLocalPlayer.getAudioSessionId());
		if (hapticGenerator != null)
			hapticGenerator.setEnabled(hapticGeneratorEnabled);
	}

	public synchronized boolean isHapticGeneratorEnabled() {
		return hapticGeneratorEnabled;
	}

	public synchronized boolean setHapticGeneratorEnabled(boolean enabled) {
		if (!HapticGenerator.isAvailable()) return false;
		hapticGeneratorEnabled = enabled;
		applyHapticGenerator();
		return true;
	}
}
