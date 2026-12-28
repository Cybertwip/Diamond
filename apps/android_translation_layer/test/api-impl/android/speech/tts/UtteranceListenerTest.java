// SPDX-License-Identifier: GPL-3.0-only
package android.speech.tts;

import android.os.Looper;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

public class UtteranceListenerTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testCompletionBridge() {
		ArrayList<String> ids = new ArrayList<>();
		UtteranceProgressListener listener = UtteranceProgressListener.from(ids::add);
		listener.onStart("first");
		assertTrue(ids.isEmpty());
		listener.onDone("first");
		listener.onError("second", TextToSpeech.ERROR);
		listener.onStop("third", true);
		assertEquals(Arrays.asList("first", "second", "third"), ids);
	}

	public void testRegistrationWithoutEngine() {
		TextToSpeech client = new TextToSpeech(null, null);
		assertEquals(TextToSpeech.SUCCESS, client.setOnUtteranceCompletedListener(id -> fail()));
		assertEquals(TextToSpeech.SUCCESS, client.setOnUtteranceProgressListener(null));
		assertEquals(TextToSpeech.ERROR, client.stop());
		assertFalse(client.isSpeaking());
		client.shutdown();
		client.shutdown();
	}
}
