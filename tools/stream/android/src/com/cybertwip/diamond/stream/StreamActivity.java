// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import android.app.Activity;
import android.app.Dialog;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.res.ColorStateList;
import android.graphics.Insets;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.hardware.input.InputManager;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbManager;
import android.os.Bundle;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowInsets;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.ImageButton;
import android.widget.Switch;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;

public final class StreamActivity extends Activity implements Session.Viewer {
    private static final int INK = 0xffe5edf8, MUTED = 0xff98afc9, ACCENT = 0xff62caff;
    private static final int CARD = 0xff131f30, FIELD = 0xff1d2d43, BLUE = 0xff2369e8;
    private static final int[] RATES = {24, 30, 60};
    private static final String PERMISSION = "com.cybertwip.diamond.stream.USB_PERMISSION";

    private UsbManager usb;
    private Output output;
    private Session session;
    private AndroidInput input;
    private WiredGamepad wired;
    private boolean resumed, controlsAvailable;
    private ImageButton controls;
    private ImageButton sound;
    private boolean muted, audioAvailable = true;
    private TextView padInfo, keyboardInfo, sharingInfo;
    private Dialog controlsDialog;
    private Thread discovery;
    private final TreeMap<String, UsbDevice> devices = new TreeMap<>();
    private final Set<String> peers = new TreeSet<>();
    private String manual, source, pending;
    private boolean identityPresent, sourceSelected;
    private boolean stopping, started;
    private int target;

