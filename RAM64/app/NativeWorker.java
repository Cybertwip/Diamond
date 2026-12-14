package org.diamond.ram64;

// Shared by the foreground service and the graph. Loading a new Activity
// does not create a second worker or reset the previous minute of samples.
final class NativeWorker {
    static { System.loadLibrary("ram64"); }
    static native void configure(int cpus, int mib);
    static native void found(String ip, int port);
    static native String snapshot();
}
