/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include <jni.h>
#include <nativehelper/JNIHelp.h>
#include <openssl/bn.h>
#include <openssl/crypto.h>

static BIGNUM *magnitude(JNIEnv *env, jbyteArray input) {
    jsize size = (*env)->GetArrayLength(env, input);
    jbyte *data = (*env)->GetByteArrayElements(env, input, NULL);
    if (!data) return NULL;
    BIGNUM *value = BN_bin2bn((const unsigned char *)data, size, NULL);
    (*env)->ReleaseByteArrayElements(env, input, data, JNI_ABORT);
    return value;
}

/* BigInteger normalizes all three inputs to unsigned magnitudes first. */
static jbyteArray JNICALL nativeModPow(JNIEnv *env, jclass unused, jbyteArray base,
                                     jbyteArray exponent, jbyteArray modulus) {
    BIGNUM *a = magnitude(env, base);
    BIGNUM *p = a ? magnitude(env, exponent) : NULL;
    BIGNUM *m = p ? magnitude(env, modulus) : NULL;
    BIGNUM *result = BN_new();
    BN_CTX *context = BN_CTX_new();
    jbyteArray output = NULL;
    if (m && result && context && BN_is_odd(m) &&
        BN_mod_exp_mont_consttime(result, a, p, m, context, NULL)) {
        int length = BN_num_bytes(m);
        unsigned char *buffer = OPENSSL_malloc(length);
        if (buffer && BN_bn2binpad(result, buffer, length) == length) {
            output = (*env)->NewByteArray(env, length);
            if (output) (*env)->SetByteArrayRegion(env, output, 0, length, (const jbyte *)buffer);
        }
        OPENSSL_clear_free(buffer, length);
    }
    BN_clear_free(a);
    BN_clear_free(p);
    BN_clear_free(m);
    BN_clear_free(result);
    BN_CTX_free(context);
    return output;
}

void register_java_math_BigInteger(JNIEnv *env) {
    static const JNINativeMethod methods[] = {
        {"nativeModPow", "([B[B[B)[B", (void *)nativeModPow}
    };
    jniRegisterNativeMethods(env, "java/math/BigInteger", methods, 1);
}
