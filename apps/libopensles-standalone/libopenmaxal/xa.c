/*
 * OpenMAX AL (libOpenMAXAL). The interface IDs are AOSP's (frameworks/wilhelm/src/OpenSLES_IID.cpp, xa_iid.cpp);
 * an OpenMAX AL implementation does not exist here, so like an engine without any interface, xaCreateEngine()
 * fails with XA_RESULT_FEATURE_UNSUPPORTED and no engine interface is supported.
 */
#include <stddef.h>
#include <stdint.h>

typedef uint32_t XAuint32;
typedef XAuint32 XAresult;
typedef int32_t XAint32;
typedef XAuint32 XAboolean;
typedef const struct XAInterfaceID_ {
	XAuint32 time_low;
	uint16_t time_mid;
	uint16_t time_hi_and_version;
	uint16_t clock_seq;
	uint8_t node[6];
} *XAInterfaceID;
typedef const void *const *XAObjectItf;
typedef struct XAEngineOption_ { XAuint32 feature; XAuint32 data; } XAEngineOption;

#define XA_RESULT_PARAMETER_INVALID ((XAresult)0x00000002)
#define XA_RESULT_FEATURE_UNSUPPORTED ((XAresult)0x0000000C)
#define XA_API __attribute__((visibility("default")))

