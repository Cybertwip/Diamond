// SPDX-License-Identifier: GPL-3.0-only
package android.view.contentcapture;

import android.atl.ATLLoadedApp;
import android.os.Looper;
import java.lang.reflect.Constructor;
import junit.framework.TestCase;

public class ContentCaptureFallbackTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testMissingServiceCannotBeEnabled() throws Exception {
		assertNull(ATLLoadedApp.getPrimaryApplication().getApplication()
				.getSystemService(ContentCaptureManager.class));
		// The registry never creates a manager when the system service is absent.
		Constructor<ContentCaptureManager> constructor = ContentCaptureManager.class.getDeclaredConstructor();
		constructor.setAccessible(true);
		ContentCaptureManager manager = constructor.newInstance();
		for (boolean enabled : new boolean[] {true, false}) {
			manager.setContentCaptureEnabled(enabled);
			assertFalse(manager.isContentCaptureEnabled());
			assertNull(manager.getServiceComponentName());
			assertNull(manager.getContentCaptureConditions());
		}
	}

	public void testDisabledSessionDoesNotCollectUpdates() {
		ContentCaptureContext initial = ContentCaptureContext.forLocusId("initial");
		try (ContentCaptureSession parent = new ContentCaptureSession() {}) {
			ContentCaptureSession child = parent.createContentCaptureSession(initial);
			assertFalse(parent.isContentCaptureEnabled());
			assertFalse(child.isContentCaptureEnabled());
			child.notifySessionResumed();
			child.setContentCaptureContext(ContentCaptureContext.forLocusId("draft"));
			child.notifySessionPaused();
			child.flush();
			assertSame(initial, child.getContentCaptureContext());
			parent.destroy();
			child.flush();
			assertFalse(child.isContentCaptureEnabled());
		}
	}
}
