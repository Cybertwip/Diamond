// SPDX-License-Identifier: MPL-2.0
package org.diamond.hyperram;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;
import java.util.concurrent.TimeUnit;

/** One memory store per launched program. No LAN listener or persistent service. */
final class Session {
    volatile boolean cancelled;
    private volatile Process child;
    private volatile int operations;
    private volatile String failure;
    private volatile Socket active;
    private volatile int blocks;
    private volatile long stored;

    void stop() {
        cancelled=true;
        Process p=child;
        if (p!=null) p.destroy();
    }

    private void serve(ServerSocket listener, byte[] key, HyperPool pool) {
        byte[] data=new byte[HyperPool.BLOCK];
        while (!listener.isClosed()) {
            try (Socket client=listener.accept()) {
                active=client;
                if (listener.isClosed()) return;
                client.setSoTimeout(3000);
                DataInputStream in=new DataInputStream(client.getInputStream());
                DataOutputStream out=new DataOutputStream(client.getOutputStream());
                byte[] supplied=new byte[key.length];
                in.readFully(supplied);
                if (!MessageDigest.isEqual(supplied,key)) continue;
                client.setSoTimeout(0);
                client.setTcpNoDelay(true);
                out.writeLong(pool.capacity);
                while (true) {
                    int op=in.read();
                    if (op<0) break;
                    int index=in.readInt();
                    boolean ok;
                    if (op==1) { in.readFully(data); ok=pool.put(index,data); }
                    else if (op==2) ok=pool.read(index,data);
                    else if (op==3) ok=pool.trim(index);
                    else break;
                    if (ok) {
                        stored=pool.stored;
                        blocks=pool.count;
                        operations++;
                    }
                    out.write(ok ? 1 : 0);
                    if (ok && op==2) out.write(data);
                }
            } catch (IOException disconnected) {
                if (listener.isClosed()) return;
            } catch (OutOfMemoryError exhausted) {
                failure="Launcher heap exhausted";
                return;
            } finally { active=null; }
        }
    }

    String run(int mb,long host,List<String> command,HyperPool.Progress progress) throws Exception {
        try (HyperPool pool=new HyperPool(mb)) {
            if (command.isEmpty()) return pool.exhaust((p,s) -> !cancelled && progress.update(p,s));
            File exe=new File(command.get(0)).getCanonicalFile();
            if (!exe.isFile() || !exe.canExecute()) throw new IOException("Choose a native executable");
            if (File.separatorChar=='\\' && !exe.getName().toLowerCase(Locale.ROOT).endsWith(".exe"))
                throw new IOException("Choose a Windows .exe");
            List<String> args=new ArrayList<>(command);
            args.set(0,exe.getPath());
            ProcessBuilder builder=new ProcessBuilder(args).inheritIO();
            Map<String,String> env=builder.environment();
            env.put("HYPERRAM_HOST_BYTES",Long.toString(host));
            env.put("HYPERRAM_PHYSICAL_MB",Integer.toString(mb));
            env.put("HYPERRAM_PHYSICAL_BYTES",Long.toString(pool.physical));
            env.put("HYPERRAM_FACTOR",Integer.toString(HyperPool.FACTOR));
            env.put("HYPERRAM_MB",Long.toString(pool.capacity/HyperPool.MB));
            env.put("HYPERRAM_BYTES",Long.toString(pool.capacity));
            byte[] nonce=new byte[24];
            new SecureRandom().nextBytes(nonce);
            String token=Base64.getEncoder().encodeToString(nonce);
            InetAddress local=InetAddress.getByName("127.0.0.1");
            try (ServerSocket server=new ServerSocket(0,1,local)) {
                env.put("HYPERRAM_PORT",Integer.toString(server.getLocalPort()));
                env.put("HYPERRAM_TOKEN",token);
                Thread thread=new Thread(() -> serve(server,token.getBytes(StandardCharsets.US_ASCII),pool),"HyperRAM blocks");
                thread.setDaemon(true);
                thread.start();
                try {
                    if (cancelled) throw new InterruptedException();
                    child=builder.start();
                    if (cancelled) child.destroy();
                    while (!child.waitFor(100,TimeUnit.MILLISECONDS)) {
                        long used=(long)blocks*HyperPool.BLOCK;
                        if (!progress.update((int)(100*used/pool.capacity),operations==0 ?
                                "Launched  ·  Waiting for program to use the pool" :
                                HyperPool.size(used)+" logical in use  ·  "+HyperPool.size(stored)+" stored")) stop();
                    }
                    if (cancelled) throw new InterruptedException();
                    if (failure!=null) throw new IOException(failure);
                    if (child.exitValue()!=0) throw new IOException("Exit code "+child.exitValue());
                    if (operations==0) throw new IOException("Program exited without using HyperRAM");
                    progress.update((int)(100L*blocks*HyperPool.BLOCK/pool.capacity),"Finished");
                    return "Finished  ·  "+operations+" block operations";
                } finally {
                    server.close();
                    Socket socket=active;
                    if (socket!=null) socket.close();
                    thread.join();
                }
            }
        }
    }
}
