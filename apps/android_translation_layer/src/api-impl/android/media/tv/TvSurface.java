// SPDX-License-Identifier: GPL-3.0-only
package android.media.tv;

import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.media.tv.ad.TvAdService;
import android.media.tv.interactive.TvInteractiveAppService;
import android.util.AttributeSet;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.ViewGroup;

import java.util.Objects;
import java.util.concurrent.Executor;
import java.util.function.BiConsumer;
import java.util.function.Consumer;
import java.util.function.Supplier;

/** Surface lifecycle shared by the TV input, interactive application and ad views. @hide */
public final class TvSurface implements SurfaceHolder.Callback {
    public interface Resize {
        void changed(int format, int width, int height);
    }

    public final SurfaceView view;
    private final ViewGroup parent;
    private Consumer<Surface> output;
    private Resize resize;
    private Supplier<View> createOverlay;
    private BiConsumer<Integer, Integer> sizeChanged;
    private View overlay;
    private boolean enabled;
    private boolean overlayAllowed = true;
    private boolean attached;
    private boolean visible = true;
    private Rect frame;
    private Surface surface;
    private boolean changed;
    private int format, width, height;
    private int overlayWidth, overlayHeight;

    public TvSurface(ViewGroup parent, AttributeSet attrs, int style, boolean translucent) {
        this.parent = parent;
        view = new SurfaceView(parent.getContext(), attrs, style);
        view.setSecure(true);
        if (translucent) {
            view.getHolder().setFormat(PixelFormat.TRANSLUCENT);
            view.setZOrderMediaOverlay(true);
        }
        view.getHolder().addCallback(this);
        parent.addView(view);
    }

    @Override public void surfaceCreated(SurfaceHolder holder) {
        surface = holder.getSurface();
        if (output != null) output.accept(surface);
    }

    @Override public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {
        this.format = format;
        this.width = width;
        this.height = height;
        changed = true;
        if (resize != null) resize.changed(format, width, height);
    }

    @Override public void surfaceDestroyed(SurfaceHolder holder) {
        surface = null;
        changed = false;
        if (output != null) output.accept(null);
    }

    public void attach(Consumer<Surface> output, Resize resize, Supplier<View> createOverlay,
            BiConsumer<Integer, Integer> sizeChanged) {
        this.output = output;
        this.resize = resize;
        this.createOverlay = createOverlay;
        this.sizeChanged = sizeChanged;
        if (surface != null) {
            output.accept(surface);
            if (changed) resize.changed(format, width, height);
        }
        updateOverlay();
    }

    public void release() {
        if (output != null) output.accept(null);
        output = null;
        resize = null;
        createOverlay = null;
        sizeChanged = null;
        setEnabled(false);
        frame = null;
        overlayWidth = overlayHeight = 0;
        parent.requestLayout();
    }

    public void setAttached(boolean attached) {
        this.attached = attached;
        updateOverlay();
    }

    public void setVisibility(int visibility) {
        visible = visibility == View.VISIBLE;
        view.setVisibility(visibility);
        updateOverlay();
    }

    public void setOverlayAllowed(boolean allowed) {
        overlayAllowed = allowed;
        updateOverlay();
    }

    public void setEnabled(boolean enabled) {
        this.enabled = enabled;
        updateOverlay();
    }

    // Use a child view for an in-process overlay. ATL has no separate TV overlay window.
    private void updateOverlay() {
        if (attached && visible && enabled && overlayAllowed && createOverlay != null) {
            if (overlay == null) {
                overlay = createOverlay.get();
                if (overlay != null) parent.addView(overlay);
            }
        } else if (overlay != null) {
            parent.removeView(overlay);
            overlay = null;
        }
    }

    public void setFrame(Rect frame) {
        this.frame = frame;
        parent.requestLayout();
    }

    public static Rect frame(int left, int top, int right, int bottom) {
        if (left > right || top > bottom) throw new IllegalArgumentException("Invalid parameter");
        return new Rect(left, top, right, bottom);
    }

    public void measure(int widthSpec, int heightSpec) {
        view.measure(widthSpec, heightSpec);
        if (overlay != null) overlay.measure(widthSpec, heightSpec);
    }

    public void layout(int width, int height) {
        if (frame == null) view.layout(0, 0, width, height);
        else view.layout(frame.left, frame.top, frame.right, frame.bottom);
        if (overlay != null) overlay.layout(0, 0, width, height);
        if (sizeChanged != null && (width != overlayWidth || height != overlayHeight)) {
            overlayWidth = width;
            overlayHeight = height;
            sizeChanged.accept(width, height);
        }
    }

    /** Deliver view callbacks through the registered executor. Invalidate queued work on reset. */
    public static final class Client<C> {
        public final TvSurface surface;
        private Executor executor;
        private C callback;
        private String serviceId;
        private long generation;
        private Links links;
        private Object linkedSession;

        public Client(TvSurface surface) {
            this.surface = surface;
        }

        public synchronized void setCallback(Executor executor, C callback) {
            this.callback = Objects.requireNonNull(callback);
            this.executor = executor;
            generation++;
        }

        public synchronized void clearCallback() {
            callback = null;
            executor = null;
            generation++;
        }

        public synchronized void begin(String serviceId) {
            this.serviceId = serviceId;
            generation++;
        }

        public void dispatch(BiConsumer<C, String> event) {
            final Executor target;
            final long token;
            synchronized (this) {
                target = executor;
                token = generation;
            }
            if (target == null) return;
            target.execute(() -> {
                C receiver;
                String id;
                synchronized (this) {
                    if (generation != token || serviceId == null) return;
                    receiver = callback;
                    id = serviceId;
                }
                event.accept(receiver, id);
            });
        }

        public boolean link(TvView view, Object session) {
            if (session == null) return false;
            if (view == null) {
                boolean linked = input() != null;
                if (linked) {
                    if (session == links.ad) links.ad = null;
                    if (session == links.interactive) links.interactive = null;
                }
                links = null;
                linkedSession = null;
                return linked;
            }
            if (view.links.input == null) return false;
            if (links != null) link(null, session);
            links = view.links;
            linkedSession = session;
            if (session instanceof TvAdService.Session) links.ad = (TvAdService.Session) session;
            else links.interactive = (TvInteractiveAppService.Session) session;
            return true;
        }

        private TvInputService.Session input() {
            if (links == null || (links.ad != linkedSession && links.interactive != linkedSession)) {
                return null;
            }
            return links.input;
        }

        public boolean input(Consumer<TvInputService.Session> action) {
            TvInputService.Session current = input();
            if (current == null) return false;
            action.accept(current);
            return true;
        }
    }

    /** Links belong to one input session, never to subsequent tunes on a different input. */
    public static final class Links {
        public TvInputService.Session input;
        public TvAdService.Session ad;
        public TvInteractiveAppService.Session interactive;

        void clear() {
            input = null;
            ad = null;
            interactive = null;
        }
    }
}
