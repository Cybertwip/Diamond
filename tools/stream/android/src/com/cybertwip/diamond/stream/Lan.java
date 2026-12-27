// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import android.net.ssl.SSLSockets;
import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.Arrays;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManagerFactory;

final class Lan implements StreamLink {
    private static final String NAME = "diamond-stream.local";
    private static final String PAD = "diamond-pad/1";
    private static final String AV = "diamond-av/1";
    private static final String DUPLEX = "diamond-av/2";
    private final SSLSocket tls;
    private final DataInputStream input;
    private final OutputStream output;
    private final boolean controls, audio, duplex;
    private final byte[] request = new byte[1 + Pad.SIZE];

    static Lan connect(InetSocketAddress peer, Identity host) throws IOException, GeneralSecurityException {
        Socket socket = new Socket();
        try {
            socket.connect(peer, 4000);
            socket.setSoTimeout(4000);
            socket.setTcpNoDelay(true);
            return new Lan(socket, host);
        } catch (IOException | GeneralSecurityException | RuntimeException failure) {
            socket.close();
            throw failure;
        }
    }

    private Lan(Socket socket, Identity host) throws IOException, GeneralSecurityException {
        // As on desktop, discovery identifies a candidate only. Trust its ephemeral
        // certificate for one socket and bind the host proof to this TLS session.
        DataInputStream raw = new DataInputStream(socket.getInputStream());
        int length = raw.readUnsignedShort();
        if (length < 128 || length > 2048) throw new IOException("Invalid Stream certificate.");
        byte[] der = new byte[length];
        raw.readFully(der);
        X509Certificate cert = (X509Certificate) CertificateFactory.getInstance("X.509")
                .generateCertificate(new ByteArrayInputStream(der));
        cert.checkValidity();
        KeyStore trust = KeyStore.getInstance(KeyStore.getDefaultType());
        trust.load(null);
        trust.setCertificateEntry("stream", cert);
        TrustManagerFactory factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        factory.init(trust);
        SSLContext context = SSLContext.getInstance("TLSv1.3");
        context.init(null, factory.getTrustManagers(), null);
        tls = (SSLSocket) context.getSocketFactory().createSocket(socket, NAME, socket.getPort(), true);
        tls.setEnabledProtocols(new String[]{"TLSv1.3"});
        SSLParameters parameters = tls.getSSLParameters();
        parameters.setApplicationProtocols(new String[]{DUPLEX, AV, PAD});
        parameters.setEndpointIdentificationAlgorithm("HTTPS");
        tls.setSSLParameters(parameters);
        tls.startHandshake();
        duplex = DUPLEX.equals(tls.getApplicationProtocol());
        audio = duplex || AV.equals(tls.getApplicationProtocol());
        controls = audio || PAD.equals(tls.getApplicationProtocol());
        if (!Arrays.equals(tls.getSession().getPeerCertificates()[0].getEncoded(), der))
            throw new IOException("Stream certificate changed during connection.");
        byte[] challenge = SSLSockets.exportKeyingMaterial(tls, "EXPORTER-Diamond-Stream", null, 32);
        input = new DataInputStream(tls.getInputStream());
        output = tls.getOutputStream();
        output.write(host.publicKey);
        output.write(host.proof(false, challenge));
        output.flush();
        switch (input.readUnsignedByte()) {
            case 0: break;
            case 1: throw new IOException("Pair this phone over USB Debug before using Wi-Fi.");
            case 2: throw new IOException("Another viewer is already streaming from this J36.");
            default: throw new IOException("The handheld declined this connection.");
        }
    }

    @Override public boolean controls() { return controls; }
    @Override public boolean audio() { return audio; }
    @Override public boolean duplex() { return duplex; }

    private synchronized void send(int command, byte[] pad) throws IOException {
        if (pad != null) {
            request[0] = (byte) command;
            System.arraycopy(pad, 0, request, 1, Pad.SIZE);
            output.write(request);
        } else {
            output.write(command);
        }
        output.flush();
    }

    @Override public void sendInput(byte[] report) throws IOException {
        if (!duplex) throw new IOException("Controller input unavailable.");
        send(report == null ? 'R' : 'I', report);
    }

    @Override public int pull(byte[] packet, byte[] pad) throws IOException {
        if (duplex) send('V', null);
        else if (controls && pad != null) send(audio ? 'B' : 'P', pad);
        else send(audio ? 'A' : 'F', null);
        int length = Integer.reverseBytes(input.readInt());
        if (length < 0 || length > packet.length) throw new IOException("Invalid Wi-Fi frame length.");
        input.readFully(packet, 0, length);
        return length;
    }

    @Override public void close() throws IOException { tls.close(); }
}
