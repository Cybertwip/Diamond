package android.media.quality;

import android.content.Context;
import android.os.Bundle;
import android.os.PersistableBundle;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.Executor;
import java.util.function.Consumer;

/**
 * Package-local picture and sound profiles. ATL has no TV processing HAL, so
 * profile handles remain NONE and hardware capability queries report unavailable.
 */
public final class MediaQualityManager {
    private static final Map<String, Profiles> packages = new LinkedHashMap<>();
    private final Profiles profiles;

    public MediaQualityManager() {
        this("");
    }

    public MediaQualityManager(Context context) {
        this(Objects.requireNonNull(context.getPackageName()));
    }

    private MediaQualityManager(String owner) {
        synchronized (packages) {
            profiles = packages.computeIfAbsent(owner, Profiles::new);
        }
    }

    private static final class Registration<C> {
        final Executor executor;
        final C callback;
        volatile boolean active = true;

        Registration(Executor executor, C callback) {
            this.executor = Objects.requireNonNull(executor);
            this.callback = Objects.requireNonNull(callback);
        }
    }

    private static final class Callbacks<C> {
        private final List<Registration<C>> registrations = new ArrayList<>();

        synchronized void add(Executor executor, C callback) {
            registrations.add(new Registration<>(executor, callback));
        }

        synchronized void remove(C callback) {
            Objects.requireNonNull(callback);
            for (int i = 0; i < registrations.size(); ++i) {
                if (registrations.get(i).callback == callback) {
                    registrations.remove(i).active = false;
                    return;
                }
            }
        }

        void dispatch(Consumer<C> event) {
            List<Registration<C>> snapshot;
            synchronized (this) {
                snapshot = new ArrayList<>(registrations);
            }
            for (Registration<C> item : snapshot) {
                item.executor.execute(() -> {
                    if (item.active)
                        event.accept(item.callback);
                });
            }
        }
    }

    private enum Change { ADD, UPDATE, REMOVE }

    private static final class Entry {
        final String name;
        final String inputId;
        final String owner;
        final int type;
        final PersistableBundle parameters;

        Entry(int type, String name, String inputId, String owner, PersistableBundle parameters) {
            this.type = type;
            this.name = name;
            this.inputId = inputId;
            this.owner = owner;
            this.parameters = parameters; // getParameters() already returned an isolated copy
        }

        PersistableBundle parameters(boolean include) {
            return include ? parameters : PersistableBundle.EMPTY;
        }
    }

    private static abstract class Store<P, C> {
        private final Map<String, Entry> entries = new LinkedHashMap<>();
        private final String owner;
        final Callbacks<C> callbacks = new Callbacks<>();

        Store(String owner) {
            this.owner = owner;
        }

        abstract P snapshot(String id, String owner, Entry entry, boolean include);
        abstract void notify(C callback, Change change, String id, P profile);
        abstract void error(C callback, String id, int code);

        private String find(String name) {
            for (Map.Entry<String, Entry> item : entries.entrySet()) {
                if (item.getValue().name.equals(name))
                    return item.getKey();
            }
            return null;
        }

        synchronized P get(int type, String name, ProfileQueryParams params) {
            String id = find(name);
            if (id == null || entries.get(id).type != type)
                return null;
            return snapshot(id, owner, entries.get(id), params != null && params.areParametersIncluded());
        }

        synchronized List<P> list(ProfileQueryParams params) {
            List<P> result = new ArrayList<>(entries.size());
            boolean include = params != null && params.areParametersIncluded();
            for (Map.Entry<String, Entry> item : entries.entrySet())
                result.add(snapshot(item.getKey(), owner, item.getValue(), include));
            return result;
        }

        // Both profile types use the same application type and error codes.
        private int validate(Change change, String id, Entry value) {
            if (change != Change.ADD && !entries.containsKey(id))
                return PictureProfile.ERROR_INVALID_ARGUMENT;
            if (change == Change.REMOVE)
                return 0;
            if (value.type == PictureProfile.TYPE_SYSTEM || (value.owner != null && !value.owner.equals(owner)))
                return PictureProfile.ERROR_NO_PERMISSION;
            if (value.type != PictureProfile.TYPE_APPLICATION || value.name == null || value.name.isEmpty())
                return PictureProfile.ERROR_INVALID_ARGUMENT;
            String existing = find(value.name);
            if (existing != null && !existing.equals(id))
                return PictureProfile.ERROR_DUPLICATE;
            return 0;
        }

        void change(Change change, String id, Entry value) {
            int result;
            Entry changed;
            synchronized (this) {
                result = validate(change, id, value);
                if (result != 0) {
                    changed = null;
                } else if (change == Change.REMOVE) {
                    changed = entries.remove(id);
                } else {
                    entries.put(id, value);
                    changed = value;
                }
            }
            // Direct executors may reenter through a callback. Never call them under the store lock.
            if (result != 0) {
                callbacks.dispatch(callback -> error(callback, change == Change.ADD ? null : id, result));
            } else {
                callbacks.dispatch(callback -> notify(callback, change, id, snapshot(id, owner, changed, true)));
            }
        }
    }

