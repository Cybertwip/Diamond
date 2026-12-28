// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.app.SystemServiceRegistry;
import android.content.Context;
import android.content.ContextWrapper;
import android.media.quality.MediaQualityManager;
import android.media.quality.MediaQualityManager.ProfileQueryParams;
import android.media.quality.ParameterCapability;
import android.media.quality.PictureProfile;
import android.media.quality.SoundProfile;
import android.os.PersistableBundle;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import junit.framework.TestCase;

public class MediaQualityTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
	}

	private static MediaQualityManager manager(String packageName) {
		return new MediaQualityManager(new ContextWrapper(null) {
			@Override public String getPackageName() { return packageName; }
		});
	}

	public void testProfileStoreAndCallbacks() {
		assertEquals(Context.MEDIA_QUALITY_SERVICE, SystemServiceRegistry.getSystemServiceName(MediaQualityManager.class));
		MediaQualityManager owner = manager("test.a");
		MediaQualityManager peer = manager("test.a");
		MediaQualityManager other = manager("test.b");
		ProfileQueryParams include = new ProfileQueryParams.Builder().setParametersIncluded(true).build();
		PersistableBundle params = new PersistableBundle();
		params.putInt("test", 17);
		PictureProfile original = new PictureProfile.Builder("test").setParameters(params).build();
		List<String> events = new ArrayList<>();
		MediaQualityManager.PictureProfileCallback observer = new MediaQualityManager.PictureProfileCallback() {
			@Override public void onPictureProfileAdded(String id, PictureProfile profile) {
				assertEquals(id, profile.getProfileId());
				assertEquals(17, profile.getParameters().getInt("test"));
				events.add("added");
			}
			@Override public void onPictureProfileUpdated(String id, PictureProfile profile) {
				assertEquals(id, profile.getProfileId());
				events.add("updated");
			}
			@Override public void onPictureProfileRemoved(String id, PictureProfile profile) {
				assertEquals(id, profile.getProfileId());
				assertTrue(owner.getAvailablePictureProfiles(include).isEmpty());
				events.add("removed");
			}
			@Override public void onError(String id, int error) {
				assertEquals(PictureProfile.ERROR_DUPLICATE, error);
				events.add("duplicate");
			}
		};
		peer.registerPictureProfileCallback(Runnable::run, observer);
		try {
			owner.createPictureProfile(original);
			assertNull(original.getProfileId());
			assertFalse(peer.getAvailablePictureProfiles(null).isEmpty());
			assertTrue(other.getAvailablePictureProfiles(include).isEmpty());
			assertNull(peer.getPictureProfile(PictureProfile.TYPE_SYSTEM, "test", include));
			PictureProfile stored = peer.getPictureProfile(PictureProfile.TYPE_APPLICATION, "test", include);
			assertNotNull(stored.getProfileId());
			assertEquals("test.a", stored.getPackageName());
			assertEquals(17, stored.getParameters().getInt("test"));
			assertTrue(peer.getAvailablePictureProfiles(null).get(0).getParameters().isEmpty());
			owner.createPictureProfile(original);
			owner.updatePictureProfile(stored.getProfileId(), new PictureProfile.Builder("renamed").build());
			assertNull(owner.getPictureProfile(PictureProfile.TYPE_APPLICATION, "test", include));
			assertEquals(stored.getProfileId(), owner.getPictureProfile(PictureProfile.TYPE_APPLICATION, "renamed", include).getProfileId());
			owner.removePictureProfile(stored.getProfileId());
			assertEquals(Arrays.asList("added", "duplicate", "updated", "removed"), events);
		} finally {
			peer.unregisterPictureProfileCallback(observer);
			for (PictureProfile p : owner.getAvailablePictureProfiles(null))
				owner.removePictureProfile(p.getProfileId());
		}
	}

	public void testSoundProfilePermissionAndQueuedRemoval() {
		MediaQualityManager manager = manager("test.sound");
		List<Runnable> queued = new ArrayList<>();
		List<Integer> errors = new ArrayList<>();
		MediaQualityManager.SoundProfileCallback observer = new MediaQualityManager.SoundProfileCallback() {
			@Override public void onError(String id, int error) { errors.add(error); }
			@Override public void onSoundProfileAdded(String id, SoundProfile profile) { fail("Unregistered callback"); }
		};
		manager.registerSoundProfileCallback(queued::add, observer);
		try {
			manager.createSoundProfile(new SoundProfile(null, SoundProfile.TYPE_SYSTEM, "system", null,
			    "test.sound", new PersistableBundle(), null));
			manager.createSoundProfile(new SoundProfile(null, SoundProfile.TYPE_APPLICATION, "foreign", null,
			    "test.other", new PersistableBundle(), null));
			manager.removeSoundProfile("absent");
			assertTrue(manager.getAvailableSoundProfiles(null).isEmpty());
			assertTrue(errors.isEmpty());
			while (!queued.isEmpty())
				queued.remove(0).run();
			assertEquals(Arrays.asList(SoundProfile.ERROR_NO_PERMISSION, SoundProfile.ERROR_NO_PERMISSION,
			    SoundProfile.ERROR_INVALID_ARGUMENT), errors);
			manager.createSoundProfile(new SoundProfile.Builder("music").build());
			String id = manager.getSoundProfile(SoundProfile.TYPE_APPLICATION, "music", null).getProfileId();
			manager.updateSoundProfile(id, new SoundProfile.Builder("game").build());
			assertEquals(id, manager.getSoundProfile(SoundProfile.TYPE_APPLICATION, "game", null).getProfileId());
			manager.removeSoundProfile(id);
			assertTrue(manager.getAvailableSoundProfiles(null).isEmpty());
		} finally {
			manager.unregisterSoundProfileCallback(observer);
			for (SoundProfile p : manager.getAvailableSoundProfiles(null))
				manager.removeSoundProfile(p.getProfileId());
		}
		for (Runnable job : queued)
			job.run();
	}

	public void testCapabilitiesDoNotClaimProcessingHardware() {
		MediaQualityManager manager = manager("test.hardware");
		List<ParameterCapability> caps = manager.getParameterCapabilities(Arrays.asList("a", "b"));
		assertEquals(2, caps.size());
		assertEquals("b", caps.get(1).getParameterName());
		assertEquals(ParameterCapability.TYPE_NONE, caps.get(0).getParameterType());
		assertFalse(caps.get(0).isSupported());
		assertFalse(manager.isAmbientBacklightEnabled());
		assertFalse(manager.isSuperResolutionEnabled());
	}
}
