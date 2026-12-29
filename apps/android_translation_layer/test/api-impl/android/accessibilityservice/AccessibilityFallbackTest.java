// SPDX-License-Identifier: GPL-3.0-only
package android.accessibilityservice;

import android.content.ContextWrapper;
import android.content.pm.PackageManager;
import android.os.Binder;
import android.os.Looper;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityInteractionClient;
import android.view.accessibility.AccessibilityManager;
import android.view.accessibility.AccessibilityNodeInfo;
import junit.framework.TestCase;

public class AccessibilityFallbackTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testDisconnectedService() {
		AccessibilityService service = new AccessibilityService() {
			@Override public void onAccessibilityEvent(AccessibilityEvent event) { fail(); }
			@Override public void onInterrupt() { fail(); }
			@Override protected void onServiceConnected() { fail(); }
		};
		assertNull(service.onBind(new android.content.Intent(AccessibilityService.SERVICE_INTERFACE)));
		assertNull(service.onBind(new android.content.Intent("other")));
		service.setServiceInfo(new AccessibilityServiceInfo());
		assertNull(service.getServiceInfo());
		assertNull(service.getRootInActiveWindow(0));
		assertNull(service.findFocus(AccessibilityNodeInfo.FOCUS_INPUT));
		assertFalse(service.dispatchGesture(null, null, null));
		assertFalse(service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK));
		service.disableSelf();
		assertTrue(service.getWindows().isEmpty());
	}

	public void testMissingManagerAndWindowService() {
		AccessibilityManager manager = AccessibilityManager.getInstance(null);
		assertFalse(manager.isTouchExplorationEnabled());
		assertFalse(manager.isRequestFromAccessibilityTool());
		assertTrue(manager.getInstalledAccessibilityServiceList().isEmpty());
		AccessibilityInteractionClient client = AccessibilityInteractionClient.getInstance();
		assertNull(client.getWindow(-1, 5, true));
		assertNull(client.findAccessibilityNodeInfoByAccessibilityId(-1, new Binder(), 7L, false, 0, null));
	}

	public void testFingerprintGesturesNeedHardware() {
		ContextWrapper context = new ContextWrapper(null) {
			@Override public PackageManager getPackageManager() {
				return new PackageManager() {
					@Override public boolean hasSystemFeature(String name) {
						assertEquals(PackageManager.FEATURE_FINGERPRINT, name);
						return false;
					}
				};
			}
		};
		AccessibilityServiceInfo info = new AccessibilityServiceInfo();
		info.setCapabilities(AccessibilityServiceInfo.CAPABILITY_CAN_REQUEST_FINGERPRINT_GESTURES);
		assertEquals(1, info.getCapabilityInfos().size());
		assertTrue(info.getCapabilityInfos(context).isEmpty());
		assertEquals(1, info.getCapabilityInfos().size());
	}
}
