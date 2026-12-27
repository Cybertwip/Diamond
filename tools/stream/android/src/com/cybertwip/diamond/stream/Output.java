// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import android.app.Activity;
import android.app.Presentation;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.hardware.display.DisplayManager;
import android.view.Display;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.window.OnBackInvokedCallback;
import android.window.OnBackInvokedDispatcher;
import java.util.ArrayList;
import java.util.List;

/** Feed both Android screens from the same UI-thread bitmap. */
final class Output implements DisplayManager.DisplayListener {
    private final Activity activity;
    private final DisplayManager manager;
    private final Runnable refresh;
    private final Bitmap picture = Bitmap.createBitmap(Frames.WIDTH, Frames.HEIGHT, Bitmap.Config.ARGB_8888);
    private final OnBackInvokedCallback back = this::close;
    final ImageView preview;
    private ImageView screen;
    private Presentation presentation;
    private int active = Display.INVALID_DISPLAY;
    final List<Display> displays = new ArrayList<>();
    int selected;
    private boolean live;

    Output(Activity activity, Runnable refresh) {
        this.activity = activity;
        this.refresh = refresh;
        manager = activity.getSystemService(DisplayManager.class);
        preview = image(activity);
        selected = activity.getDisplay().getDisplayId();
    }

    void start() {
        manager.registerDisplayListener(this, null);
        update();
    }

    void stop() {
        manager.unregisterDisplayListener(this);
        clear();
    }

    private ImageView image(Context context) {
        ImageView view = new ImageView(context);
        view.setBackgroundColor(Color.BLACK);
        view.setScaleType(ImageView.ScaleType.FIT_CENTER);
        view.setImageBitmap(picture);
        return view;
    }

    private void update() {
        displays.clear();
        Display local = activity.getDisplay();
        displays.add(local);
        for (Display display : manager.getDisplays(DisplayManager.DISPLAY_CATEGORY_PRESENTATION))
            if (display.getDisplayId() != local.getDisplayId()) displays.add(display);
        if (displays.stream().noneMatch(d -> d.getDisplayId() == selected)) {
            close();
            selected = local.getDisplayId();
        }
        refresh.run();
    }

    @Override public void onDisplayAdded(int id) { update(); }
    @Override public void onDisplayRemoved(int id) { update(); }
    @Override public void onDisplayChanged(int id) { update(); }

    String label(Display display) {
        return isLocal(display) ? "This screen" : display.getName();
    }

    private boolean isLocal(Display display) {
        return activity.getDisplay().getDisplayId() == display.getDisplayId();
    }

    Display destination() {
        for (Display display : displays) if (display.getDisplayId() == selected) return display;
        return activity.getDisplay();
    }

    boolean showing() { return active != Display.INVALID_DISPLAY; }
    boolean live() { return live; }

    void present() {
        Display display = destination();
        if (isLocal(display)) {
            screen = image(activity);
            screen.setOnClickListener(v -> close());
            screen.setContentDescription("Tap to return to the preview");
            activity.addContentView(screen, new FrameLayout.LayoutParams(-1, -1));
            activity.getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    OnBackInvokedDispatcher.PRIORITY_DEFAULT, back);
            WindowInsetsController bars = activity.getWindow().getInsetsController();
            bars.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            bars.hide(WindowInsets.Type.systemBars());
        } else {
            Presentation external = new Presentation(activity, display);
            screen = image(external.getContext());
            external.setContentView(screen);
            // Keep input on the viewer even when Android would focus the presentation.
            external.getWindow().addFlags(WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE);
            external.setOnDismissListener(dialog -> {
                if (presentation == external) {
                    presentation = null;
                    screen = null;
                    active = Display.INVALID_DISPLAY;
                    refresh.run();
                }
            });
            try {
                external.show();
            } catch (WindowManager.InvalidDisplayException failure) {
                screen = null;
                update();
                return;
            }
            presentation = external;
        }
        active = display.getDisplayId();
        refresh.run();
    }

    void close() {
        if (!showing()) return;
        if (presentation != null) {
            presentation.dismiss();
            presentation = null;
        } else {
            activity.getOnBackInvokedDispatcher().unregisterOnBackInvokedCallback(back);
            activity.getWindow().getInsetsController().show(WindowInsets.Type.systemBars());
            ((android.view.ViewGroup) screen.getParent()).removeView(screen);
        }
        active = Display.INVALID_DISPLAY;
        screen = null;
        refresh.run();
    }

    void clear() {
        close();
        live = false;
        picture.eraseColor(Color.BLACK);
        preview.invalidate();
        refresh.run();
    }

    void frame(int[] pixels) {
        picture.setPixels(pixels, 0, Frames.WIDTH, 0, 0, Frames.WIDTH, Frames.HEIGHT);
        preview.invalidate();
        if (screen != null) screen.invalidate();
        if (!live) {
            live = true;
            refresh.run();
        }
    }
}
