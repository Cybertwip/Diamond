package android.view.textservice;

import android.atl.ATLLoadedApp;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.os.Bundle;
import android.os.Handler;
import android.service.textservice.SpellCheckerService;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.concurrent.Executor;

/** Text services declared by the current app and explicitly selected by the launcher. */
public class TextServicesManager {
	private final Context context;

	public TextServicesManager() {
		this(ATLLoadedApp.getPrimaryApplication().getApplication());
	}

	TextServicesManager(Context context) {
		this.context = context;
	}

	public boolean isSpellCheckerEnabled() {
		return !"0".equals(System.getProperty("atl.settings.secure.spell_checker_enabled"))
		    && getCurrentSpellCheckerInfo() != null;
	}

	public List<SpellCheckerInfo> getEnabledSpellCheckerInfos() {
		ArrayList<SpellCheckerInfo> result = new ArrayList<>();
		Intent query = new Intent(SpellCheckerService.SERVICE_INTERFACE).setPackage(context.getPackageName());
		for (ResolveInfo item : context.getPackageManager().queryIntentServices(query, PackageManager.GET_META_DATA)) {
			ServiceInfo service = item.serviceInfo;
			if (service == null || !service.enabled || !context.getPackageName().equals(service.packageName)
			    || !"android.permission.BIND_TEXT_SERVICE".equals(service.permission))
				continue;
			try {
				SpellCheckerInfo info = new SpellCheckerInfo(context, item);
				if (info.getSubtypeCount() > 0)
					result.add(info);
			} catch (org.xmlpull.v1.XmlPullParserException | java.io.IOException invalidMetadata) {
				// Ignore malformed declarations as TextServicesManagerService does.
			}
		}
		return result;
	}

	public SpellCheckerInfo getCurrentSpellCheckerInfo() {
		String setting = System.getProperty("atl.settings.secure.selected_spell_checker");
		if (setting == null)
			return null;
		ComponentName selected = ComponentName.unflattenFromString(setting);
		for (SpellCheckerInfo info : getEnabledSpellCheckerInfos())
			if (info.getComponent().equals(selected))
				return info;
		return null;
	}

	private static SpellCheckerSubtype match(SpellCheckerInfo info, Locale locale) {
		SpellCheckerSubtype fallback = null;
		for (int i = 0; i < info.getSubtypeCount(); i++) {
			SpellCheckerSubtype subtype = info.getSubtypeAt(i);
			Locale candidate = subtype.getLocaleObject();
			if (locale.equals(candidate))
				return subtype;
			if (candidate != null && locale.getLanguage().length() >= 2
			    && candidate.getLanguage().equals(locale.getLanguage()))
				fallback = subtype;
		}
		return fallback;
	}

	public SpellCheckerSubtype getCurrentSpellCheckerSubtype(boolean allowImplicitlySelectedSubtype) {
		SpellCheckerInfo info = getCurrentSpellCheckerInfo();
		if (info == null)
			return null;
		String selected = System.getProperty("atl.settings.secure.selected_spell_checker_subtype", "0");
		if (!"0".equals(selected)) {
			for (int i = 0; i < info.getSubtypeCount(); i++)
				if (Integer.toString(info.getSubtypeAt(i).hashCode()).equals(selected))
					return info.getSubtypeAt(i);
			return null;
		}
		return allowImplicitlySelectedSubtype ? match(info, Locale.getDefault()) : null;
	}

	public SpellCheckerSession newSpellCheckerSession(SpellCheckerSession.SpellCheckerSessionParams params,
	                                                  Executor executor, SpellCheckerSession.SpellCheckerSessionListener listener) {
		Objects.requireNonNull(executor);
		Objects.requireNonNull(listener);
		Locale locale = params.getLocale();
		boolean refer = params.shouldReferToSpellCheckerLanguageSettings();
		if (!refer && locale == null)
			throw new IllegalArgumentException();
		if (refer && !isSpellCheckerEnabled())
			return null;
		SpellCheckerInfo info = getCurrentSpellCheckerInfo();
		if (info == null)
			return null;
		SpellCheckerSubtype subtype = refer ? getCurrentSpellCheckerSubtype(true) : match(info, locale);
		if (subtype == null || subtype.getLocaleObject() == null
		    || locale != null && !locale.getLanguage().equals(subtype.getLocaleObject().getLanguage()))
			return null;
		SpellCheckerSession session = new SpellCheckerSession(info, this, listener, executor);
		return session.bind(context, subtype.getLocaleObject().toString(), params) ? session : null;
	}

	public SpellCheckerSession newSpellCheckerSession(Bundle bundle, Locale locale,
	                                                  SpellCheckerSession.SpellCheckerSessionListener listener,
	                                                  boolean referToSpellCheckerLanguageSettings) {
		SpellCheckerSession.SpellCheckerSessionParams.Builder builder = new SpellCheckerSession.SpellCheckerSessionParams.Builder()
		    .setLocale(locale).setShouldReferToSpellCheckerLanguageSettings(referToSpellCheckerLanguageSettings)
		    .setSupportedAttributes(SuggestionsInfo.RESULT_ATTR_IN_THE_DICTIONARY
		        | SuggestionsInfo.RESULT_ATTR_LOOKS_LIKE_TYPO | SuggestionsInfo.RESULT_ATTR_HAS_RECOMMENDED_SUGGESTIONS);
		if (bundle != null)
			builder.setExtras(bundle);
		SpellCheckerSession.SpellCheckerSessionParams params = builder.build();
		Handler handler = new Handler();
		return newSpellCheckerSession(params, handler::post, listener);
	}
}
