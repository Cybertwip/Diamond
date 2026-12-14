#include <jni.h>
#include <stdlib.h>
#include "_cgo_export.h"

JNIEXPORT void JNICALL Java_org_diamond_ram64_NativeWorker_configure(JNIEnv *env, jclass cls, jint cpus, jint mib) {
    RAM64Configure(cpus, mib);
}
JNIEXPORT void JNICALL Java_org_diamond_ram64_NativeWorker_found(JNIEnv *env, jclass cls, jstring ip, jint port) {
    const char *host = (*env)->GetStringUTFChars(env, ip, NULL);
    if (!host) return;
    RAM64Found((char *)host, port);
    (*env)->ReleaseStringUTFChars(env, ip, host);
}
JNIEXPORT jstring JNICALL Java_org_diamond_ram64_NativeWorker_snapshot(JNIEnv *env, jclass cls) {
    char *value = RAM64Snapshot();
    jstring json = (*env)->NewStringUTF(env, value);
    free(value);
    return json;
}