    private TextView status, sourceButton, scan, enter, start, destination, send, measured, note, placeholder;
    private final TextView[] choices = new TextView[RATES.length];

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        setVolumeControlStream(android.media.AudioManager.STREAM_MUSIC);
        muted = getPreferences(MODE_PRIVATE).getBoolean("muted", false);
        usb = getSystemService(UsbManager.class);
        target = getPreferences(MODE_PRIVATE).getInt("target", 30);
        if (target != 24 && target != 60) target = 30;
        manual = getPreferences(MODE_PRIVATE).getString("ip", null);
        if (manual != null && Discovery.address(manual) == null) manual = null;
        input = new AndroidInput(getSystemService(InputManager.class), this::refreshControls);
        wired = new WiredGamepad(this, usb, input, this::refreshControls);
        output = new Output(this, this::refreshOutput);
        build();
        IntentFilter filter = new IntentFilter(PERMISSION);
        filter.addAction(WiredGamepad.PERMISSION);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_ATTACHED);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_DETACHED);
        registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED);
    }

    @Override protected void onStart() {
        super.onStart();
        started = true;
        input.start();
        output.start();
        findSources();
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        refreshControls();
    }

    @Override protected void onPause() {
        resumed = false;
        input.focus(false);
        super.onPause();
    }

    @Override protected void onStop() {
        started = false;
        if (discovery != null) discovery.interrupt();
        discovery = null;
        stopStream();
        wired.enable(false);
        input.stop();
        output.stop();
        super.onStop();
    }

    @Override protected void onDestroy() {
        if (controlsDialog != null) controlsDialog.dismiss();
        unregisterReceiver(receiver);
        super.onDestroy();
    }

    private final BroadcastReceiver receiver = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            if (WiredGamepad.PERMISSION.equals(intent.getAction())) {
                wired.permission(intent.getIdentifier());
            } else if (PERMISSION.equals(intent.getAction())) {
                if (pending == null) return;
                UsbDevice device = usb.getDeviceList().get(pending);
                pending = null;
                if (device == null || !usb.hasPermission(device)) {
                    message("Allow USB access on this phone to start the stream.");
                    refresh();
                } else if (started) {
                    begin(device);
                }
            } else {
                wired.scan();
                if (session != null && devices.containsKey(source) && !usb.getDeviceList().containsKey(source))
                    stopStream();
                if (started) findSources();
            }
        }
    };

    private void findSources() {
        if (session != null || pending != null) return;
        devices.clear();
        for (UsbDevice device : usb.getDeviceList().values())
            if (Usb.matches(device)) devices.put(device.getDeviceName(), device);
        if (discovery != null) {
            refresh();
            return;
        }
        discovery = new Thread(() -> {
            Thread self = Thread.currentThread();
            boolean hasKey = HostKey.present();
            Set<String> result = new TreeSet<>();
            try { result.addAll(Discovery.find()); }
            catch (IOException | SecurityException ignored) { /* Manual IP remains available. */ }
            runOnUiThread(() -> {
                if (self != discovery) return;
                discovery = null;
                if (session == null && pending == null) {
                    identityPresent = hasKey;
                    peers.clear();
                    peers.addAll(result);
                }
                refresh();
            });
        }, "Stream discovery");
        discovery.start();
        refresh();
    }

    private List<String> sources() {
        return Discovery.choices(devices.keySet(), peers, manual, identityPresent);
    }

    private String sourceLabel(String id) {
        if (id == null) return discovery == null ? "No handheld found" : "Looking for handhelds…";
        UsbDevice device = devices.get(id);
        if (device != null) return "USB    J36 Ultra" + (devices.size() > 1 ? "  ·  " + device.getDeviceId() : "");
        return "Wi-Fi    " + id;
    }

    private void chooseSource() {
        List<String> list = sources();
        String[] names = new String[list.size()];
        for (int i = 0; i < names.length; i++) names[i] = sourceLabel(list.get(i));
        new AlertDialog.Builder(this).setTitle("Handheld").setItems(names, (dialog, which) -> {
            source = list.get(which);
            sourceSelected = true;
            message(null);
            refresh();
        }).show();
    }

    private void enterIp() {
        EditText entry = new EditText(this);
        entry.setHint("192.168.0.22");
        entry.setInputType(InputType.TYPE_CLASS_PHONE);
        entry.setText(manual);
        entry.setSingleLine();
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("Handheld IP address")
                .setView(entry).setNegativeButton("Cancel", null).setPositiveButton("Select", null).show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(view -> {
            InetAddress address = Discovery.address(entry.getText().toString());
            if (address == null) {
                entry.setError("Enter a private IPv4 address.");
                return;
            }
            source = manual = address.getHostAddress();
            sourceSelected = true;
            getPreferences(MODE_PRIVATE).edit().putString("ip", manual).apply();
            message(null);
            refresh();
            dialog.dismiss();
        });
    }

    private void startStream() {
        if (session != null) {
            stopStream();
            return;
        }
        UsbDevice device = devices.get(source);
        message(null);
        if (device != null && !usb.hasPermission(device)) {
            pending = source;
            refresh();
            Intent request = new Intent(PERMISSION).setPackage(getPackageName());
            usb.requestPermission(device, PendingIntent.getBroadcast(this, 0, request, PendingIntent.FLAG_IMMUTABLE));
        } else {
            begin(device);
        }
    }

    private void begin(UsbDevice device) {
        final String id = source;
        session = new Session(prompt -> {
            if (device != null) return new Usb().connect(usb, device, HostKey.load(true), prompt);
            InetAddress ip = Discovery.address(id);
            if (ip == null) throw new IOException("Select a handheld first.");
            return Lan.connect(new InetSocketAddress(ip, Discovery.PORT), HostKey.load(false));
        }, this, target, input.pad);
        session.mute(muted);
        session.start();
        getWindow().getDecorView().setKeepScreenOn(true);
        refresh();
    }

    private void stopStream() {
        if (session == null) return;
        stopping = true;
        input.focus(false);
        session.stopStreaming();
        output.clear();
        refresh();
    }

    private void message(String text) {
        note.setText(text);
        note.setVisibility(text == null ? View.GONE : View.VISIBLE);
    }

    @Override public void pairing(String code) {
        status.setText(code == null ? "Connecting" : "Pairing");
        message(code == null ? null : "Match this key on the J36 and approve Diamond Stream.\n" + code);
    }

    @Override public void frame(int[] pixels) { output.frame(pixels); }

    @Override public void fps(float fps) {
        measured.setText(String.format(Locale.ROOT, "%.1f FPS", fps));
    }

    @Override public void ended(Session ended, String error) {
        if (session != ended) return;
        session = null;
        stopping = false;
        controlsAvailable = false;
        audioAvailable(true, false);
        getWindow().getDecorView().setKeepScreenOn(false);
        output.clear();
        measured.setText("— FPS");
        message(error);
        if (started) findSources();
    }

    private void refresh() {
        List<String> list = sources();
        boolean ready = session == null && pending == null;
        if (ready) {
            sourceSelected &= list.contains(source);
            // USB enumeration completes first. Wait for Wi-Fi before picking automatically.
            if (!sourceSelected) source = discovery != null || list.isEmpty() ? null : list.get(0);
        }
        boolean selectable = list.size() > 1 && ready;
        sourceButton.setText(sourceLabel(source) + (selectable ? "    ▾" : ""));
        enable(sourceButton, selectable);
        sourceButton.setAlpha(1f);
        scan.setText(discovery == null ? "Refresh" : "Searching…");
        enable(scan, ready && discovery == null);
        enable(enter, ready);
        start.setText(stopping ? "Stopping…" : session != null ? "Stop stream" : "Start stream");
        enable(start, pending == null && !stopping && source != null);
        start.setBackground(pill(session == null ? BLUE : FIELD, 9));
        refreshOutput();
    }

    private void refreshOutput() {
        boolean multiple = output.displays.size() > 1;
        boolean choose = multiple && !output.showing();
        destination.setText(output.label(output.destination()) + (choose ? "    ▾" : ""));
        destination.setBackground(choose ? pill(FIELD, 8) : null);
        enable(destination, choose);
        destination.setAlpha(1f);
        enable(send, output.live());
        send.setText(output.showing() ? "Stop display" :
                output.destination().getDisplayId() == getDisplay().getDisplayId() ? "Full screen" : "Send to display");
        placeholder.setVisibility(output.live() ? View.GONE : View.VISIBLE);
        status.setText(stopping ? "Stopping" : output.live() ? "●  Live" :
                session != null ? "Connecting" : pending != null ? "Permission" : "Ready");
        status.setTextColor(output.live() ? 0xff55e3c0 : MUTED);
        refreshControls();
    }

    private void chooseDisplay() {
        if (output.displays.size() < 2) return;
        String[] names = new String[output.displays.size()];
        int[] ids = new int[names.length];
        for (int i = 0; i < names.length; ++i) {
            names[i] = output.label(output.displays.get(i));
            ids[i] = output.displays.get(i).getDisplayId();
        }
        new AlertDialog.Builder(this).setTitle("Display output").setItems(names, (dialog, which) -> {
            output.selected = ids[which];
            refreshOutput();
        }).show();
    }

    @Override public void controlsAvailable(boolean available) {
        controlsAvailable = available;
        if (!available && (input.gamepad || input.keyboard))
            message("Video only. Install the latest dashboard and apps OTA to use controls.");
        refreshControls();
    }

    @Override public void audioAvailable(boolean available, boolean failed) {
        audioAvailable = available;
        if (failed) message("Could not play audio on this device. Video will continue.");
        String label = !available ? "Audio unavailable for this stream" : muted ? "Unmute audio" : "Mute audio";
        sound.setEnabled(available);
        sound.setContentDescription(label);
        sound.setTooltipText(label);
        sound.setImageResource(available && !muted ? R.drawable.sound : R.drawable.muted);
        sound.setColorFilter(!available ? 0xff61738a : muted ? MUTED : ACCENT);
    }

    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (input != null) {
            if (focused) refreshControls();
            else input.focus(false);
        }
    }

    @Override public boolean dispatchKeyEvent(KeyEvent event) {
        if (event.getKeyCode() == KeyEvent.KEYCODE_ESCAPE && output.showing()) {
            if (event.getAction() == KeyEvent.ACTION_DOWN) output.close();
            return true;
        }
        return input.key(event) || super.dispatchKeyEvent(event);
    }

    @Override public boolean dispatchGenericMotionEvent(MotionEvent event) {
        return input.motion(event) || super.dispatchGenericMotionEvent(event);
    }

    private void refreshControls() {
        boolean live = started && output.live() && !stopping && controlsAvailable;
        wired.enable(live && input.gamepad);
        input.focus(resumed && hasWindowFocus() && live
                && (controlsDialog == null || !controlsDialog.isShowing()));
        boolean selected = input.gamepad || input.keyboard;
        boolean unavailable = output.live() && !controlsAvailable;
        controls.setSelected(selected);
        controls.setBackground(pill(selected && !unavailable ? BLUE : CARD, 12));
        controls.setColorFilter(unavailable && selected ? 0xffffcd8a : selected ? INK : ACCENT);
        if (controlsDialog != null) {
            padInfo.setText(input.padName != null ? input.padName : wired.status != null ? wired.status :
                    input.gamepad && !live ? "Wired USB access starts with the stream" : "Connect a USB or Bluetooth controller");
            keyboardInfo.setText(input.keyboardName == null ? "No external keyboard connected" : input.keyboardName);
            sharingInfo.setText(unavailable ? "Update the J36 to share controls on this connection."
                    : "Input goes to the J36 only while the live viewer has focus.");
            sharingInfo.setTextColor(unavailable ? 0xffffcd8a : MUTED);
        }
    }

    private TextView inputSwitch(LinearLayout panel, String title, boolean controller) {
        Switch toggle = new Switch(this);
        toggle.setText(title);
        toggle.setTextColor(INK);
        toggle.setTextSize(16);
        toggle.setChecked(controller ? input.gamepad : input.keyboard);
        toggle.setOnCheckedChangeListener((button, checked) -> {
            if (controller) input.gamepad = checked;
            else input.keyboard = checked;
            refreshControls();
        });
        add(panel, toggle, 43, 6, 0);
        TextView info = text("", 13, MUTED);
        info.setSingleLine();
        info.setEllipsize(TextUtils.TruncateAt.END);
        add(panel, info, 22, 0, 0);
        return info;
    }

    private void mapping(LinearLayout panel, String name, String keys) {
        LinearLayout row = box(false);
        add(row, text(name, 14, INK), 31, 0, 1);
        TextView key = text(keys, 13, 0xffbcdffd);
        key.setBackground(shape(FIELD, 6));
        key.setPadding(dp(10), 0, dp(10), 0);
        add(row, key, 27, 4, 0);
        add(panel, row, 31, 4, 0);
    }

    private void showControls() {
        Dialog dialog = new Dialog(this);
        controlsDialog = dialog;
        dialog.requestWindowFeature(android.view.Window.FEATURE_NO_TITLE);
        dialog.getWindow().setBackgroundDrawable(shape(CARD, 18));
        LinearLayout panel = box(true);
        panel.setPadding(dp(18), dp(14), dp(18), dp(15));
        add(panel, text("Controls", 21, INK), 32, 0, 0);
        sharingInfo = text("", 14, MUTED);
        add(panel, sharingInfo, -2, 5, 0);
        padInfo = inputSwitch(panel, "GIP / HID gamepads", true);
        keyboardInfo = inputSwitch(panel, "External keyboard", false);
        add(panel, text("Keyboard map", 15, ACCENT), 25, 18, 0);
        mapping(panel, "Left stick", "W   A   S   D");
        mapping(panel, "Right stick", "Arrow keys");
        mapping(panel, "D-pad", "T   F   G   H");
        mapping(panel, "A   B   X   Y", "J   K   U   I");
        mapping(panel, "L   R   L2   R2", "Q   E   1   3");
        mapping(panel, "L3   /   R3", "Z   /   X");
        mapping(panel, "Start   /   Select", "Enter   /   Backspace");
        mapping(panel, "Menu", "Tab");
        mapping(panel, "Exit full screen", "Esc");
        TextView done = button("Done", dialog::dismiss);
        done.setBackground(pill(BLUE, 9));
        add(panel, done, 46, 18, 0);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(panel, -1, -2);
        dialog.setContentView(scroll);
        dialog.setOnDismissListener(ignored -> {
            controlsDialog = null;
            sharingInfo = padInfo = keyboardInfo = null;
            refreshControls();
        });
        dialog.show();
        int width = getWindowManager().getCurrentWindowMetrics().getBounds().width();
        dialog.getWindow().setLayout(Math.min(dp(400), width - dp(24)), -2);
        refreshControls();
    }

    private void rate(int fps) {
        target = fps;
        if (session != null) session.setTarget(fps);
        getPreferences(MODE_PRIVATE).edit().putInt("target", fps).apply();
        for (int i = 0; i < choices.length; i++) {
            boolean selected = RATES[i] == fps;
            choices[i].setBackground(pill(selected ? BLUE : FIELD, 8));
            choices[i].setSelected(selected);
        }
    }

    private static void enable(TextView button, boolean enabled) {
        button.setEnabled(enabled);
        button.setFocusable(enabled);
        button.setClickable(enabled);
        button.setAlpha(enabled ? 1f : .5f);
    }

    private int dp(float n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private GradientDrawable shape(int color, int radius) {
        GradientDrawable result = new GradientDrawable();
        result.setColor(color);
        result.setCornerRadius(dp(radius));
        return result;
    }

    private RippleDrawable pill(int color, int radius) {
        return new RippleDrawable(ColorStateList.valueOf(0x40ffffff), shape(color, radius), null);
    }

    private LinearLayout box(boolean vertical) {
        LinearLayout group = new LinearLayout(this);
        group.setOrientation(vertical ? LinearLayout.VERTICAL : LinearLayout.HORIZONTAL);
        group.setGravity(Gravity.CENTER_VERTICAL);
        return group;
    }

    private LinearLayout card() {
        LinearLayout card = box(true);
        GradientDrawable fill = shape(CARD, 15);
        fill.setStroke(dp(1), 0xff263e59);
        card.setBackground(fill);
        card.setPadding(dp(13), dp(10), dp(13), dp(12));
        return card;
    }

    private TextView text(String label, int sp, int color) {
        TextView value = new TextView(this);
        value.setGravity(Gravity.CENTER_VERTICAL);
        value.setTextSize(sp);
        value.setTextColor(color);
        value.setText(label);
        return value;
    }

    private TextView button(String label, Runnable click) {
        TextView button = text(label, 14, INK);
        button.setGravity(Gravity.CENTER);
        button.setSingleLine(true);
        button.setEllipsize(TextUtils.TruncateAt.END);
        button.setBackground(pill(FIELD, 8));
        button.setFocusable(true);
        button.setOnClickListener(view -> click.run());
        button.setAccessibilityDelegate(new View.AccessibilityDelegate() {
            @Override public void onInitializeAccessibilityNodeInfo(View host, android.view.accessibility.AccessibilityNodeInfo node) {
                super.onInitializeAccessibilityNodeInfo(host, node);
                if (host.isClickable()) node.setClassName("android.widget.Button");
            }
        });
        return button;
    }

    private void add(LinearLayout parent, View child, int height, int gap, float weight) {
        boolean row = parent.getOrientation() == LinearLayout.HORIZONTAL;
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(row ? (weight > 0 ? 0 : -2) : -1,
                height < 0 ? height : dp(height), weight);
        if (row) params.setMarginStart(dp(gap));
        else params.topMargin = dp(gap);
        parent.addView(child, params);
    }

    private void build() {
        LinearLayout root = box(true);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            v.setPadding(bars.left + dp(14), bars.top, bars.right + dp(14), bars.bottom);
            return insets;
        });
        LinearLayout header = box(false);
        ImageView icon = new ImageView(this);
        icon.setImageResource(R.drawable.diamond);
        header.addView(icon, dp(32), dp(32));
        TextView title = text("Diamond Stream", 20, INK);
        title.setSingleLine(true);
        title.setAutoSizeTextTypeUniformWithConfiguration(13, 20, 1, android.util.TypedValue.COMPLEX_UNIT_SP);
        add(header, title, 54, 10, 1);
        controls = new ImageButton(this);
        controls.setImageResource(R.drawable.gamepad);
        controls.setContentDescription("Controls");
        controls.setTooltipText("Controls");
        controls.setOnClickListener(view -> showControls());
        header.addView(controls, dp(44), dp(42));
        status = text("Ready", 13, MUTED);
        status.setPadding(dp(12), 0, dp(12), 0);
        status.setBackground(shape(CARD, 16));
        add(header, status, 29, 7, 0);
        add(root, header, 56, 0, 0);

        LinearLayout body = box(true);
        body.setGravity(Gravity.TOP);
        add(root, body, 0, 0, 1);
        LinearLayout preview = card();
        LinearLayout caption = box(false);
        add(caption, text("Preview", 16, INK), 24, 0, 1);
        add(caption, text("640 × 480    /    4:3", 12, MUTED), 24, 0, 0);
        sound = new ImageButton(this);
        sound.setBackground(pill(FIELD, 9));
        sound.setOnClickListener(view -> {
            muted = !muted;
            getPreferences(MODE_PRIVATE).edit().putBoolean("muted", muted).apply();
            if (session != null) session.mute(muted);
            audioAvailable(audioAvailable, false);
        });
        LinearLayout.LayoutParams audioParams = new LinearLayout.LayoutParams(dp(44), dp(38));
        audioParams.setMarginStart(dp(10));
        caption.addView(sound, audioParams);
        audioAvailable(true, false);
        add(preview, caption, 38, 0, 0);
        FrameLayout picture = new FrameLayout(this);
        picture.setBackground(shape(0xff04080d, 8));
        picture.setClipToOutline(true);
        picture.addView(output.preview, -1, -1);
        placeholder = text("Waiting for video", 14, MUTED);
        placeholder.setGravity(Gravity.CENTER);
        picture.addView(placeholder, -1, -1);
        add(preview, picture, 0, 8, 1);

        LinearLayout controls = box(true);
        LinearLayout connect = card();
        LinearLayout line = box(false);
        add(line, text("Handheld", 16, INK), 40, 0, 1);
        scan = button("Refresh", this::findSources);
        enter = button("Enter IP", this::enterIp);
        for (TextView button : new TextView[]{scan, enter}) {
            button.setTextColor(ACCENT);
            button.setTextSize(13);
            button.setPadding(dp(7), 0, dp(7), 0);
            button.setBackground(pill(CARD, 7));
            add(line, button, 40, 0, 0);
        }
        add(connect, line, 40, 0, 0);
        LinearLayout sourceLine = box(false);
        sourceButton = button("", this::chooseSource);
        add(sourceLine, sourceButton, 44, 0, 1);
        add(connect, sourceLine, 44, 4, 0);
        LinearLayout rates = box(false);
        for (int i = 0; i < RATES.length; i++) {
            int fps = RATES[i];
            choices[i] = button(fps + " FPS", () -> rate(fps));
            add(rates, choices[i], 44, i == 0 ? 0 : 6, 1);
        }
        add(connect, rates, 44, 8, 0);
        rate(target);
        start = button("Start stream", this::startStream);
        add(connect, start, 46, 8, 0);
        note = text("", 14, 0xffffcd8a);
        note.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(connect, note, -2, 10, 0);
        message(null);
        add(controls, connect, -2, 0, 0);

        LinearLayout displays = card();
        LinearLayout screen = box(false);
        TextView displayHeading = text("Display output", 16, INK);
        add(screen, displayHeading, 44, 0, 1);
        destination = button("", this::chooseDisplay);
        add(screen, destination, 44, 6, 1);
        add(displays, screen, 44, 0, 0);
        send = button("Full screen", () -> {
            if (output.showing()) output.close();
            else output.present();
        });
        send.setBackground(pill(BLUE, 9));
        add(displays, send, 46, 6, 0);
        add(controls, displays, -2, 10, 0);

        // Keep the whole preview visible if the controls have to scroll, including
        // when the system keyboard or a pairing message reduces the available space.
        ScrollView scroll = new ScrollView(this);
        scroll.addView(controls, -1, -2);
        body.addView(preview, -1, dp(200));
        body.addView(scroll);
        body.addOnLayoutChangeListener((view, l, t, r, b, oldL, oldT, oldR, oldB) -> {
            if (r - l == oldR - oldL && b - t == oldB - oldT) return;
            int width = r - l, height = b - t;
            boolean wide = width >= dp(620);
            boolean compact = wide && height < dp(344);
            body.setOrientation(wide ? LinearLayout.HORIZONTAL : LinearLayout.VERTICAL);
            int portrait = Math.min((width - dp(26)) * 3 / 4 + dp(68), Math.max(dp(150), height - dp(354)));
            preview.setLayoutParams(new LinearLayout.LayoutParams(wide ? 0 : -1, wide ? -1 : portrait, wide ? 1 : 0));
            LinearLayout.LayoutParams panel = new LinearLayout.LayoutParams(wide ? dp(312) : -1,
                    wide ? -1 : 0, wide ? 0 : 1);
            panel.setMarginStart(wide ? dp(12) : 0);
            panel.topMargin = wide ? 0 : dp(10);
            scroll.setLayoutParams(panel);
            if (compact != (start.getParent() == sourceLine)) {
                ((LinearLayout) start.getParent()).removeView(start);
                ((LinearLayout) send.getParent()).removeView(send);
                displayHeading.setVisibility(compact ? View.GONE : View.VISIBLE);
                displays.setPadding(dp(13), dp(compact ? 2 : 10), dp(13), dp(compact ? 2 : 12));
                if (compact) {
                    add(sourceLine, start, 44, 6, 1);
                    add(screen, send, 44, 6, 1);
                } else {
                    connect.removeView(note);
                    add(connect, start, 46, 8, 0);
                    add(connect, note, -2, 10, 0);
                    add(displays, send, 46, 6, 0);
                }
            }
        });
        measured = text("— FPS", 13, MUTED);
        add(root, measured, 34, 0, 0);
        setContentView(root);
    }
}
