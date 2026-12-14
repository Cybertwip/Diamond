package org.diamond.ram64;

import android.app.*;
import android.content.Intent;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import org.json.JSONObject;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class WorkerService extends Service {
    private static final int DISCOVERY_PORT = 47664;
    private static final Pattern BEACON = Pattern.compile("Power Intelligence RAM64/1 ([0-9]{4,5})");

    private NsdManager nsd;
    private WifiManager.MulticastLock multicast;
    private Search search;
    private final Handler main = new Handler(Looper.getMainLooper());
    private PowerManager.WakeLock cpu;
    private boolean running;
    private String peer;
    private long startedSearch;
    private static final String CHANNEL = "ram64-worker";
    private static final String STOP = "org.diamond.ram64.STOP";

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
            main.post(() -> {
                if (search != this) return;
                lastResult = android.os.SystemClock.elapsedRealtime();
                NativeWorker.found(host.getHostAddress(), port);
            });
        }
        void browse() {
            if (search != this || nsd == null) return;
            try {
                nsd.discoverServices("_power-ram64._tcp", NsdManager.PROTOCOL_DNS_SD, this);
            } catch (RuntimeException denied) { failed(); }
        }
        void failed() {
            main.post(() -> {
                if (search != this) return;

                main.postDelayed(() -> {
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
            main.post(() -> {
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
            main.post(() -> {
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
        if (!running || search != null) return;
        try {
            if (multicast != null && !multicast.isHeld()) multicast.acquire();
        } catch (SecurityException ignored) {}
        startedSearch = SystemClock.elapsedRealtime();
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
    @Override public void onCreate() {
        super.onCreate();
        nsd = getSystemService(NsdManager.class);
        WifiManager wifi = getApplicationContext().getSystemService(WifiManager.class);
        if (wifi != null) multicast = wifi.createMulticastLock("RAM64:discovery");
        cpu = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,"RAM64:worker");
        cpu.setReferenceCounted(false);
        getSystemService(NotificationManager.class).createNotificationChannel(
            new NotificationChannel(CHANNEL,"LAN worker",NotificationManager.IMPORTANCE_LOW));
    }
    private Notification notification(String host) {
        int flags = PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT;
        PendingIntent open = PendingIntent.getActivity(this,0,
            new Intent(this,MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),flags);
        PendingIntent stop = PendingIntent.getService(this,1,
            new Intent(this,WorkerService.class).setAction(STOP),flags);
        return new Notification.Builder(this,CHANNEL)
            .setSmallIcon(android.R.drawable.stat_notify_sync_noanim)
            .setContentTitle("RAM64").setOnlyAlertOnce(true).setOngoing(true)
            .setContentText(host.isEmpty() ? "Looking for Conquest on your LAN" : "Sharing compute with Conquest · "+host)
            .setContentIntent(open)
            .addAction(new Notification.Action.Builder(null,"Stop sharing",stop).build()).build();
    }
    // Renew a bounded partial lock only for a live, verified LAN session.
    private long renewal;
    private void tick() {
        if (!running) return;
        String host;
        try { host = new JSONObject(NativeWorker.snapshot()).getString("peer"); }
        catch (org.json.JSONException error) { stopSelf(); return; }
        long now = SystemClock.elapsedRealtime();
        if (!host.equals(peer)) {
            peer = host;
            getSystemService(NotificationManager.class).notify(1,notification(peer));
        }
        if (!host.isEmpty()) {
            if (!cpu.isHeld() || now >= renewal) {
                cpu.acquire(90000);
                renewal = now+60000;
            }
            if (search != null) stopSearch();
        } else {
            if (cpu.isHeld()) cpu.release();
            if (search != null && now-Math.max(startedSearch,search.lastResult) >= 15000) stopSearch();
            startSearch();
        }
        main.postDelayed(this::tick,1000);
    }
    @Override public int onStartCommand(Intent intent,int flags,int id) {
        if (intent == null || STOP.equals(intent.getAction())) {
            shutdown();
            stopSelf();
            return START_NOT_STICKY;
        }
        int cpus = intent.getIntExtra("cpus",0), mib = intent.getIntExtra("mib",0);
        startForeground(1,notification(peer == null ? "" : peer));
        if (cpus < 1 || cpus > Math.min(Runtime.getRuntime().availableProcessors(),32)
                || mib < 4*cpus || mib > 1024) {
            stopSelf();
            return START_NOT_STICKY;
        }
        NativeWorker.configure(cpus,mib);
        if (!running) { running=true; tick(); }
        return START_NOT_STICKY;
    }
    private void shutdown() {
        if (!running) return;
        running=false;
        main.removeCallbacksAndMessages(null);
        stopSearch();
        NativeWorker.configure(0,0);
        if (cpu.isHeld()) cpu.release();
        stopForeground(STOP_FOREGROUND_REMOVE);
    }
    @Override public android.os.IBinder onBind(Intent intent) { return null; }
    @Override public void onDestroy() { shutdown(); super.onDestroy(); }
}
