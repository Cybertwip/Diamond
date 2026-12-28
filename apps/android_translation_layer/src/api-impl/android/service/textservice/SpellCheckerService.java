/*
 * Copyright (C) 2019 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.service.textservice;

import android.content.Intent;
import android.os.Binder;
import android.text.method.WordIterator;
import java.util.ArrayList;
import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.Locale;
import java.util.Objects;
import android.os.Bundle;
import android.os.IBinder;
import android.view.textservice.SentenceSuggestionsInfo;
import android.view.textservice.SuggestionsInfo;
import android.view.textservice.TextInfo;

/**
 * SpellCheckerService provides an abstract base class for a spell checker.
 * Sessions are created over the same-process service binder.
 */
public abstract class SpellCheckerService extends android.app.Service {

	public static final String SERVICE_INTERFACE = "android.service.textservice.SpellCheckerService";

	private final ServiceBinder binder = new ServiceBinder();

	@Override
	public final IBinder onBind(Intent intent) {
		return binder;
	}

	/** @hide Local equivalent of ISpellCheckerService.getISpellCheckerSession. */
	public final class ServiceBinder extends Binder {
		private ServiceBinder() {}

		public Session open(String locale, Bundle extras, int attributes) {
			Session session = Objects.requireNonNull(createSession());
			session.locale = locale;
			session.extras = extras == null ? null : new Bundle(extras);
			session.attributes = attributes;
			session.onCreate();
			return session;
		}
	}

	public abstract Session createSession();

	public static abstract class Session {

		public abstract void onCreate();

		public abstract SuggestionsInfo onGetSuggestions(TextInfo textInfo, int suggestionsLimit);

		/* AOSP SpellCheckerService.Session.onGetSuggestionsMultiple */
		public SuggestionsInfo[] onGetSuggestionsMultiple(TextInfo[] textInfos,
		                                                  int suggestionsLimit, boolean sequentialWords) {
			final int length = textInfos.length;
			final SuggestionsInfo[] retval = new SuggestionsInfo[length];
			for (int i = 0; i < length; ++i) {
				retval[i] = onGetSuggestions(textInfos[i], suggestionsLimit);
				retval[i].setCookieAndSequence(
						textInfos[i].getCookie(), textInfos[i].getSequence());
			}
			return retval;
		}

		private String locale;
		private Bundle extras;
		private int attributes;

		public SentenceSuggestionsInfo[] onGetSentenceSuggestionsMultiple(TextInfo[] texts, int limit) {
			String language = getLocale();
			if (texts == null || texts.length == 0 || language == null || language.isEmpty())
				return new SentenceSuggestionsInfo[0];
			WordIterator words = new WordIterator(Locale.forLanguageTag(language.replace('_', '-')));
			SentenceSuggestionsInfo[] result = new SentenceSuggestionsInfo[texts.length];
			for (int i = 0; i < texts.length; i++)
				result[i] = sentence(words, texts[i], limit);
			return result;
		}

		private SentenceSuggestionsInfo sentence(WordIterator iterator, TextInfo text, int limit) {
			String source = text.getText();
			iterator.setCharSequence(source, 0, source.length());
			ArrayList<TextInfo> words = new ArrayList<>();
			ArrayList<Integer> starts = new ArrayList<>();
			for (int end = iterator.following(0); end != -1; end = iterator.following(end)) {
				int begin = iterator.getBeginning(end);
				if (begin < 0 || begin >= end)
					continue;
				String word = source.substring(begin, end);
				words.add(new TextInfo(word, text.getCookie(), word.hashCode()));
				starts.add(begin);
			}

			SuggestionsInfo[] replies = onGetSuggestionsMultiple(words.toArray(new TextInfo[0]), limit, true);
			if (replies == null || replies.length == 0)
				return null;
			// Services can reorder results. Repeated words share a sequence
			// number, so consume at most one matching reply per occurrence.
			HashMap<Integer, ArrayDeque<SuggestionsInfo>> pending = new HashMap<>();
			for (SuggestionsInfo reply : replies)
				if (reply != null)
					pending.computeIfAbsent(reply.getSequence(), key -> new ArrayDeque<>()).add(reply);
			int[] offsets = new int[words.size()];
			int[] lengths = new int[words.size()];
			SuggestionsInfo[] ordered = new SuggestionsInfo[words.size()];
			for (int i = 0; i < words.size(); ++i) {
				TextInfo word = words.get(i);
				offsets[i] = starts.get(i);
				lengths[i] = word.getText().length();
				ArrayDeque<SuggestionsInfo> hits = pending.get(word.getSequence());
				SuggestionsInfo hit = hits == null ? null : hits.poll();
				if (hit != null)
					hit.setCookieAndSequence(text.getCookie(), text.getSequence());
				ordered[i] = hit == null ? new SuggestionsInfo(0, null) : hit;
			}
			return new SentenceSuggestionsInfo(ordered, offsets, lengths);
		}

		public int getSupportedAttributes() { return attributes; }

		public void onCancel() {}

		public void onClose() {}

		public String getLocale() { return locale; }

		public Bundle getBundle() { return extras; }
	}
}