static const struct XAInterfaceID_ xa_iids[] = {
	/* XA_IID_AUDIODECODERCAPABILITIES */
	{ 0xdeac0cc0, 0x3995, 0x11dc, 0x8872, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_AUDIOENCODER */
	{ 0xebbab900, 0x3997, 0x11dc, 0x891f, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_AUDIOENCODERCAPABILITIES */
	{ 0x83fbc600, 0x3998, 0x11dc, 0x8f6d, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_AUDIOIODEVICECAPABILITIES */
	{ 0x2b276d00, 0xf775, 0x11db, 0xa963, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_CAMERA */
	{ 0xc7b84d20, 0xdf00, 0x11db, 0xba87, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_CAMERACAPABILITIES */
	{ 0x01cab1c0, 0xe86a, 0x11db, 0xa5b9, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_CONFIGEXTENSION */
	{ 0x6dc22ea0, 0xdf03, 0x11db, 0xbed7, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_DEVICEVOLUME */
	{ 0x4bb44020, 0xf775, 0x11db, 0xad03, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_DYNAMICINTERFACEMANAGEMENT */
	{ 0x6e2340c0, 0xf775, 0x11db, 0x85da, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_DYNAMICSOURCE */
	{ 0xc88d5480, 0x3a12, 0x11dc, 0x80a2, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_ENGINE */
	{ 0x45c58f40, 0xdf04, 0x11db, 0x9e76, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_EQUALIZER */
	{ 0x7ad86d40, 0xf775, 0x11db, 0xbc77, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_IMAGECONTROLS */
	{ 0xf46de3e0, 0xdf03, 0x11db, 0x92f1, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_IMAGEDECODERCAPABILITIES */
	{ 0xc333e7a0, 0xe616, 0x11dc, 0xa93e, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_IMAGEEFFECTS */
	{ 0xb865bca0, 0xdf04, 0x11db, 0xbab9, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_IMAGEENCODER */
	{ 0xcd49f140, 0xdf04, 0x11db, 0x8888, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_IMAGEENCODERCAPABILITIES */
	{ 0xc19f0640, 0xe86f, 0x11db, 0xb2d2, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_LED */
	{ 0xa534d920, 0xf775, 0x11db, 0x8b70, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_METADATAEXTRACTION */
	{ 0x5df4fda0, 0xf776, 0x11db, 0xabc5, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_METADATAINSERTION */
	{ 0x49a14d60, 0xdf05, 0x11db, 0x9191, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_METADATATRAVERSAL */
	{ 0x73ffb0e0, 0xf776, 0x11db, 0xa00e, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_NULL */
	{ 0xec7178ec, 0xe5e1, 0x4432, 0xa3f4, { 0x46, 0x57, 0xe6, 0x79, 0x52, 0x10 } },
	/* XA_IID_OBJECT */
	{ 0x82f5a5a0, 0xf776, 0x11db, 0x9700, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_OUTPUTMIX */
	{ 0xb25b6fa0, 0xf776, 0x11db, 0xb86b, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_PLAY */
	{ 0xb9c293e0, 0xf776, 0x11db, 0x80df, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_PLAYBACKRATE */
	{ 0xc36f1440, 0xf776, 0x11db, 0xac48, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_PREFETCHSTATUS */
	{ 0xcceac0a0, 0xf776, 0x11db, 0xbb9c, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_RADIO */
	{ 0xb316ad80, 0xdf05, 0x11db, 0xb5b6, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_RDS */
	{ 0xb80f42c0, 0xdf05, 0x11db, 0x92a5, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_RECORD */
	{ 0xd7948cc0, 0xf776, 0x11db, 0x8a3b, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_SEEK */
	{ 0xee6a3120, 0xf776, 0x11db, 0xb518, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_SNAPSHOT */
	{ 0xdb1b6dc0, 0xdf05, 0x11db, 0x8c01, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_STREAMINFORMATION */
	{ 0x3a628fe0, 0x1238, 0x11de, 0xad9f, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_THREADSYNC */
	{ 0xf3599ea0, 0xf776, 0x11db, 0xb3ea, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_VIBRA */
	{ 0xfe374c00, 0xf776, 0x11db, 0xa8f0, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_VIDEODECODERCAPABILITIES */
	{ 0xd18cb200, 0xe616, 0x11dc, 0xab01, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_VIDEOENCODER */
	{ 0x9444db60, 0xdf06, 0x11db, 0xb311, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_VIDEOENCODERCAPABILITIES */
	{ 0x5aef2760, 0xe872, 0x11db, 0x849f, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_VIDEOPOSTPROCESSING */
	{ 0x898b6820, 0x7e6e, 0x11dd, 0x8caf, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_VOLUME */
	{ 0x088ba520, 0xf777, 0x11db, 0xa5e3, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
	/* XA_IID_ANDROIDBUFFERQUEUESOURCE */
	{ 0x7fc1a460, 0xeec1, 0x11df, 0xa306, { 0x00, 0x02, 0xa5, 0xd5, 0xc5, 0x1b } },
};

XA_API const XAInterfaceID XA_IID_AUDIODECODERCAPABILITIES = &xa_iids[0];
XA_API const XAInterfaceID XA_IID_AUDIOENCODER = &xa_iids[1];
XA_API const XAInterfaceID XA_IID_AUDIOENCODERCAPABILITIES = &xa_iids[2];
XA_API const XAInterfaceID XA_IID_AUDIOIODEVICECAPABILITIES = &xa_iids[3];
XA_API const XAInterfaceID XA_IID_CAMERA = &xa_iids[4];
XA_API const XAInterfaceID XA_IID_CAMERACAPABILITIES = &xa_iids[5];
XA_API const XAInterfaceID XA_IID_CONFIGEXTENSION = &xa_iids[6];
XA_API const XAInterfaceID XA_IID_DEVICEVOLUME = &xa_iids[7];
XA_API const XAInterfaceID XA_IID_DYNAMICINTERFACEMANAGEMENT = &xa_iids[8];
XA_API const XAInterfaceID XA_IID_DYNAMICSOURCE = &xa_iids[9];
XA_API const XAInterfaceID XA_IID_ENGINE = &xa_iids[10];
XA_API const XAInterfaceID XA_IID_EQUALIZER = &xa_iids[11];
XA_API const XAInterfaceID XA_IID_IMAGECONTROLS = &xa_iids[12];
XA_API const XAInterfaceID XA_IID_IMAGEDECODERCAPABILITIES = &xa_iids[13];
XA_API const XAInterfaceID XA_IID_IMAGEEFFECTS = &xa_iids[14];
XA_API const XAInterfaceID XA_IID_IMAGEENCODER = &xa_iids[15];
XA_API const XAInterfaceID XA_IID_IMAGEENCODERCAPABILITIES = &xa_iids[16];
XA_API const XAInterfaceID XA_IID_LED = &xa_iids[17];
XA_API const XAInterfaceID XA_IID_METADATAEXTRACTION = &xa_iids[18];
XA_API const XAInterfaceID XA_IID_METADATAINSERTION = &xa_iids[19];
XA_API const XAInterfaceID XA_IID_METADATATRAVERSAL = &xa_iids[20];
XA_API const XAInterfaceID XA_IID_NULL = &xa_iids[21];
XA_API const XAInterfaceID XA_IID_OBJECT = &xa_iids[22];
XA_API const XAInterfaceID XA_IID_OUTPUTMIX = &xa_iids[23];
XA_API const XAInterfaceID XA_IID_PLAY = &xa_iids[24];
XA_API const XAInterfaceID XA_IID_PLAYBACKRATE = &xa_iids[25];
XA_API const XAInterfaceID XA_IID_PREFETCHSTATUS = &xa_iids[26];
XA_API const XAInterfaceID XA_IID_RADIO = &xa_iids[27];
XA_API const XAInterfaceID XA_IID_RDS = &xa_iids[28];
XA_API const XAInterfaceID XA_IID_RECORD = &xa_iids[29];
XA_API const XAInterfaceID XA_IID_SEEK = &xa_iids[30];
XA_API const XAInterfaceID XA_IID_SNAPSHOT = &xa_iids[31];
XA_API const XAInterfaceID XA_IID_STREAMINFORMATION = &xa_iids[32];
XA_API const XAInterfaceID XA_IID_THREADSYNC = &xa_iids[33];
XA_API const XAInterfaceID XA_IID_VIBRA = &xa_iids[34];
XA_API const XAInterfaceID XA_IID_VIDEODECODERCAPABILITIES = &xa_iids[35];
XA_API const XAInterfaceID XA_IID_VIDEOENCODER = &xa_iids[36];
XA_API const XAInterfaceID XA_IID_VIDEOENCODERCAPABILITIES = &xa_iids[37];
XA_API const XAInterfaceID XA_IID_VIDEOPOSTPROCESSING = &xa_iids[38];
XA_API const XAInterfaceID XA_IID_VOLUME = &xa_iids[39];
XA_API const XAInterfaceID XA_IID_ANDROIDBUFFERQUEUESOURCE = &xa_iids[40];

XA_API XAresult xaCreateEngine(XAObjectItf *pEngine, XAuint32 numOptions, const XAEngineOption *pEngineOptions,
                               XAuint32 numInterfaces, const XAInterfaceID *pInterfaceIds,
                               const XAboolean *pInterfaceRequired)
{
	if (!pEngine)
		return XA_RESULT_PARAMETER_INVALID;
	*pEngine = NULL;
	return XA_RESULT_FEATURE_UNSUPPORTED;
}

XA_API XAresult xaQueryNumSupportedEngineInterfaces(XAuint32 *pNumSupportedInterfaces)
{
	if (!pNumSupportedInterfaces)
		return XA_RESULT_PARAMETER_INVALID;
	*pNumSupportedInterfaces = 0;
	return 0; /* XA_RESULT_SUCCESS */
}

XA_API XAresult xaQuerySupportedEngineInterfaces(XAuint32 index, XAInterfaceID *pInterfaceId)
{
	if (pInterfaceId)
		*pInterfaceId = NULL;
	return XA_RESULT_PARAMETER_INVALID;
}
