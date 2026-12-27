// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#import <GameController/GameController.h>
#include <math.h>

static int8_t axis(float value) {
    return fabsf(value) < .15f ? 0 : (int8_t)lrintf(value * 127);
}

// GameController delivers updates to the main run loop. Only extended
// gamepads have the stick and face-button layout we forward.
int stream_pad_sample(uint8_t *report, char *name, size_t capacity) {
    @autoreleasepool {
        for (GCController *controller in GCController.controllers) {
            GCExtendedGamepad *pad = controller.extendedGamepad;
            if (!pad) continue;
            if (@available(macOS 12.0, *)) {
                if (!controller.attachedToDevice && !controller.vendorName.length) continue;
            }
            BOOL keys[] = {
                pad.dpad.up.pressed, pad.dpad.down.pressed, pad.dpad.left.pressed, pad.dpad.right.pressed,
                pad.buttonA.pressed, pad.buttonB.pressed, pad.buttonX.pressed, pad.buttonY.pressed,
                pad.leftShoulder.pressed, pad.rightShoulder.pressed, pad.leftTrigger.pressed, pad.rightTrigger.pressed,
                pad.buttonOptions.pressed, pad.buttonMenu.pressed, pad.buttonHome.pressed,
                pad.leftThumbstickButton.pressed, pad.rightThumbstickButton.pressed
            };
            for (unsigned i=0; i<sizeof(keys)/sizeof(*keys); ++i)
                if (keys[i]) report[i/8] |= 1u << (i%8);
            report[4]=axis(pad.leftThumbstick.xAxis.value);
            report[5]=axis(-pad.leftThumbstick.yAxis.value);
            report[6]=axis(pad.rightThumbstick.xAxis.value);
            report[7]=axis(-pad.rightThumbstick.yAxis.value);
            NSString *label=controller.vendorName.length ? controller.vendorName : @"Gamepad";
            snprintf(name,capacity,"%s",label.UTF8String);
            return 1;
        }
    }
    return 0;
}
