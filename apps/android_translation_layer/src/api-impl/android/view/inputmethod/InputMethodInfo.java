package android.view.inputmethod;

import android.content.ComponentName;
import android.content.res.XmlResourceParser;
import org.xmlpull.v1.XmlPullParser;
import org.xmlpull.v1.XmlPullParserException;

/** Information published by an input method service in its Android manifest. */
public final class InputMethodInfo {
	private final String mPackageName;
	private final String mServiceName;
	private final CharSequence mLabel;
	private final String mSettingsActivity;
	private final InputMethodSubtype[] mSubtypes;
	private final boolean mSupportsHandwriting;
	private static final String NS = "http://schemas.android.com/apk/res/android";

	public InputMethodInfo(String packageName, String className, CharSequence label, String settingsActivity) {
		this(packageName, className, label, settingsActivity, new InputMethodSubtype[0], false);
	}

	InputMethodInfo(String packageName, String className, CharSequence label, String settingsActivity,
			InputMethodSubtype[] subtypes, boolean handwriting) {
		mSubtypes = subtypes.clone();
		mSupportsHandwriting = handwriting;
		mPackageName = packageName;
		mServiceName = className;
		mLabel = label;
		mSettingsActivity = settingsActivity;
	}

	public InputMethodInfo(android.content.Context context, android.content.pm.ResolveInfo service)
			throws XmlPullParserException, java.io.IOException {
		android.content.pm.PackageManager pm = context.getPackageManager();
		mPackageName = service.serviceInfo.packageName;
		mServiceName = service.serviceInfo.name;
		mLabel = service.loadLabel(pm);
		XmlResourceParser xml;
		try {
			xml = service.serviceInfo.loadXmlMetaData(pm, InputMethod.SERVICE_META_DATA);
		} catch (Exception e) {
			throw new XmlPullParserException("Unable to load input method metadata", null, e);
		}
		if (xml == null)
			throw new XmlPullParserException("Missing input method metadata");
		java.util.ArrayList<InputMethodSubtype> subtypes = new java.util.ArrayList<>();
		try {
			int event = xml.next();
			while (event != XmlPullParser.START_TAG && event != XmlPullParser.END_DOCUMENT)
				event = xml.next();
			if (event != XmlPullParser.START_TAG || !"input-method".equals(xml.getName()))
				throw new XmlPullParserException("Expected input-method");
			mSettingsActivity = xml.getAttributeValue(NS, "settingsActivity");
			mSupportsHandwriting = xml.getAttributeBooleanValue(NS, "supportsStylusHandwriting", false);
			int depth = xml.getDepth();
			while ((event = xml.next()) != XmlPullParser.END_DOCUMENT) {
				if (event == XmlPullParser.END_TAG && xml.getDepth() <= depth) break;
				if (event != XmlPullParser.START_TAG) continue;
				if (!"subtype".equals(xml.getName()))
					throw new XmlPullParserException("Expected subtype");
				subtypes.add(new InputMethodSubtype.InputMethodSubtypeBuilder()
						.setSubtypeNameResId(xml.getAttributeResourceValue(NS, "label", 0))
						.setSubtypeIconResId(xml.getAttributeResourceValue(NS, "icon", 0))
						.setSubtypeLocale(xml.getAttributeValue(NS, "imeSubtypeLocale"))
						.setLanguageTag(xml.getAttributeValue(NS, "languageTag"))
						.setSubtypeMode(xml.getAttributeValue(NS, "imeSubtypeMode"))
						.setSubtypeExtraValue(xml.getAttributeValue(NS, "imeSubtypeExtraValue"))
						.setIsAuxiliary(xml.getAttributeBooleanValue(NS, "isAuxiliary", false))
						.setOverridesImplicitlyEnabledSubtype(xml.getAttributeBooleanValue(NS, "overridesImplicitlyEnabledSubtype", false))
						.setIsAsciiCapable(xml.getAttributeBooleanValue(NS, "isAsciiCapable", false))
						.setSubtypeId(xml.getAttributeIntValue(NS, "subtypeId", 0)).build());
			}
		} finally {
			xml.close();
		}
		mSubtypes = subtypes.toArray(new InputMethodSubtype[subtypes.size()]);
	}

	public boolean supportsStylusHandwriting() {
		return mSupportsHandwriting;
	}

	/* AOSP InputMethodInfo.loadLabel(): the service's label; the test constructor gives it as the
	 * ResolveInfo's nonLocalizedLabel */
	public CharSequence loadLabel(android.content.pm.PackageManager pm) {
		return mLabel;
	}

	/* AOSP InputMethodInfo.getServiceInfo(): the ServiceInfo that buildFakeResolveInfo() makes for the test
	 * constructor (enabled, exported, labelled; its ApplicationInfo only knows the package) */
	public android.content.pm.ServiceInfo getServiceInfo() {
		android.content.pm.ServiceInfo si = new android.content.pm.ServiceInfo();
		android.content.pm.ApplicationInfo ai = new android.content.pm.ApplicationInfo();
		ai.packageName = mPackageName;
		ai.enabled = true;
		si.applicationInfo = ai;
		si.enabled = true;
		si.packageName = mPackageName;
		si.name = mServiceName;
		si.exported = true;
		si.nonLocalizedLabel = mLabel;
		return si;
	}

	/** The unique id of the input method: the flattened component name of its service */
	public String getId() {
		return new ComponentName(mPackageName, mServiceName).flattenToShortString();
	}

	public String getPackageName() {
		return mPackageName;
	}

	public String getServiceName() {
		return mServiceName;
	}

	public ComponentName getComponent() {
		return new ComponentName(mPackageName, mServiceName);
	}

	public String getSettingsActivity() {
		return mSettingsActivity;
	}

	public int getSubtypeCount() {
		return mSubtypes.length;
	}

	public InputMethodSubtype getSubtypeAt(int index) {
		return mSubtypes[index];
	}

	@Override
	public boolean equals(Object o) {
		if (o == this) {
			return true;
		}
		if (!(o instanceof InputMethodInfo)) {
			return false;
		}
		return getId().equals(((InputMethodInfo)o).getId());
	}

	@Override
	public int hashCode() {
		return getId().hashCode();
	}

	@Override
	public String toString() {
		return "InputMethodInfo{" + getId() + ", settings: " + mSettingsActivity + "}";
	}
}
