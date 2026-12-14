package org.diamond.ram64;

import android.app.Activity;
import android.app.ActivityManager;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Bundle;
import android.webkit.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class MainActivity extends Activity {
    private static final int DISCOVERY_PORT = 47664;
    private static final Pattern BEACON = Pattern.compile("Power Intelligence RAM64/1 ([0-9]{4,5})");
    private WebView web;
    private NsdManager nsd;
    private WifiManager.MulticastLock multicast;
    private Search search;
    private int generation;
    private boolean visible;

    // One DNS-SD browse at a time. Android's legacy resolver allows just
    // one in-flight resolution. Queue additional hosts and try all IPv4s.
    private final class Search implements NsdManager.DiscoveryListener {
        private final ArrayDeque<NsdServiceInfo> queue = new ArrayDeque<>();
        private boolean resolving;
        private volatile boolean stopped;
        private volatile DatagramSocket receiver;
        private long lastResult;

        void found(InetAddress host, int port) {
            if (!(host instanceof Inet4Address) || !host.isSiteLocalAddress() || port < 1024 || port > 65535) return;
            runOnUiThread(() -> {
                if (search != this) return;
                lastResult = android.os.SystemClock.elapsedRealtime();
                web.evaluateJavascript("window.ram64Found('" + host.getHostAddress() + "'," + port + "," + generation + ")", null);
            });
        }
        void browse() {
            if (search != this || nsd == null) return;
            try {
                nsd.discoverServices("_power-ram64._tcp", NsdManager.PROTOCOL_DNS_SD, this);
            } catch (RuntimeException denied) { failed(); }
        }
        void failed() {
            runOnUiThread(() -> {
                if (search != this) return;
                web.evaluateJavascript("window.ram64DiscoveryError(" + generation + ")", null);
                web.postDelayed(() -> {
                    if (search == this) { stopSearch(); startSearch(); }
                }, 5000);
            });
        }
        public void onStartDiscoveryFailed(String type,int code) { failed(); }
        public void onStopDiscoveryFailed(String type,int code) {}
        public void onDiscoveryStarted(String type) {}
        public void onDiscoveryStopped(String type) { if (!stopped) failed(); }
        public void onServiceLost(NsdServiceInfo info) {}
        public void onServiceFound(NsdServiceInfo info) {
            runOnUiThread(() -> {
                if (search != this || queue.size() >= 32) return;
                queue.add(info);
                resolveNext();
            });
        }
        private void resolveNext() {
            if (search != this || resolving || queue.isEmpty()) return;
            resolving = true;
            NsdServiceInfo service = queue.remove();
            try {
                nsd.resolveService(service, new NsdManager.ResolveListener() {
                    public void onResolveFailed(NsdServiceInfo info, int code) { finishResolve(true); }
                    public void onServiceResolved(NsdServiceInfo info) {
                        if (Build.VERSION.SDK_INT >= 34) {
                            for (InetAddress address : info.getHostAddresses()) found(address, info.getPort());
                        } else found(info.getHost(), info.getPort());
                        finishResolve(false);
                    }
                });
            } catch (RuntimeException unavailable) { finishResolve(true); }
        }
        void finishResolve(boolean retry) {
            runOnUiThread(() -> {
                if (search != this) return;
                resolving = false;
                if (retry) lastResult = 0;
                resolveNext();
            });
        }

        // Some access points filter multicast DNS. Only accept the exact
        // discovery marker and use the sender's private IPv4, never a URL.
        void listen() {
            try (DatagramSocket socket = new DatagramSocket(null)) {
                receiver = socket;
                if (stopped) return;
                socket.setReuseAddress(true);
                socket.bind(new InetSocketAddress(DISCOVERY_PORT));
                byte[] bytes = new byte[64];
                DatagramPacket packet = new DatagramPacket(bytes, bytes.length);
                while (!stopped) {
                    packet.setLength(bytes.length);
                    socket.receive(packet);
                    Matcher match = BEACON.matcher(new String(bytes, 0, packet.getLength(), StandardCharsets.US_ASCII));
                    if (match.matches()) found(packet.getAddress(), Integer.parseInt(match.group(1)));
                }
            } catch (IOException | SecurityException unavailable) {
                // DNS-SD continues even when this optional port is occupied.
            }
        }
        void close() {
            stopped = true;
            DatagramSocket socket = receiver;
            if (socket != null) socket.close();
            try { if (nsd != null) nsd.stopServiceDiscovery(this); } catch (RuntimeException ignored) {}
        }
    }

    private void startSearch() {
        if (!visible || generation <= 0 || search != null) return;
        try {
            if (multicast != null && !multicast.isHeld()) multicast.acquire();
        } catch (SecurityException ignored) {}
        search = new Search();
        new Thread(search::listen,"RAM64 discovery").start();
        search.browse();
    }
    private void stopSearch() {
        Search previous = search;
        search = null;
        if (previous != null) previous.close();
        if (multicast != null && multicast.isHeld()) multicast.release();
    }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        nsd = getSystemService(NsdManager.class);
        WifiManager wifi = getApplicationContext().getSystemService(WifiManager.class);
        if (wifi != null) multicast = wifi.createMulticastLock("RAM64:discovery");
        web = new WebView(this);
        setContentView(web);
        web.setOnApplyWindowInsetsListener((view,insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(),insets.getSystemWindowInsetTop(),
                            insets.getSystemWindowInsetRight(),insets.getSystemWindowInsetBottom());
            return insets;
        });
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.addJavascriptInterface(new Bridge(), "RAM64Android");
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) { return true; }
        });
        try (InputStream source=getAssets().open("index.html"); ByteArrayOutputStream out=new ByteArrayOutputStream()) {
            byte[] buf=new byte[8192];
            for (int n; (n=source.read(buf))>0;) out.write(buf,0,n);
            web.loadDataWithBaseURL("http://127.0.0.1/",out.toString("UTF-8"),"text/html","UTF-8",null);
        } catch (IOException err) { throw new IllegalStateException(err); }
    }
    public final class Bridge {
        @JavascriptInterface public int cpus() { return Runtime.getRuntime().availableProcessors(); }
        @JavascriptInterface public int memoryMiB() {
            ActivityManager.MemoryInfo info = new ActivityManager.MemoryInfo();
            getSystemService(ActivityManager.class).getMemoryInfo(info);
            return (int)(info.totalMem >> 20);
        }
        @JavascriptInterface public void discover(int id) {
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                generation = id;
                if (id <= 0 || (search != null && android.os.SystemClock.elapsedRealtime()-search.lastResult >= 14000))
                    stopSearch();
                startSearch();
            });
        }
    }
    @Override protected void onStart() { super.onStart(); visible=true; startSearch(); }
    @Override protected void onStop() { visible=false; stopSearch(); super.onStop(); }
    @Override protected void onDestroy() { stopSearch(); web.destroy(); super.onDestroy(); }
}
