package android.util;

import android.util.AttributeSet;
import com.android.internal.util.XmlUtils;
import org.kxml2.io.KXmlParser;
import org.xmlpull.v1.XmlPullParser;

public class DecompiledXmlResourceParser extends KXmlParser implements AttributeSet, AutoCloseable {
	public int getAttributeCount() {
		return super.getAttributeCount();
	}

	public String getAttributeNamespace(int index) {
		return super.getAttributeNamespace(index);
	}

	public String getAttributeName(int index) {
		return super.getAttributeName(index);
	}

	public String getAttributeValue(int index) {
		return super.getAttributeValue(index);
	}

	public String getAttributeValue(String namespace, String name) {
		return super.getAttributeValue(namespace, name);
	}

	public String getPositionDescription() {
		return super.getPositionDescription();
	}

	public int getAttributeNameResource(int index) {
		String namespace = getAttributeNamespace(index);
		String name = getAttributeName(index);
		final String prefix = "http://schemas.android.com/apk/res/";
		if ((prefix + "android").equals(namespace))
			return android.content.res.Resources.getSystem().getIdentifier(name, "attr", "android");
		if (namespace == null || (!namespace.startsWith(prefix)
		        && !"http://schemas.android.com/apk/res-auto".equals(namespace))) return 0;
		android.content.Context app = android.app.ActivityThread.currentApplication();
		String pkg = namespace.startsWith(prefix) ? namespace.substring(prefix.length()) : app.getPackageName();
		return app.getResources().getIdentifier(name, "attr", pkg);
	}

	public int getAttributeListValue(String namespace, String attribute,
	                                 String[] options, int defaultValue) {
		return XmlUtils.convertValueToList(
		    getAttributeValue(namespace, attribute), options, defaultValue);
	}

	public boolean getAttributeBooleanValue(String namespace, String attribute,
	                                        boolean defaultValue) {
		return XmlUtils.convertValueToBoolean(
		    getAttributeValue(namespace, attribute), defaultValue);
	}

	public int getAttributeResourceValue(String namespace, String attribute,
	                                     int defaultValue) {
		return XmlUtils.convertValueToInt(
		    getAttributeValue(namespace, attribute), defaultValue);
	}

	public int getAttributeIntValue(String namespace, String attribute,
	                                int defaultValue) {
		return XmlUtils.convertValueToInt(
		    getAttributeValue(namespace, attribute), defaultValue);
	}

	public int getAttributeUnsignedIntValue(String namespace, String attribute,
	                                        int defaultValue) {
		return XmlUtils.convertValueToUnsignedInt(
		    getAttributeValue(namespace, attribute), defaultValue);
	}

	public float getAttributeFloatValue(String namespace, String attribute,
	                                    float defaultValue) {
		String s = getAttributeValue(namespace, attribute);
		if (s != null) {
			return Float.parseFloat(s);
		}
		return defaultValue;
	}

	public int getAttributeListValue(int index,
	                                 String[] options, int defaultValue) {
		return XmlUtils.convertValueToList(
		    getAttributeValue(index), options, defaultValue);
	}

	public boolean getAttributeBooleanValue(int index, boolean defaultValue) {
		return XmlUtils.convertValueToBoolean(
		    getAttributeValue(index), defaultValue);
	}

	public int getAttributeResourceValue(int index, int defaultValue) {
		return XmlUtils.convertValueToInt(
		    getAttributeValue(index), defaultValue);
	}

	public int getAttributeIntValue(int index, int defaultValue) {
		return XmlUtils.convertValueToInt(
		    getAttributeValue(index), defaultValue);
	}

	public int getAttributeUnsignedIntValue(int index, int defaultValue) {
		return XmlUtils.convertValueToUnsignedInt(
		    getAttributeValue(index), defaultValue);
	}

	public float getAttributeFloatValue(int index, float defaultValue) {
		String s = getAttributeValue(index);
		if (s != null) {
			return Float.parseFloat(s);
		}
		return defaultValue;
	}

	public String getIdAttribute() {
		return getAttributeValue(null, "id");
	}

	public String getClassAttribute() {
		return getAttributeValue(null, "class");
	}

	public int getIdAttributeResourceValue(int defaultValue) {
		return getAttributeResourceValue(null, "id", defaultValue);
	}

	public int getStyleAttribute() {
		return getAttributeResourceValue(null, "style", 0);
	}
}
