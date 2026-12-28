// SPDX-License-Identifier: GPL-3.0-only
package android.media.tv;

import android.app.Service;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.media.tv.ad.TvAdService;
import android.media.tv.interactive.TvInteractiveAppService;
import android.os.Binder;
import android.os.Handler;
import android.os.IBinder;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.Executor;
import java.util.function.BiConsumer;
import java.util.function.BiFunction;
import java.util.function.BiPredicate;
import java.util.function.Consumer;

/**
 * ATL has no system TV broker. Bind only to the application's own TV providers.
 * Remote binders and hardware proxy sessions cannot be used as local sessions.
 * @hide
 */
public final class TvServiceConnection<S extends Service> implements ServiceConnection {
    private static final class Endpoint extends Binder {
        final Service service;
        Endpoint(Service service) { this.service = service; }
    }

    public static IBinder endpoint(Service service) {
        return new Endpoint(service);
    }

    public static List<ComponentName> providers(Context context, Class<? extends Service> type) {
        String permission;
        String metadata;
        if (type == TvInputService.class) {
            permission = "android.permission.BIND_TV_INPUT";
            metadata = TvInputService.SERVICE_META_DATA;
        } else if (type == TvInteractiveAppService.class) {
            permission = "android.permission.BIND_TV_INTERACTIVE_APP";
            metadata = TvInteractiveAppService.SERVICE_META_DATA;
        } else if (type == TvAdService.class) {
            permission = "android.permission.BIND_TV_AD_SERVICE";
            metadata = TvAdService.SERVICE_META_DATA;
        } else {
            throw new IllegalArgumentException(type.getName());
        }
        List<ComponentName> result = new ArrayList<>();
        String pkg = context.getPackageName();
        Intent intent = new Intent(type.getName()).setPackage(pkg);
        for (ResolveInfo match : context.getPackageManager().queryIntentServices(
                intent, PackageManager.GET_META_DATA)) {
            ServiceInfo info = match.serviceInfo;
            if (info == null || info.name == null || !info.enabled || !pkg.equals(info.packageName)
                    || (info.flags & ServiceInfo.FLAG_ISOLATED_PROCESS) != 0
                    || !permission.equals(info.permission) || info.metaData == null
                    || info.metaData.getInt(metadata) == 0) continue;
            if (info.applicationInfo != null && !info.applicationInfo.enabled) continue;
            String process = info.applicationInfo == null || info.applicationInfo.processName == null
                    ? pkg : info.applicationInfo.processName;
            if (info.processName != null && !info.processName.equals(process)) continue;
            result.add(new ComponentName(info.packageName, info.name));
        }
        return result;
    }

    private final Context context;
    private final Class<S> type;
    private final Handler handler;
    private final Consumer<S> connected;
    private final Runnable disconnected;
    private boolean bound;
    private volatile boolean closed;

    public TvServiceConnection(Context context, Class<S> type, Handler handler,
            Consumer<S> connected, Runnable disconnected) {
        this.context = context;
        this.type = type;
        this.handler = handler;
        this.connected = connected;
        this.disconnected = disconnected;
    }

    public void bind(String id) {
        for (ComponentName component : providers(context, type)) {
            if (!component.flattenToShortString().equals(id)) continue;
            Intent intent = new Intent(type.getName()).setComponent(component);
            try {
                boolean success = context.bindService(intent, this, Context.BIND_AUTO_CREATE);
                synchronized (this) {
                    if (!closed) bound = success;
                    else if (success) context.unbindService(this);
                }
            } catch (SecurityException denied) {
                bound = false;
            }
            break;
        }
        if (!bound) onNullBinding(null);
    }

    @Override public void onServiceConnected(ComponentName name, IBinder binder) {
        Service service = binder instanceof Endpoint ? ((Endpoint) binder).service : null;
        handler.post(() -> {
            if (!closed) connected.accept(type.isInstance(service) ? type.cast(service) : null);
        });
    }

    @Override public void onNullBinding(ComponentName name) {
        onServiceConnected(name, null);
    }

    @Override public void onServiceDisconnected(ComponentName name) {
        handler.post(() -> {
            if (!closed) disconnected.run();
        });
    }

    @Override public void onBindingDied(ComponentName name) {
        onServiceDisconnected(name);
    }

    public void close() {
        synchronized (this) {
            if (closed) return;
            closed = true;
            if (!bound) return;
        }
        context.unbindService(this);
    }

    /** One-shot app link commands have no session to own the binding. */
    public static <S extends Service> void send(Context context, Class<S> type,
            String id, Consumer<S> command) {
        Objects.requireNonNull(id);
        class Delivery implements Consumer<S> {
            final TvServiceConnection<S> binding = new TvServiceConnection<>(
                    context, type, new Handler(context.getMainLooper()), this, this::close);
            void close() { binding.close(); }
            @Override public void accept(S service) {
                try {
                    if (service != null) command.accept(service);
                } finally {
                    close();
                }
            }
        }
        new Delivery().binding.bind(id);
    }

