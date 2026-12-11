/*
 * Copyright (C) 2010 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

/* AndroidConfiguration implementation */

#include "sles_allinclusive.h"


/* AOSP AudioPlayer_to_android.cpp and AudioRecorder_to_android.cpp: android_audioPlayer_setConfig()/getConfig()
 * and android_audioRecorder_setConfig()/getConfig() with audioPlayer_setStreamType(), audioRecorder_setPreset(),
 * audio*_setPerformanceMode() and their getters. The values are kept as the SL_ANDROID_* constants: the SDL
 * backend has no Android stream types or audio sources to map them to */

#define KEY_PARAMSIZE sizeof(SLuint32) // KEY_STREAM_TYPE_, KEY_RECORDING_PRESET_ and KEY_PERFORMANCE_MODE_PARAMSIZE

static SLresult setPerformanceMode(IObject *object, SLuint32 *pPerformanceMode, SLuint32 mode)
{
    switch (mode) {
    case SL_ANDROID_PERFORMANCE_LATENCY:
    case SL_ANDROID_PERFORMANCE_LATENCY_EFFECTS:
    case SL_ANDROID_PERFORMANCE_NONE:
    case SL_ANDROID_PERFORMANCE_POWER_SAVING:
        break;
    default:
        SL_LOGE("Cannot set performance mode: unknown mode");
        return SL_RESULT_PARAMETER_INVALID;
    }
    // performance mode needs to be set before the object is realized
    if (SL_OBJECT_STATE_UNREALIZED != object->mState) {
        SL_LOGE("Cannot set performance mode: object already realized");
        return SL_RESULT_PRECONDITIONS_VIOLATED;
    }
    *pPerformanceMode = mode;
    return SL_RESULT_SUCCESS;
}

static SLresult audioPlayer_setConfig(CAudioPlayer *ap, const SLchar *configKey,
        const void *pConfigValue, SLuint32 valueSize)
{
    SLresult result;

    if (strcmp((const char *) configKey, (const char *) SL_ANDROID_KEY_STREAM_TYPE) == 0) {
        if (KEY_PARAMSIZE > valueSize) {
            SL_LOGE("Configuration error: value size too low to store valid value");
            result = SL_RESULT_BUFFER_INSUFFICIENT;
        } else {
            SLint32 type = *(SLint32 *) pConfigValue;
            result = SL_RESULT_SUCCESS;
            if (type < SL_ANDROID_STREAM_VOICE || type > SL_ANDROID_STREAM_NOTIFICATION) {
                SL_LOGE("Cannot set audio player stream type: unknown type");
                result = SL_RESULT_PARAMETER_INVALID;
                type = SL_ANDROID_STREAM_MEDIA; // ANDROID_DEFAULT_OUTPUT_STREAM_TYPE
            }
            // stream type needs to be set before the object is realized
            if (SL_OBJECT_STATE_UNREALIZED != ap->mObject.mState) {
                SL_LOGE("Cannot set stream type: audio player already realized");
                result = SL_RESULT_PRECONDITIONS_VIOLATED;
            } else {
                ap->mStreamType = type;
            }
        }
    } else if (strcmp((const char *) configKey, (const char *) SL_ANDROID_KEY_PERFORMANCE_MODE) == 0) {
        if (KEY_PARAMSIZE > valueSize) {
            SL_LOGE("Configuration error: value size too low to store valid value");
            result = SL_RESULT_BUFFER_INSUFFICIENT;
        } else {
            result = setPerformanceMode(&ap->mObject, &ap->mPerformanceMode, *(SLuint32 *) pConfigValue);
        }
    } else {
        SL_LOGE("Configuration error: unknown key");
        result = SL_RESULT_PARAMETER_INVALID;
    }
    return result;
}

static SLresult audioRecorder_setConfig(CAudioRecorder *ar, const SLchar *configKey,
        const void *pConfigValue, SLuint32 valueSize)
{
    SLresult result;

    if (strcmp((const char *) configKey, (const char *) SL_ANDROID_KEY_RECORDING_PRESET) == 0) {
        if (KEY_PARAMSIZE > valueSize) {
            SL_LOGE("Configuration error: value size too low to store valid value");
            result = SL_RESULT_BUFFER_INSUFFICIENT;
        } else {
            SLuint32 preset = *(SLuint32 *) pConfigValue;
            result = SL_RESULT_SUCCESS;
            switch (preset) {
            case SL_ANDROID_RECORDING_PRESET_GENERIC:
            case SL_ANDROID_RECORDING_PRESET_CAMCORDER:
            case SL_ANDROID_RECORDING_PRESET_VOICE_RECOGNITION:
            case SL_ANDROID_RECORDING_PRESET_VOICE_COMMUNICATION:
            case SL_ANDROID_RECORDING_PRESET_UNPROCESSED:
                break;
            case SL_ANDROID_RECORDING_PRESET_NONE: // it is an error to set preset "none"
            default:
                SL_LOGE("Cannot set recording preset: unknown preset");
                result = SL_RESULT_PARAMETER_INVALID;
                preset = SL_ANDROID_RECORDING_PRESET_GENERIC; // AUDIO_SOURCE_DEFAULT
                break;
            }
            // recording preset needs to be set before the object is realized
            if (SL_OBJECT_STATE_UNREALIZED != ar->mObject.mState) {
                SL_LOGE("Cannot set recording preset: audio recorder already realized");
                result = SL_RESULT_PRECONDITIONS_VIOLATED;
            } else {
                ar->mRecordPreset = preset;
            }
        }
    } else if (strcmp((const char *) configKey, (const char *) SL_ANDROID_KEY_PERFORMANCE_MODE) == 0) {
        if (KEY_PARAMSIZE > valueSize) {
            SL_LOGE("Configuration error: value size too low to store valid value");
            result = SL_RESULT_BUFFER_INSUFFICIENT;
        } else {
            result = setPerformanceMode(&ar->mObject, &ar->mPerformanceMode, *(SLuint32 *) pConfigValue);
        }
    } else {
        SL_LOGE("Configuration error: unknown key");
        result = SL_RESULT_PARAMETER_INVALID;
    }
    return result;
}

