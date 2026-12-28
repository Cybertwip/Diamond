package android.view.textservice;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.IBinder;
import android.service.textservice.SpellCheckerService;
import java.util.ArrayDeque;
import java.util.concurrent.Executor;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Serializes requests to an in-process spell checker and delivers results on the caller's executor. */
public class SpellCheckerSession implements AutoCloseable {
	public static final String SERVICE_META_DATA = "android.view.textservice.scs";

	private final SpellCheckerInfo mSpellCheckerInfo;
	private final ArrayDeque<Runnable> pending = new ArrayDeque<>();
	private final ExecutorService worker = Executors.newSingleThreadExecutor();
	private SpellCheckerService.Session session;
	private Context context;
	private ServiceConnection connection;
	private boolean closed;
	private int generation;
	private final SpellCheckerSessionListener mSpellCheckerSessionListener;
	private final Executor mExecutor;

	/* AOSP SpellCheckerSession(SpellCheckerInfo, TextServicesManager, SpellCheckerSessionListener, Executor) */
	public SpellCheckerSession(SpellCheckerInfo info, TextServicesManager tsm,
	                           SpellCheckerSessionListener listener, Executor executor) {
		if (info == null || listener == null || tsm == null) {
			throw new NullPointerException();
		}
		mSpellCheckerInfo = info;
		mSpellCheckerSessionListener = listener;
		mExecutor = executor;
	}

	boolean bind(Context app, String locale, SpellCheckerSessionParams params) {
		context = app;
		connection = new ServiceConnection() {
			@Override public void onServiceConnected(ComponentName name, IBinder binder) {
				if (!(binder instanceof SpellCheckerService.ServiceBinder)) {
					close();
					return;
				}
				SpellCheckerService.ServiceBinder service = (SpellCheckerService.ServiceBinder) binder;
				connected(service.open(locale, params.getExtras(), params.getSupportedAttributes()));
			}
			@Override public void onServiceDisconnected(ComponentName name) { close(); }
			@Override public void onNullBinding(ComponentName name) { close(); }
			@Override public void onBindingDied(ComponentName name) { close(); }
		};
		Intent intent = new Intent(SpellCheckerService.SERVICE_INTERFACE).setComponent(mSpellCheckerInfo.getComponent());
		if (app.bindService(intent, connection, Context.BIND_AUTO_CREATE))
			return !closed;
		connection = null;
		close();
		return false;
	}

	synchronized void connected(SpellCheckerService.Session value) {
		if (closed || session != null) {
			value.onClose();
			return;
		}
		session = value;
		while (!pending.isEmpty())
			worker.execute(pending.remove());
	}

	public synchronized boolean isSessionDisconnected() {
		return closed || session == null;
	}

	public SpellCheckerInfo getSpellChecker() {
		return mSpellCheckerInfo;
	}

	public synchronized void cancel() {
		if (closed)
			return;
		generation++;
		pending.clear();
		if (session != null)
			worker.execute(session::onCancel);
	}

	@Override public void close() {
		ServiceConnection bound;
		synchronized (this) {
			if (closed)
				return;
			closed = true;
			generation++;
			pending.clear();
			if (session != null)
				worker.execute(session::onClose);
			worker.shutdown();
			session = null;
			bound = connection;
			connection = null;
		}
		if (bound != null)
			context.unbindService(bound);
	}

	private synchronized void submit(java.util.function.Function<SpellCheckerService.Session, Runnable> request) {
		if (closed)
			return;
		int ticket = generation;
		Runnable task = () -> {
			SpellCheckerService.Session target;
			synchronized (this) {
				if (closed || generation != ticket)
					return;
				target = session;
			}
			Runnable delivery = request.apply(target);
			mExecutor.execute(() -> {
				synchronized (this) {
					if (closed || generation != ticket)
						return;
				}
				delivery.run();
			});
		};
		if (session == null)
			pending.add(task);
		else
			worker.execute(task);
	}

	public void getSentenceSuggestions(TextInfo[] textInfos, int suggestionsLimit) {
		TextInfo[] texts = textInfos.clone();
		submit(service -> {
			SentenceSuggestionsInfo[] results = service.onGetSentenceSuggestionsMultiple(texts, suggestionsLimit);
			return () -> mSpellCheckerSessionListener.onGetSentenceSuggestions(results);
		});
	}

	@Deprecated
	public void getSuggestions(TextInfo textInfo, int suggestionsLimit) {
		getSuggestions(new TextInfo[] {textInfo}, suggestionsLimit, false);
	}

	@Deprecated
	public void getSuggestions(TextInfo[] textInfos, int suggestionsLimit, boolean sequentialWords) {
		TextInfo[] texts = textInfos.clone();
		submit(service -> {
			SuggestionsInfo[] results = service.onGetSuggestionsMultiple(texts, suggestionsLimit, sequentialWords);
			return () -> mSpellCheckerSessionListener.onGetSuggestions(results);
		});
	}

	public static class SpellCheckerSessionParams {
		private final java.util.Locale mLocale;
		private final boolean mShouldReferToSpellCheckerLanguageSettings;
		private final int mSupportedAttributes;
		private final android.os.Bundle mExtras;

		private SpellCheckerSessionParams(java.util.Locale locale, boolean referToSpellCheckerLanguageSettings, int supportedAttributes, android.os.Bundle extras) {
			mLocale = locale;
			mShouldReferToSpellCheckerLanguageSettings = referToSpellCheckerLanguageSettings;
			mSupportedAttributes = supportedAttributes;
			mExtras = extras;
		}

		public java.util.Locale getLocale() {
			return mLocale;
		}

		public boolean shouldReferToSpellCheckerLanguageSettings() {
			return mShouldReferToSpellCheckerLanguageSettings;
		}

		public int getSupportedAttributes() {
			return mSupportedAttributes;
		}

		public android.os.Bundle getExtras() {
			return mExtras;
		}

		public static final class Builder {
			private java.util.Locale mLocale;
			private boolean mShouldReferToSpellCheckerLanguageSettings = false;
			private int mSupportedAttributes = 0;
			private android.os.Bundle mExtras = android.os.Bundle.EMPTY;

			public Builder() {}

			public SpellCheckerSessionParams build() {
				if (mLocale == null && !mShouldReferToSpellCheckerLanguageSettings) {
					throw new IllegalArgumentException("mLocale should not be null if "
					                                   + " mShouldReferToSpellCheckerLanguageSettings is false.");
				}
				return new SpellCheckerSessionParams(mLocale, mShouldReferToSpellCheckerLanguageSettings, mSupportedAttributes, mExtras);
			}

			public Builder setLocale(java.util.Locale locale) {
				mLocale = locale;
				return this;
			}

			public Builder setShouldReferToSpellCheckerLanguageSettings(boolean shouldReferToSpellCheckerLanguageSettings) {
				mShouldReferToSpellCheckerLanguageSettings = shouldReferToSpellCheckerLanguageSettings;
				return this;
			}

			public Builder setSupportedAttributes(int supportedAttributes) {
				mSupportedAttributes = supportedAttributes;
				return this;
			}

			public Builder setExtras(android.os.Bundle extras) {
				mExtras = extras;
				return this;
			}
		}
	}

	/* AOSP SpellCheckerSession.SpellCheckerSessionListener */
	public interface SpellCheckerSessionListener {
		public void onGetSuggestions(SuggestionsInfo[] results);

		public void onGetSentenceSuggestions(SentenceSuggestionsInfo[] results);
	}
}
