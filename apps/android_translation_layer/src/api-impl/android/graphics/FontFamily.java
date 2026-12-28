package android.graphics;

import android.content.res.AssetManager;
import android.graphics.fonts.FontVariationAxis;
import java.nio.ByteBuffer;

public class FontFamily {

	private android.graphics.fonts.FontFamily.Builder builder;
	private android.graphics.fonts.FontFamily family;
	private boolean finished;

	private boolean add(android.graphics.fonts.Font.Builder font, int index, FontVariationAxis[] axes, int weight, int slant) {
		if (finished) throw new IllegalStateException("Font family is closed");
		if (index < 0) return false;
		try {
			font.setTtcIndex(index);
			if (axes != null) font.setFontVariationSettings(axes.clone());
			if (weight != -1) font.setWeight(weight);
			if (slant != -1) font.setSlant(slant);
			android.graphics.fonts.Font loaded = font.build();
			if (builder == null) builder = new android.graphics.fonts.FontFamily.Builder(loaded);
			else builder.addFont(loaded);
			return true;
		} catch (java.io.IOException | IllegalArgumentException failure) {
			return false;
		}
	}

	public void addFontWeightStyle(String path, int weight, boolean italic) {
		add(new android.graphics.fonts.Font.Builder(new java.io.File(path)), 0, null, weight, italic ? 1 : 0);
	}

	public boolean addFontFromAssetManager(AssetManager assets, String path, int cookie, boolean asset,
			int index, int weight, int slant, FontVariationAxis[] axes) {
		if (finished) throw new IllegalStateException("Font family is closed");
		if (asset) return add(new android.graphics.fonts.Font.Builder(assets, path), index, axes, weight, slant);
		try (java.io.InputStream input = assets.openNonAsset(cookie, path)) {
			return add(new android.graphics.fonts.Font.Builder(Typeface.copyToFontFile(input)), index, axes, weight, slant);
		} catch (java.io.IOException failure) {
			return false;
		}
	}

	public boolean addFontFromBuffer(ByteBuffer data, int index, FontVariationAxis[] axes, int weight, int slant) {
		if (finished) throw new IllegalStateException("Font family is closed");
		if (!data.hasRemaining()) return false;
		return add(new android.graphics.fonts.Font.Builder(data), index, axes, weight, slant);
	}

	public boolean freeze() {
		if (finished) throw new IllegalStateException("Font family is closed");
		finished = true;
		if (builder == null) return false;
		family = builder.build();
		builder = null;
		return true;
	}

	public void abortCreation() {
		if (finished) throw new IllegalStateException("Font family is closed");
		finished = true;
		builder = null;
	}

	android.graphics.fonts.FontFamily resolved() {
		if (!finished) freeze();
		return family;
	}
}