    /** A service may call notify methods inside onCreateSession, before the client is attached. */
    public static final class Events<C> {
        private final List<Consumer<C>> pending = new ArrayList<>();
        private final List<AdBuffer> buffers = new ArrayList<>();
        private Handler handler;
        private volatile C client;
        private boolean released;

        public synchronized void attach(Handler handler, C client) {
            if (released || this.client != null) throw new IllegalStateException();
            this.handler = handler;
            this.client = client;
            for (Consumer<C> event : pending) post(event);
            pending.clear();
        }

        public synchronized void post(Consumer<C> event) {
            if (released) return;
            if (client == null) {
                pending.add(event);
            } else {
                handler.post(() -> {
                    C target = client;
                    if (target != null) event.accept(target);
                });
            }
        }

        // The sender may close its own shared memory immediately. The recipient owns a
        // separate descriptor, or we close it if the link or session goes away first.
        public synchronized void postBuffer(AdBuffer buffer, BiPredicate<C, AdBuffer> deliver) {
            if (released) return;
            final AdBuffer copy;
            try {
                copy = AdBuffer.dupAdBuffer(buffer);
            } catch (java.io.IOException error) {
                android.util.Log.w("TvServiceConnection", "Cannot duplicate ad buffer", error);
                return;
            }
            if (copy == null) return;
            buffers.add(copy);
            post(client -> {
                synchronized (Events.this) {
                    if (!buffers.remove(copy)) return;
                }
                if (!deliver.test(client, copy)) copy.getSharedMemory().close();
            });
        }

        public synchronized void release() {
            released = true;
            for (AdBuffer buffer : buffers) buffer.getSharedMemory().close();
            buffers.clear();
            pending.clear();
            client = null;
            handler = null;
        }
    }

    /** Refresh local services on lookup. Ignore malformed metadata for individual providers. */
    public static final class Catalog<I, C> {
        public final Callbacks<C> callbacks = new Callbacks<>();
        private final Class<? extends Service> type;
        private final BiFunction<Context, ComponentName, I> parse;
        private final BiConsumer<C, String> added;
        private final BiConsumer<C, String> removed;
        private Map<String, I> known;

        public Catalog(Class<? extends Service> type, BiFunction<Context, ComponentName, I> parse,
                BiConsumer<C, String> added, BiConsumer<C, String> removed) {
            this.type = type;
            this.parse = parse;
            this.added = added;
            this.removed = removed;
        }

        public List<I> list(Context context) {
            Map<String, I> current = new LinkedHashMap<>();
            Map<String, I> previous;
            synchronized (this) {
                previous = known;
                for (ComponentName name : providers(context, type)) {
                    String id = name.flattenToShortString();
                    try {
                        I info = previous == null ? null : previous.get(id);
                        current.put(id, info != null ? info : parse.apply(context, name));
                    } catch (IllegalArgumentException | IllegalStateException malformed) {
                        android.util.Log.w("TvServiceConnection", "Invalid TV provider " + id, malformed);
                    }
                }
                known = current;
            }
            if (previous != null) {
                for (String id : previous.keySet()) {
                    if (!current.containsKey(id)) callbacks.dispatch(c -> removed.accept(c, id));
                }
                for (String id : current.keySet()) {
                    if (!previous.containsKey(id)) callbacks.dispatch(c -> added.accept(c, id));
                }
            }
            return new ArrayList<>(current.values());
        }

        public synchronized boolean contains(String id) {
            return known != null && known.containsKey(id);
        }

        public synchronized boolean update(String id, I info) {
            if (!contains(id)) return false;
            known = new LinkedHashMap<>(known);
            known.put(id, info);
            return true;
        }
    }

    /** Manager callbacks are registered by identity and may use different executors. */
    public static final class Callbacks<C> {
        private static final class Registration<C> {
            final C callback;
            final Executor executor;

            Registration(C callback, Executor executor) {
                this.callback = Objects.requireNonNull(callback);
                this.executor = Objects.requireNonNull(executor);
            }
        }

        private final List<Registration<C>> records = new ArrayList<>();

        public synchronized void add(C callback, Executor executor) {
            records.add(new Registration<>(callback, executor));
        }

        public synchronized void remove(C callback) {
            Objects.requireNonNull(callback);
            for (int i = 0; i < records.size(); ++i) {
                if (records.get(i).callback == callback) {
                    records.remove(i);
                    return;
                }
            }
        }

        public void dispatch(Consumer<C> event) {
            List<Registration<C>> snapshot;
            synchronized (this) {
                snapshot = new ArrayList<>(records);
            }
            for (Registration<C> record : snapshot) {
                record.executor.execute(() -> event.accept(record.callback));
            }
        }
    }
}
