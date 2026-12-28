// SPDX-License-Identifier: GPL-3.0-only
package android.hardware;

import android.hardware.biometrics.BiometricManager;
import android.hardware.biometrics.BiometricPrompt;
import android.hardware.biometrics.FallbackOption;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraMetadata;
import android.hardware.camera2.impl.CameraCaptureSessionImpl;
import android.hardware.camera2.impl.CameraDeviceImpl;
import android.hardware.camera2.impl.ExternalCameraDevice;
import android.hardware.display.DisplayManager;
import android.hardware.input.InputManager;
import android.hardware.input.InputManagerGlobal;
import android.os.Parcel;
import android.os.Vibrator;
import android.view.KeyEvent;
import java.lang.reflect.Constructor;
import java.util.concurrent.Executor;
import junit.framework.TestCase;

public class HardwareAvailabilityTest extends TestCase {
	public void testSettingsAndToggleSupport() {
		DisplayManager displays = new DisplayManager();
		String key = "atl.settings.secure.match_content_frame_rate";
		String original = System.getProperty(key);
		try {
			System.clearProperty(key);
			assertEquals(DisplayManager.MATCH_CONTENT_FRAMERATE_SEAMLESSS_ONLY, displays.getMatchContentFrameRateUserPreference());
			System.setProperty(key, "0");
			assertEquals(DisplayManager.MATCH_CONTENT_FRAMERATE_NEVER, displays.getMatchContentFrameRateUserPreference());
			System.setProperty(key, "2");
			assertEquals(DisplayManager.MATCH_CONTENT_FRAMERATE_ALWAYS, displays.getMatchContentFrameRateUserPreference());
			System.setProperty(key, "10");
			assertEquals(DisplayManager.MATCH_CONTENT_FRAMERATE_UNKNOWN, displays.getMatchContentFrameRateUserPreference());
		} finally {
			if (original == null)
				System.clearProperty(key);
			else
				System.setProperty(key, original);
		}
		SensorPrivacyManager privacy = SensorPrivacyManager.getInstance(null);
		assertFalse(privacy.supportsSensorToggle(SensorPrivacyManager.Sensors.CAMERA));
		assertFalse(privacy.supportsSensorToggle(SensorPrivacyManager.TOGGLE_TYPE_HARDWARE,
		    SensorPrivacyManager.Sensors.MICROPHONE));
	}

	public void testChannelOwnership() {
		SensorManager manager = new SensorManager();
		SensorDirectChannel channel = new SensorDirectChannel(manager, 1, SensorDirectChannel.TYPE_MEMORY_FILE, 104);
		try {
			new SensorManager().destroyDirectChannel(channel);
			fail();
		} catch (IllegalArgumentException expected) {}
		assertTrue(channel.isOpen());
		channel.close();
		channel.close();
		assertFalse(channel.isOpen());
		try {
			channel.configure(null, SensorDirectChannel.RATE_STOP);
			fail();
		} catch (IllegalStateException expected) {}
	}

	public void testBiometricsUnavailable() {
		BiometricManager manager = new BiometricManager();
		int credential = BiometricManager.Authenticators.DEVICE_CREDENTIAL;
		assertEquals(BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED, manager.canAuthenticate(credential));
		BiometricManager.Strings strings = manager.getStrings(credential);
		assertNull(strings.getButtonLabel());
		assertNull(strings.getSettingName());
		assertNull(strings.getPromptMessage());
		assertEquals(4, BiometricPrompt.getMaxFallbackOptions());
		FallbackOption option = new FallbackOption("option", BiometricManager.ICON_TYPE_PASSWORD);
		Parcel parcel = Parcel.obtain();
		try {
			assertEquals(0, option.describeContents());
			option.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			FallbackOption copy = FallbackOption.CREATOR.createFromParcel(parcel);
			assertEquals(option.getText().toString(), copy.getText().toString());
			assertEquals(option.getIconType(), copy.getIconType());
		} finally {
			parcel.recycle();
		}
	}

	public void testInputCapabilities() {
		InputManagerGlobal input = InputManagerGlobal.getInstance();
		Vibrator vibrator = input.getInputDeviceVibrator(-1234, -1);
		assertFalse(vibrator.hasVibrator());
		assertFalse(vibrator.hasAmplitudeControl());
		SensorManager manager = input.getInputDeviceSensorManager(-1234);
		assertTrue(manager.requestTriggerSensor(null, null));
		assertTrue(manager.cancelTriggerSensor(null, null));
		assertNull(new InputManager(null).verifyInputEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_A)));
	}

	public void testOutputOnlySession() throws Exception {
		assertEquals(CameraMetadata.LENS_FACING_EXTERNAL, ExternalCameraDevice.getLensFacing());
		assertEquals(0, ExternalCameraDevice.getSensorOrientation());
		Constructor<CameraCaptureSessionImpl> ctor = CameraCaptureSessionImpl.class.getDeclaredConstructor(
		    int.class, CameraCaptureSession.StateCallback.class, Executor.class, CameraDeviceImpl.class,
		    Executor.class, boolean.class);
		ctor.setAccessible(true);
		CameraCaptureSession.StateCallback callback = new CameraCaptureSession.StateCallback() {
			@Override public void onConfigured(CameraCaptureSession session) { fail(); }
			@Override public void onConfigureFailed(CameraCaptureSession session) {
				assertFalse(session.isReprocessable());
				assertNull(session.getInputSurface());
			}
		};
		Executor direct = Runnable::run;
		ctor.newInstance(1, callback, direct, null, direct, false);
	}
}
