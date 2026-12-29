package android.text;

import android.content.res.Resources;
import android.content.res.XmlResourceParser;
import android.view.View;
import java.io.IOException;
import java.util.HashMap;
import java.util.Locale;
import org.xmlpull.v1.XmlPullParserException;

/** The framework's locale-specific list of substitutions for TextKeyListener. */
public class AutoText {
	private static Locale locale;
	private static HashMap<String, String> words;

	private static synchronized HashMap<String, String> dictionary(View view) {
		Resources res = view.getContext().getResources();
		Locale current = res.getConfiguration().locale;
		if (words != null && current.equals(locale))
			return words;
		HashMap<String, String> map = new HashMap<>();
		try (XmlResourceParser xml = res.getXml(com.android.internal.R.xml.autotext)) {
			while (xml.next() != XmlResourceParser.END_DOCUMENT) {
				if (xml.getEventType() == XmlResourceParser.START_TAG && "word".equals(xml.getName())) {
					String source = xml.getAttributeValue(null, "src");
					if (source != null)
						map.put(source, xml.nextText());
				}
			}
		} catch (IOException | XmlPullParserException e) {
			throw new IllegalStateException("Invalid AutoText resource", e);
		}
		locale = current;
		words = map;
		return map;
	}

	public static String get(CharSequence src, int start, int end, View view) {
		return dictionary(view).get(src.subSequence(start, end).toString());
	}

	public static int getSize(View view) {
		return dictionary(view).size();
	}
}
