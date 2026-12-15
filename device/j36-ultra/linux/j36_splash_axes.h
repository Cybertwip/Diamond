/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Alternate the two inherited vertical stick channels without waiting for
 * conversions inside a display interrupt. The caller owns AUXADC. */
static const unsigned channels[] = {14, 13};
static int centers[2], axes[2], pending = -1;
static unsigned next_axis, stopped_at[2];
static void splash_axes_start(unsigned now)
{
    splash_adc_write(3,(1u << channels[0]) | (1u << channels[1]));
    stopped_at[0]=stopped_at[1]=now;
}
static int splash_axis_sample(unsigned now, unsigned settle)
{
    if (pending >= 0) {
        unsigned ch = channels[pending], sample = splash_adc_read(5 + ch);
        splash_adc_write(3,1u << ch);
        stopped_at[pending] = now;
        axes[pending] = 0;
        if (sample & 4096) {
            int raw = sample & 4095;
            if (!centers[pending] && __builtin_abs(raw - 2350) <= 150)
                centers[pending] = raw;
#ifdef J36_REQUIRE_STICK_CENTER
            /* A disconnected channel can read zero. Only arm that stick once
             * a real, centered conversion has arrived from its own channel. */
            if (!centers[pending]) raw = 2350;
#endif
            int center = centers[pending] ? centers[pending] : 2350;
            int delta = pending ? raw - center : center - raw;
            int span = center - 800 > 3900 - center ? center - 800 : 3900 - center;
            int mag = __builtin_abs(delta);
            if (mag > span) mag = span;
            if (mag > 150) axes[pending] = (delta < 0 ? -4096 : 4096) * (mag - 150) / (span - 150);
        }
    }
    unsigned i = next_axis, ch = channels[i];
    pending = -1;
    next_axis ^= 1;
    if (!(splash_adc_read(4) & 1) && !(splash_adc_read(5 + ch) & 4096) && now - stopped_at[i] >= settle) {
        splash_adc_write(2,1u << ch);
        pending = (int)i;
    } else {
        splash_adc_write(3,1u << ch);
        stopped_at[i] = now;
        axes[i] = 0;
    }
    return __builtin_abs(axes[0]) >= __builtin_abs(axes[1]) ? axes[0] : axes[1];
}
