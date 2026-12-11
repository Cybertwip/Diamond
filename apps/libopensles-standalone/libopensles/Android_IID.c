/*
 * Android extension interface IDs of later API levels (AOSP frameworks/wilhelm/src/OpenSLES_IID.cpp: API level 12
 * SL_IID_ANDROIDBUFFERQUEUESOURCE, API level 20 SL_IID_ANDROIDACOUSTICECHOCANCELLATION,
 * SL_IID_ANDROIDAUTOMATICGAINCONTROL, SL_IID_ANDROIDNOISESUPPRESSION). This implementation has none of these
 * interfaces: GetInterface() with one of them fails with SL_RESULT_FEATURE_UNSUPPORTED, as for any interface an
 * object does not have.
 */
#include <SLES/OpenSLES.h>

static const struct SLInterfaceID_ android_iids[] = {
	/* SL_IID_ANDROIDBUFFERQUEUESOURCE */
	{ 0x7fc1a460, 0xeec1, 0x11df, 0xa306, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* SL_IID_ANDROIDACOUSTICECHOCANCELLATION */
	{ 0x7b491460, 0x8d4d, 0x11e0, 0xbd61, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* SL_IID_ANDROIDAUTOMATICGAINCONTROL */
	{ 0x0a8abfe0, 0x654c, 0x11e0, 0xba26, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* SL_IID_ANDROIDNOISESUPPRESSION */
	{ 0x58b4b260, 0x8e06, 0x11e0, 0xaa8e, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
};

__attribute__((visibility("default"))) const SLInterfaceID SL_IID_ANDROIDBUFFERQUEUESOURCE = &android_iids[0];
__attribute__((visibility("default"))) const SLInterfaceID SL_IID_ANDROIDACOUSTICECHOCANCELLATION = &android_iids[1];
__attribute__((visibility("default"))) const SLInterfaceID SL_IID_ANDROIDAUTOMATICGAINCONTROL = &android_iids[2];
__attribute__((visibility("default"))) const SLInterfaceID SL_IID_ANDROIDNOISESUPPRESSION = &android_iids[3];