    private static final class Profiles {
        volatile boolean autoPicture, autoSound, superResolution;
        volatile AmbientBacklightSettings backlightSettings;
        final Store<PictureProfile, PictureProfileCallback> pictures;
        final Store<SoundProfile, SoundProfileCallback> sounds;

        Profiles(String owner) {
            pictures = new Store<PictureProfile, PictureProfileCallback>(owner) {
                @Override PictureProfile snapshot(String id, String owner, Entry value, boolean include) {
                    return new PictureProfile(id, value.type, value.name, value.inputId, owner,
                            value.parameters(include), PictureProfileHandle.NONE);
                }

                @Override void notify(PictureProfileCallback cb, Change change, String id, PictureProfile profile) {
                    switch (change) {
                        case ADD: cb.onPictureProfileAdded(id, profile); break;
                        case UPDATE: cb.onPictureProfileUpdated(id, profile); break;
                        case REMOVE: cb.onPictureProfileRemoved(id, profile); break;
                    }
                }

                @Override void error(PictureProfileCallback cb, String id, int code) {
                    cb.onError(id, code);
                }
            };
            sounds = new Store<SoundProfile, SoundProfileCallback>(owner) {
                @Override SoundProfile snapshot(String id, String owner, Entry value, boolean include) {
                    return new SoundProfile(id, value.type, value.name, value.inputId, owner,
                            value.parameters(include), SoundProfileHandle.NONE);
                }

                @Override void notify(SoundProfileCallback cb, Change change, String id, SoundProfile profile) {
                    switch (change) {
                        case ADD: cb.onSoundProfileAdded(id, profile); break;
                        case UPDATE: cb.onSoundProfileUpdated(id, profile); break;
                        case REMOVE: cb.onSoundProfileRemoved(id, profile); break;
                    }
                }

                @Override void error(SoundProfileCallback cb, String id, int code) {
                    cb.onError(id, code);
                }
            };
        }
    }

    private static Entry entry(PictureProfile profile) {
        return new Entry(profile.getProfileType(), profile.getName(), profile.getInputId(),
                profile.getPackageName(), profile.getParameters());
    }

    private static Entry entry(SoundProfile profile) {
        return new Entry(profile.getProfileType(), profile.getName(), profile.getInputId(),
                profile.getPackageName(), profile.getParameters());
    }

    public void createPictureProfile(PictureProfile profile) {
        profiles.pictures.change(Change.ADD, UUID.randomUUID().toString(), entry(profile));
    }

    public void createSoundProfile(SoundProfile profile) {
        profiles.sounds.change(Change.ADD, UUID.randomUUID().toString(), entry(profile));
    }

    public void updatePictureProfile(String id, PictureProfile profile) {
        profiles.pictures.change(Change.UPDATE, id, entry(profile));
    }

    public void updateSoundProfile(String id, SoundProfile profile) {
        profiles.sounds.change(Change.UPDATE, id, entry(profile));
    }

    public void removePictureProfile(String id) {
        profiles.pictures.change(Change.REMOVE, id, null);
    }

    public void removeSoundProfile(String id) {
        profiles.sounds.change(Change.REMOVE, id, null);
    }

    public List<PictureProfile> getAvailablePictureProfiles(ProfileQueryParams params) {
        return profiles.pictures.list(params);
    }

    public List<SoundProfile> getAvailableSoundProfiles(ProfileQueryParams params) {
        return profiles.sounds.list(params);
    }

    public PictureProfile getPictureProfile(int type, String name, ProfileQueryParams params) {
        return profiles.pictures.get(type, name, params);
    }

    public SoundProfile getSoundProfile(int type, String name, ProfileQueryParams params) {
        return profiles.sounds.get(type, name, params);
    }

    public void registerPictureProfileCallback(Executor executor, PictureProfileCallback callback) {
        profiles.pictures.callbacks.add(executor, callback);
    }

    public void unregisterPictureProfileCallback(PictureProfileCallback callback) {
        profiles.pictures.callbacks.remove(callback);
    }

    public void registerSoundProfileCallback(Executor executor, SoundProfileCallback callback) {
        profiles.sounds.callbacks.add(executor, callback);
    }

    public void unregisterSoundProfileCallback(SoundProfileCallback callback) {
        profiles.sounds.callbacks.remove(callback);
    }

    public List<ParameterCapability> getParameterCapabilities(List<String> keys) {
        List<ParameterCapability> result = new ArrayList<>(keys.size());
        for (String key : keys)
            result.add(new ParameterCapability(Objects.requireNonNull(key), false, ParameterCapability.TYPE_NONE, Bundle.EMPTY));
        return result;
    }

