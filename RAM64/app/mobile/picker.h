// SPDX-License-Identifier: MPL-2.0
// NativeActivity has no application class. Use framework PackageManager
// objects only for enumeration and explicit, user-selected launch intents.
#pragma once
#include <stdio.h>

static void close_picker(View *v) {
    JNIEnv *e = v->activity->env;
    if (v->apps) (*e)->DeleteGlobalRef(e, v->apps);
    v->apps = NULL;
}
static jobject packages(JNIEnv *e, jobject owner) {
    return (*e)->CallObjectMethod(e, owner,
                                  (*e)->GetMethodID(e, (*e)->GetObjectClass(e, owner), "getPackageManager",
                                                    "()Landroid/content/pm/PackageManager;"));
}
static jobject item(View *v, int index) {
    JNIEnv *e = v->activity->env;
    return (*e)->CallObjectMethod(
        e, v->apps, (*e)->GetMethodID(e, (*e)->GetObjectClass(e, v->apps), "get", "(I)Ljava/lang/Object;"),
        index);
}
static void picker(View *v, int action, int mb) {
    JNIEnv *e = v->activity->env;
    jobject owner = v->activity->clazz;
    if (v->apps) {
        if (action == 6) v->offset = v->offset < 5 ? 0 : v->offset - 5;
        if (action == 7 && v->offset + 5 < v->count) v->offset += 5;
        if (action == 8) close_picker(v);
        if (action < 1 || action > 5 || v->offset + action > v->count) return;
    }
    jclass ic = (*e)->FindClass(e, "android/content/Intent");
    jobject intent = (*e)->NewObject(e, ic, (*e)->GetMethodID(e, ic, "<init>", "(Ljava/lang/String;)V"),
                                     (*e)->NewStringUTF(e, "android.intent.action.MAIN"));
    (*e)->CallObjectMethod(
        e, intent, (*e)->GetMethodID(e, ic, "addCategory", "(Ljava/lang/String;)Landroid/content/Intent;"),
        (*e)->NewStringUTF(e, "android.intent.category.LAUNCHER"));
    jobject pm = packages(e, owner);
    if (!v->apps) {
        jobject list =
            (*e)->CallObjectMethod(e, pm,
                                   (*e)->GetMethodID(e, (*e)->GetObjectClass(e, pm), "queryIntentActivities",
                                                     "(Landroid/content/Intent;I)Ljava/util/List;"),
                                   intent, 0);
        if (!list) return;
        v->apps = (*e)->NewGlobalRef(e, list);
        v->count =
            (*e)->CallIntMethod(e, list, (*e)->GetMethodID(e, (*e)->GetObjectClass(e, list), "size", "()I"));
        v->offset = 0;
        v->budget = mb;
        return;
    }
    jobject resolved = item(v, v->offset + action - 1);
    if (!resolved) return;
    jobject info = (*e)->GetObjectField(e, resolved,
                                        (*e)->GetFieldID(e, (*e)->GetObjectClass(e, resolved), "activityInfo",
                                                         "Landroid/content/pm/ActivityInfo;"));
    if (!info) return;
    jclass ac = (*e)->GetObjectClass(e, info);
    jobject pkg = (*e)->GetObjectField(e, info, (*e)->GetFieldID(e, ac, "packageName", "Ljava/lang/String;"));
    jobject cls = (*e)->GetObjectField(e, info, (*e)->GetFieldID(e, ac, "name", "Ljava/lang/String;"));
    (*e)->CallObjectMethod(
        e, intent,
        (*e)->GetMethodID(e, ic, "setClassName",
                          "(Ljava/lang/String;Ljava/lang/String;)Landroid/content/Intent;"),
        pkg, cls);
    (*e)->CallObjectMethod(e, intent, (*e)->GetMethodID(e, ic, "addFlags", "(I)Landroid/content/Intent;"),
                           0x10000000);
    jmethodID putInt = (*e)->GetMethodID(e, ic, "putExtra", "(Ljava/lang/String;I)Landroid/content/Intent;");
    jmethodID putLong = (*e)->GetMethodID(e, ic, "putExtra", "(Ljava/lang/String;J)Landroid/content/Intent;");
    const char *suffix[] = {"HOST_BYTES", "PHYSICAL_BYTES", "BYTES", "PHYSICAL_MB", "MB", "FACTOR"};
    jlong values[] = {(jlong)sysconf(_SC_PHYS_PAGES) * sysconf(_SC_PAGESIZE),
                      (jlong)v->budget << 20,
                      (jlong)v->budget << 24,
                      v->budget,
                      16 * v->budget,
                      16};
    for (int i = 0; i < 12; i++) {
        char name[40];
        snprintf(name, sizeof(name), "%s_%s", i < 6 ? "HYPER64" : "HYPERRAM", suffix[i % 6]);
        jstring key = (*e)->NewStringUTF(e, name);
        if (i % 6 < 3)
            (*e)->CallObjectMethod(e, intent, putLong, key, values[i % 6]);
        else
            (*e)->CallObjectMethod(e, intent, putInt, key, (jint)values[i % 6]);
    }
    close_picker(v);
    (*e)->CallVoidMethod(
        e, owner,
        (*e)->GetMethodID(e, (*e)->GetObjectClass(e, owner), "startActivity", "(Landroid/content/Intent;)V"),
        intent);
}
static void draw_picker(Draw *d) {
    View *v = d->view;
    JNIEnv *e = d->env;
    jobject pm = packages(e, v->activity->clazz);
    label(d, .5, .12, 22, "Choose an app", 0xffffca68);
    label(d, .5, .17, 14, "Only compatible apps use Hyper64", 0xffafc6dd);
    for (int i = 0; i < 5 && v->offset + i < v->count; i++) {
        jobject choice = item(v, v->offset + i);
        jobject title = (*e)->CallObjectMethod(
            e, choice,
            (*e)->GetMethodID(e, (*e)->GetObjectClass(e, choice), "loadLabel",
                              "(Landroid/content/pm/PackageManager;)Ljava/lang/CharSequence;"),
            pm);
        if (!title) continue;
        jstring name = (*e)->CallObjectMethod(
            e, title,
            (*e)->GetMethodID(e, (*e)->GetObjectClass(e, title), "toString", "()Ljava/lang/String;"));
        const char *text = (*e)->GetStringUTFChars(e, name, NULL);
        if (!text) return;
        button(d, i + 1, .5, .26 + i * .102, .88, text);
        (*e)->ReleaseStringUTFChars(e, name, text);
    }
    if (v->offset > 0) button(d, 6, .24, .78, .36, "Previous");
    if (v->offset + 5 < v->count) button(d, 7, .76, .78, .36, "Next");
    button(d, 8, .5, .88, .88, "Cancel");
}
