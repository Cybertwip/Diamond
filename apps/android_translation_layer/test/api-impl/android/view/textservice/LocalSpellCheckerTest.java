// SPDX-License-Identifier: GPL-3.0-only
package android.view.textservice;

import android.content.Intent;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.os.Bundle;
import android.os.Parcel;
import android.service.textservice.SpellCheckerService;
import java.util.Collections;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

public class LocalSpellCheckerTest extends TestCase {
	private final CountDownLatch closed = new CountDownLatch(1);

	private SpellCheckerService.Session checker() {
		SpellCheckerService service = new SpellCheckerService() {
			@Override public Session createSession() {
				return new Session() {
					@Override public void onCreate() {
						assertEquals("en_US", getLocale());
						assertEquals(3, getSupportedAttributes());
						assertEquals(6, getBundle().getInt("data"));
					}
					@Override public SuggestionsInfo onGetSuggestions(TextInfo text, int limit) {
						return new SuggestionsInfo(1, new String[] {text.getText()});
					}
					@Override public SuggestionsInfo[] onGetSuggestionsMultiple(TextInfo[] words, int limit, boolean sequential) {
						SuggestionsInfo[] replies = super.onGetSuggestionsMultiple(words, limit, sequential);
						Collections.reverse(java.util.Arrays.asList(replies));
						return replies;
					}
					@Override public void onClose() { closed.countDown(); }
				};
			}
		};
		Bundle extras = new Bundle();
		extras.putInt("data", 6);
		SpellCheckerService.ServiceBinder binder = (SpellCheckerService.ServiceBinder) service.onBind(
		    new Intent(SpellCheckerService.SERVICE_INTERFACE));
		return binder.open("en_US", extras, 3);
	}

	public void testSentenceRangesAndOrder() {
		SentenceSuggestionsInfo result = checker().onGetSentenceSuggestionsMultiple(
		    new TextInfo[] {new TextInfo("one, two one.", 17, 24)}, 1)[0];
		assertEquals(3, result.getSuggestionsCount());
		for (int i = 0; i < 3; i++) {
			assertEquals(new int[] {0, 5, 9}[i], result.getOffsetAt(i));
			assertEquals(3, result.getLengthAt(i));
			SuggestionsInfo word = result.getSuggestionsInfoAt(i);
			assertEquals(i == 1 ? "two" : "one", word.getSuggestionAt(0));
			assertEquals(17, word.getCookie());
			assertEquals(24, word.getSequence());
		}
	}

	private SpellCheckerInfo info() {
		Parcel p = Parcel.obtain();
		try {
			p.writeInt(0);
			p.writeString("test/.Checker");
			p.writeString(null);
			ResolveInfo resolved = new ResolveInfo();
			resolved.activityInfo = null;
			resolved.providerInfo = null;
			resolved.serviceInfo = new ServiceInfo();
			resolved.serviceInfo.applicationInfo = new android.content.pm.ApplicationInfo();
			resolved.serviceInfo.applicationInfo.packageName = "test";
			resolved.serviceInfo.name = "test.Checker";
			resolved.serviceInfo.packageName = "test";
			resolved.writeToParcel(p, 0);
			p.writeTypedList(Collections.singletonList(new SpellCheckerSubtype(0, "en_US", "en-US", "k=v", 23)));
			p.setDataPosition(0);
			return SpellCheckerInfo.CREATOR.createFromParcel(p);
		} finally {
			p.recycle();
		}
	}

	public void testQueuedOperations() throws Exception {
		SpellCheckerInfo info = info();
		assertEquals("test.Checker", info.getServiceInfo().name);
		assertEquals(1, info.getSubtypeCount());
		assertEquals("v", info.getSubtypeAt(0).getExtraValueOf("k"));
		assertEquals(23, info.getSubtypeAt(0).hashCode());
		LinkedBlockingQueue<Runnable> dispatch = new LinkedBlockingQueue<>();
		StringBuilder results = new StringBuilder();
		SpellCheckerSession.SpellCheckerSessionListener listener = new SpellCheckerSession.SpellCheckerSessionListener() {
			public void onGetSuggestions(SuggestionsInfo[] words) { results.append(words[0].getSuggestionAt(0)); }
			public void onGetSentenceSuggestions(SentenceSuggestionsInfo[] sentences) { results.append(sentences[0].getSuggestionsCount()); }
		};
		SpellCheckerSession session = new SpellCheckerSession(info, new TextServicesManager(null), listener, dispatch::add);
		try {
			assertTrue(session.isSessionDisconnected());
			session.getSuggestions(new TextInfo("discard"), 1);
			session.cancel();
			session.getSuggestions(new TextInfo("word"), 1);
			session.connected(checker());
			assertFalse(session.isSessionDisconnected());
			dispatch.poll(5, TimeUnit.SECONDS).run();
			session.getSentenceSuggestions(new TextInfo[] {new TextInfo("one two")}, 1);
			dispatch.poll(5, TimeUnit.SECONDS).run();
			session.getSuggestions(new TextInfo("late"), 1);
			Runnable stale = dispatch.poll(5, TimeUnit.SECONDS);
			session.cancel();
			stale.run();
			assertEquals("word2", results.toString());
		} finally {
			session.close();
		}
		assertTrue(closed.await(5, TimeUnit.SECONDS));
		assertTrue(session.isSessionDisconnected());
	}
}
