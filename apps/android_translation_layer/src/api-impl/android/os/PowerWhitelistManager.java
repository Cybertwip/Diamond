package android.os;

import android.util.Xml;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.HashSet;
import java.util.Set;
import org.xmlpull.v1.XmlPullParser;
import org.xmlpull.v1.XmlPullParserException;

/** Read the system power exemption lists, independent of the device's current idle state. */
public class PowerWhitelistManager {
	static final class AllowList {
		final Set<String> full = new HashSet<>();
		final Set<String> exceptIdle = new HashSet<>();

		void read(InputStream stream) throws IOException, XmlPullParserException {
			XmlPullParser xml = Xml.newPullParser();
			xml.setInput(stream, "UTF-8");
			Set<String> all = new HashSet<>();
			Set<String> partial = new HashSet<>();
			for (int event; (event = xml.next()) != XmlPullParser.END_DOCUMENT;) {
				if (event != XmlPullParser.START_TAG || xml.getDepth() != 2) continue;
				String pkg = xml.getAttributeValue(null, "package");
				if (pkg == null || pkg.isEmpty()) continue;
				if ("allow-in-power-save".equals(xml.getName())) all.add(pkg);
				if ("allow-in-power-save-except-idle".equals(xml.getName())) partial.add(pkg);
			}
			full.addAll(all);
			exceptIdle.addAll(partial);
		}

		boolean contains(String pkg, boolean includingIdle) {
			return full.contains(pkg) || (!includingIdle && exceptIdle.contains(pkg));
		}
	}

	private static final class SystemConfig {
		static final AllowList list = new AllowList();
		static {
			for (File partition : new File[]{Environment.getRootDirectory(), new File("/system_ext"), new File("/product")}) {
				for (String directory : new String[]{"etc/sysconfig", "etc/permissions"}) {
					File[] files = new File(partition, directory).listFiles((dir, name) -> name.endsWith(".xml"));
					if (files == null) continue;
					for (File file : files) {
						try (InputStream input = new FileInputStream(file)) {
							list.read(input);
						} catch (IOException | XmlPullParserException ignored) {}
					}
				}
			}
		}
	}

	public boolean isWhitelisted(String packageName, boolean includingIdle) {
		return SystemConfig.list.contains(packageName, includingIdle);
	}
}
