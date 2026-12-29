package android.content.res.loader;

import android.content.res.Resources;
import java.util.ArrayList;
import java.util.List;

/* as in AOSP, a list of providers; a change reaches the Resources it was added to */
public class ResourcesLoader {
	private final ArrayList<ResourcesProvider> providers = new ArrayList<>();

	public List<ResourcesProvider> getProviders() {
		synchronized (providers) {
			return new ArrayList<>(providers);
		}
	}

	public void addProvider(ResourcesProvider provider) {
		synchronized (providers) {
			if (providers.contains(provider))
				return;
			provider.incrementRefCount();
			providers.add(provider);
		}
		Resources.atl_loadersChanged();
	}

	public void removeProvider(ResourcesProvider provider) {
		synchronized (providers) {
			if (!providers.remove(provider))
				return;
			provider.decrementRefCount();
		}
		Resources.atl_loadersChanged();
	}

	public void setProviders(List<ResourcesProvider> newProviders) {
		ArrayList<ResourcesProvider> replacement = new ArrayList<>(newProviders);
		synchronized (providers) {
			// Keep the original providers attached if any replacement has already closed.
			int acquired = 0;
			try {
				for (ResourcesProvider provider : replacement) {
					provider.incrementRefCount();
					acquired++;
				}
			} catch (RuntimeException e) {
				while (acquired > 0)
					replacement.get(--acquired).decrementRefCount();
				throw e;
			}
			for (ResourcesProvider provider : providers)
				provider.decrementRefCount();
			providers.clear();
			providers.addAll(replacement);
		}
		Resources.atl_loadersChanged();
	}

	public void clearProviders() {
		setProviders(java.util.Collections.emptyList());
	}
}
