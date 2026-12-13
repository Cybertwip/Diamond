#include <jni.h>
#include <android/bitmap.h>
#include "_cgo_export.h"
JNIEXPORT void JNICALL Java_com_cybertwip_neogeo_NeoGeo_start(JNIEnv* e,jclass c,jstring path){
    const char *p=(*e)->GetStringUTFChars(e,path,0);
    if(p){neoStart((char*)p);(*e)->ReleaseStringUTFChars(e,path,p);}
}
JNIEXPORT jboolean JNICALL Java_com_cybertwip_neogeo_NeoGeo_draw(JNIEnv* e,jclass c,jobject bitmap){
    AndroidBitmapInfo info;
    void *dst;
    if(AndroidBitmap_getInfo(e,bitmap,&info)||info.format!=ANDROID_BITMAP_FORMAT_RGBA_8888||
       info.stride!=info.width*4||AndroidBitmap_lockPixels(e,bitmap,&dst))return JNI_FALSE;
    int result=neoDraw(info.width,info.height,dst);
    AndroidBitmap_unlockPixels(e,bitmap);
    return result!=0;
}
JNIEXPORT void JNICALL Java_com_cybertwip_neogeo_NeoGeo_key(JNIEnv* e,jclass c,jint k){neoKey(k);}
JNIEXPORT void JNICALL Java_com_cybertwip_neogeo_NeoGeo_tap(JNIEnv* e,jclass c,jint x,jint y){neoPointer(x,y);}
JNIEXPORT jstring JNICALL Java_com_cybertwip_neogeo_NeoGeo_action(JNIEnv* e,jclass c){
    char *s=neoAction();if(!s)return NULL;
    jstring result=(*e)->NewStringUTF(e,s);free(s);return result;
}