    private final Callbacks<AmbientBacklightCallback> backlights = new Callbacks<>();
    private final Callbacks<Consumer<List<ActiveProcessingPicture>>> activePictures = new Callbacks<>();

    public void registerAmbientBacklightCallback(Executor executor, AmbientBacklightCallback callback) {
        backlights.add(executor, callback);
    }

    public void unregisterAmbientBacklightCallback(AmbientBacklightCallback callback) {
        backlights.remove(callback);
    }

    public void addActiveProcessingPictureListener(Executor executor, Consumer<List<ActiveProcessingPicture>> listener) {
        activePictures.add(executor, listener);
    }

    public void removeActiveProcessingPictureListener(Consumer<List<ActiveProcessingPicture>> listener) {
        activePictures.remove(listener);
    }

    // Keep the requested quality settings with their owner's profile store. These
    // preferences do not add any supported processing parameters or active profiles.
    public boolean isAutoPictureQualityEnabled() { return profiles.autoPicture; }
    public boolean isAutoSoundQualityEnabled() { return profiles.autoSound; }
    public boolean isSuperResolutionEnabled() { return profiles.superResolution; }
    public void setAutoPictureQualityEnabled(boolean enabled) { profiles.autoPicture = enabled; }
    public void setAutoSoundQualityEnabled(boolean enabled) { profiles.autoSound = enabled; }
    public void setSuperResolutionEnabled(boolean enabled) { profiles.superResolution = enabled; }

    // A configuration can be supplied before the backlight hardware is enabled.
    public void setAmbientBacklightSettings(AmbientBacklightSettings settings) {
        checkBacklightPermission();
        profiles.backlightSettings = Objects.requireNonNull(settings);
    }

    // No per-zone backlight is attached. Never publish an enabled event.
    public boolean isAmbientBacklightEnabled() { return false; }
    public void setAmbientBacklightEnabled(boolean enabled) {
        checkBacklightPermission();
        if (enabled)
            throw new UnsupportedOperationException();
    }

    private static void checkBacklightPermission() {
        if (android.content.pm.PackageManager.deniedByUser("android.permission.READ_COLOR_ZONES"))
            throw new SecurityException();
    }

    public static interface AmbientBacklightCallback {
        void onAmbientBacklightEvent(android.media.quality.AmbientBacklightEvent arg0);
    }

    public abstract static class PictureProfileCallback {
        public PictureProfileCallback()  {}
        public void onError(String arg0, int arg1) {  }
        public void onParameterCapabilitiesChanged(String arg0, java.util.List<android.media.quality.ParameterCapability> arg1) {  }
        public void onPictureProfileAdded(String arg0, android.media.quality.PictureProfile arg1) {  }
        public void onPictureProfileRemoved(String arg0, android.media.quality.PictureProfile arg1) {  }
        public void onPictureProfileUpdated(String arg0, android.media.quality.PictureProfile arg1) {  }
    }

    /* AOSP MediaQualityManager.ProfileQueryParams */
    public static final class ProfileQueryParams implements android.os.Parcelable {
        private final boolean mParametersIncluded;

        private ProfileQueryParams(android.os.Parcel in) {
            mParametersIncluded = in.readBoolean();
        }

        public ProfileQueryParams(boolean parametersIncluded) {
            mParametersIncluded = parametersIncluded;
        }

        public static final android.os.Parcelable.Creator<ProfileQueryParams> CREATOR = new android.os.Parcelable.Creator<ProfileQueryParams>() {
            public ProfileQueryParams createFromParcel(android.os.Parcel in) { return new ProfileQueryParams(in); }
            public ProfileQueryParams[] newArray(int size) { return new ProfileQueryParams[size]; }
        };

        public int describeContents() { return 0; }

        public void writeToParcel(android.os.Parcel dest, int flags) { dest.writeBoolean(mParametersIncluded); }

        public boolean areParametersIncluded() { return mParametersIncluded; }

        public static final class Builder {
            private boolean mParametersIncluded;

            public Builder() {}

            public ProfileQueryParams.Builder setParametersIncluded(boolean parametersIncluded) {
                mParametersIncluded = parametersIncluded;
                return this;
            }

            public ProfileQueryParams build() { return new ProfileQueryParams(mParametersIncluded); }
        }
    }

    public abstract static class SoundProfileCallback {
        public SoundProfileCallback()  {}
        public void onError(String arg0, int arg1) {  }
        public void onParameterCapabilitiesChanged(String arg0, java.util.List<android.media.quality.ParameterCapability> arg1) {  }
        public void onSoundProfileAdded(String arg0, android.media.quality.SoundProfile arg1) {  }
        public void onSoundProfileRemoved(String arg0, android.media.quality.SoundProfile arg1) {  }
        public void onSoundProfileUpdated(String arg0, android.media.quality.SoundProfile arg1) {  }
    }
}
