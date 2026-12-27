// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;

final class Discovery {
    static final int PORT = 47785;
    private static final String NAME = "DIAMOND-STREAM/1";

    static List<String> choices(Set<String> usb, Set<String> peers, String manual, boolean hasKey) {
        List<String> result = new ArrayList<>(hasKey ? peers : usb);
        result.addAll(hasKey ? usb : peers);
        if (manual != null && !result.contains(manual)) result.add(manual);
        return result;
    }

    static InetAddress address(String text) {
        String[] fields = text.trim().split("\\.", -1);
        if (fields.length != 4) return null;
        byte[] bytes = new byte[4];
        for (int i = 0; i < 4; i++) {
            if (!fields[i].matches("0|[1-9][0-9]{0,2}")) return null;
            int value = Integer.parseInt(fields[i]);
            if (value > 255) return null;
            bytes[i] = (byte) value;
        }
        try {
            InetAddress ip = InetAddress.getByAddress(bytes);
            return ip.isSiteLocalAddress() ? ip : null;
        } catch (IOException e) { return null; }
    }

    private static boolean local(InterfaceAddress network, InetAddress peer) {
        if (!(peer instanceof Inet4Address) || !peer.isSiteLocalAddress() || peer.equals(network.getAddress())
                || peer.equals(network.getBroadcast())) return false;
        byte[] a = network.getAddress().getAddress(), b = peer.getAddress();
        for (int i = 0; i < network.getNetworkPrefixLength(); ++i)
            if (((a[i / 8] ^ b[i / 8]) & (128 >> (i % 8))) != 0) return false;
        return true;
    }

    static Set<String> find() throws IOException {
        byte[] token = new byte[16];
        new SecureRandom().nextBytes(token);
        String nonce = Identity.hex(token);
        byte[] query = (NAME + " FIND " + nonce).getBytes(StandardCharsets.US_ASCII);
        String expected = NAME + " HERE " + nonce;
        Set<String> peers = new TreeSet<>();
        List<InterfaceAddress> nets = new ArrayList<>();
        try (DatagramSocket socket = new DatagramSocket()) {
            socket.setBroadcast(true);
            for (NetworkInterface iface : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!iface.isUp()) continue;
                for (InterfaceAddress net : iface.getInterfaceAddresses()) {
                    if (net.getBroadcast() == null || !net.getAddress().isSiteLocalAddress()
                            || net.getNetworkPrefixLength() >= 31) continue;
                    try {
                        socket.send(new DatagramPacket(query, query.length, net.getBroadcast(), PORT));
                        nets.add(net);
                    } catch (IOException ignored) { /* Some interfaces cannot broadcast. */ }
                }
            }
            long deadline = System.nanoTime() + 550000000L;
            byte[] buffer = new byte[96];
            while (!nets.isEmpty() && peers.size() < 32 && !Thread.currentThread().isInterrupted()) {
                long remaining = deadline - System.nanoTime();
                if (remaining <= 0) break;
                socket.setSoTimeout((int) (remaining / 1000000) + 1);
                DatagramPacket reply = new DatagramPacket(buffer, buffer.length);
                try { socket.receive(reply); } catch (SocketTimeoutException done) { break; }
                if (reply.getPort() != PORT || !expected.equals(new String(buffer, 0, reply.getLength(),
                        StandardCharsets.US_ASCII))) continue;
                for (InterfaceAddress net : nets)
                    if (local(net, reply.getAddress())) peers.add(reply.getAddress().getHostAddress());
            }
        }
        return peers;
    }
}