/* the getConfig() of a key with a 32 bit value: with pConfigValue NULL only the size, as in AOSP */
static SLresult getConfigValue(SLuint32 value, SLuint32 *pValueSize, void *pConfigValue)
{
    SLresult result;

    if (NULL == pConfigValue) {
        result = SL_RESULT_SUCCESS;
    } else if (KEY_PARAMSIZE > *pValueSize) {
        SL_LOGE("Configuration error: value size too low to store valid value");
        result = SL_RESULT_BUFFER_INSUFFICIENT;
    } else {
        *(SLuint32 *) pConfigValue = value;
        result = SL_RESULT_SUCCESS;
    }
    *pValueSize = KEY_PARAMSIZE;
    return result;
}

static SLresult IAndroidConfiguration_SetConfiguration(SLAndroidConfigurationItf self,
        const SLchar *configKey,
        const void *pConfigValue,
        SLuint32 valueSize)
{
    SL_ENTER_INTERFACE

    // object-specific code will check that valueSize is large enough for the key
    if (NULL == configKey || NULL == pConfigValue || valueSize == 0) {
        result = SL_RESULT_PARAMETER_INVALID;

    } else {
        IAndroidConfiguration *this = (IAndroidConfiguration *) self;
        interface_lock_exclusive(this);

        // route configuration to the appropriate object
        switch (IObjectToObjectID((this)->mThis)) {
        case SL_OBJECTID_AUDIORECORDER:
            result = audioRecorder_setConfig((CAudioRecorder *) this->mThis, configKey,
                    pConfigValue, valueSize);
            break;
        case SL_OBJECTID_AUDIOPLAYER:
            result = audioPlayer_setConfig((CAudioPlayer *) this->mThis, configKey,
                    pConfigValue, valueSize);
            break;
        default:
            result = SL_RESULT_FEATURE_UNSUPPORTED;
            break;
        }

        interface_unlock_exclusive(this);
    }

    SL_LEAVE_INTERFACE
}


static SLresult IAndroidConfiguration_GetConfiguration(SLAndroidConfigurationItf self,
        const SLchar *configKey,
        SLuint32 *pValueSize,
        void *pConfigValue)
{
    SL_ENTER_INTERFACE

    // non-NULL pValueSize is required, but a NULL pConfigValue is allowed, so
    // that we can report the actual value size without returning the value itself
    if (NULL == configKey || NULL == pValueSize) {
        result = SL_RESULT_PARAMETER_INVALID;
    } else {
        IAndroidConfiguration *this = (IAndroidConfiguration *) self;
        interface_lock_exclusive(this);

        // route configuration request to the appropriate object
        switch (IObjectToObjectID((this)->mThis)) {
        case SL_OBJECTID_AUDIORECORDER: {
            CAudioRecorder *ar = (CAudioRecorder *) this->mThis;
            if (strcmp((const char *) configKey, (const char *) SL_ANDROID_KEY_RECORDING_PRESET) == 0) {
                result = getConfigValue(ar->mRecordPreset, pValueSize, pConfigValue);
            } else if (strcmp((const char *) configKey, (const char *) SL_ANDROID_KEY_PERFORMANCE_MODE) == 0) {
                result = getConfigValue(ar->mPerformanceMode, pValueSize, pConfigValue);
            } else {
                SL_LOGE("Configuration error: unknown key");
                result = SL_RESULT_PARAMETER_INVALID;
            }
            break;
        }
        case SL_OBJECTID_AUDIOPLAYER: {
            CAudioPlayer *ap = (CAudioPlayer *) this->mThis;
            if (strcmp((const char *) configKey, (const char *) SL_ANDROID_KEY_STREAM_TYPE) == 0) {
                result = getConfigValue((SLuint32) ap->mStreamType, pValueSize, pConfigValue);
            } else if (strcmp((const char *) configKey, (const char *) SL_ANDROID_KEY_PERFORMANCE_MODE) == 0) {
                result = getConfigValue(ap->mPerformanceMode, pValueSize, pConfigValue);
            } else {
                SL_LOGE("Configuration error: unknown key");
                result = SL_RESULT_PARAMETER_INVALID;
            }
            break;
        }
        default:
            result = SL_RESULT_FEATURE_UNSUPPORTED;
            break;
        }

        interface_unlock_exclusive(this);
    }

    SL_LEAVE_INTERFACE
}


static const struct SLAndroidConfigurationItf_ IAndroidConfiguration_Itf = {
    IAndroidConfiguration_SetConfiguration,
    IAndroidConfiguration_GetConfiguration
};

void IAndroidConfiguration_init(void *self)
{
    IAndroidConfiguration *this = (IAndroidConfiguration *) self;
    this->mItf = &IAndroidConfiguration_Itf;
}
