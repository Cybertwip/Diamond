// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Small IOKit bridge for tools/edid. Keep the packed IOI2CRequest ABI in C.
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/i2c/IOI2CInterface.h>
#include <mach/mach_time.h>
#include <stdint.h>
#include <unistd.h>

typedef void (*visitor)(uint64_t id, const UInt8 *edid, long length, unsigned buses);

static io_service_t external_framebuffer(io_service_t display) {
    io_service_t connector = 0, fb = 0;
    if (!IOObjectConformsTo(display, "AppleDisplay") ||
        IOObjectConformsTo(display, "AppleBacklightDisplay") ||
        IORegistryEntryGetParentEntry(display, kIOServicePlane, &connector))
        return 0;
    IOReturn result = IORegistryEntryGetParentEntry(connector, kIOServicePlane, &fb);
    IOObjectRelease(connector);
    if (result)
        return 0;
    CFTypeRef builtin = IORegistryEntryCreateCFProperty(fb, CFSTR("built-in"), NULL, 0);
    if (builtin || !IOObjectConformsTo(fb, "IOFramebuffer")) {
        if (builtin)
            CFRelease(builtin);
        IOObjectRelease(fb);
        return 0;
    }
    return fb;
}

IOReturn edid_displays(visitor visit) {
    io_iterator_t iter;
    IOReturn result = IOServiceGetMatchingServices(kIOMainPortDefault,
                                                  IOServiceMatching("AppleDisplay"), &iter);
    if (result)
        return result;
    io_service_t display;
    while ((display = IOIteratorNext(iter))) {
        uint64_t id;
        io_service_t fb = external_framebuffer(display);
        CFDataRef data = IORegistryEntryCreateCFProperty(display, CFSTR("IODisplayEDID"), NULL, 0);
        if (fb && data && CFGetTypeID(data) == CFDataGetTypeID() &&
            !IORegistryEntryGetRegistryEntryID(display, &id)) {
            IOItemCount buses = 0;
            IOFBGetI2CInterfaceCount(fb, &buses);
            visit(id, CFDataGetBytePtr(data), CFDataGetLength(data), buses);
        }
        if (data)
            CFRelease(data);
        if (fb)
            IOObjectRelease(fb);
        IOObjectRelease(display);
    }
    IOObjectRelease(iter);
    return kIOReturnSuccess;
}

// Re-resolve this exact connection on open. Never probe other framebuffers.
IOReturn edid_open(uint64_t id, IOI2CConnectRef *connection) {
    io_service_t display = IOServiceGetMatchingService(kIOMainPortDefault,
                                                       IORegistryEntryIDMatching(id));
    if (!display)
        return kIOReturnNoDevice;
    io_service_t fb = external_framebuffer(display);
    IOObjectRelease(display);
    if (!fb)
        return kIOReturnNoDevice;
    IOItemCount count = 0;
    io_service_t interface;
    IOReturn result = IOFBGetI2CInterfaceCount(fb, &count);
    if (!result && count != 1)
        result = kIOReturnUnsupported;
    if (!result)
        result = IOFBCopyI2CInterfaceForBus(fb, 0, &interface);
    IOObjectRelease(fb);
    if (!result) {
        result = IOI2CInterfaceOpen(interface, 0, connection);
        IOObjectRelease(interface);
    }
    return result;
}

IOReturn edid_close(IOI2CConnectRef connection) {
    return IOI2CInterfaceClose(connection, 0);
}

// DDC/CI Get VCP Feature (0x01) at 7-bit address 0x37. Keep this separate
// from the EDID EEPROM and never accept a raw command or a setting value.
IOReturn ddcci_get(IOI2CConnectRef connection, uint8_t code, int method,
                   uint8_t reply[11], uint32_t *received) {
    enum { DDC_REPLY, FIXED_REPLY, SPLIT_REPLY };
    uint8_t query[] = {0x51, 0x82, 0x01, code, 0x6e ^ 0x51 ^ 0x82 ^ 0x01 ^ code};
    IOI2CRequest req = {
        .sendAddress = 0x6e, .sendTransactionType = kIOI2CSimpleTransactionType,
        .sendBuffer = (vm_address_t)query, .sendBytes = sizeof(query),
    };
    if (method == SPLIT_REPLY) {
        // Some bridges need a separate fixed-length read after the request.
        IOReturn result = IOI2CSendRequest(connection, 0, &req);
        if (result || req.result)
            return result ? result : req.result;
        if (req.sendBytes != sizeof(query))
            return kIOReturnUnderrun;
        usleep(100000);
        req = (IOI2CRequest){.replyTransactionType = kIOI2CSimpleTransactionType};
    } else {
        mach_timebase_info_data_t timebase;
        mach_timebase_info(&timebase);
        req.minReplyDelay = 60000000ULL * timebase.denom / timebase.numer;
        req.replyTransactionType = method == DDC_REPLY ? kIOI2CDDCciReplyTransactionType
                                                       : kIOI2CSimpleTransactionType;
    }
    req.replyAddress = 0x6f;
    req.replySubAddress = 0x51;
    req.replyBuffer = (vm_address_t)reply;
    req.replyBytes = 11;
    IOReturn result = IOI2CSendRequest(connection, 0, &req);
    if (result || req.result)
        return result ? result : req.result;
    if ((method != SPLIT_REPLY && req.sendBytes != sizeof(query)) || req.replyBytes > 11)
        return kIOReturnUnderrun;
    *received = req.replyBytes;
    return kIOReturnSuccess;
}

// IOKit uses wire addresses for seven-bit DDC address 0x50. A read sends
// just the offset. Only a byte write includes a second byte in the payload.
static IOReturn transfer(IOI2CConnectRef connection, uint8_t *send, unsigned size,
                         uint8_t *reply, unsigned length) {
    IOI2CRequest req = {
        .sendTransactionType = kIOI2CSimpleTransactionType,
        .sendAddress = 0xa0,
        .sendBuffer = (vm_address_t)send,
        .sendBytes = size,
    };
    if (length) {
        req.replyTransactionType = kIOI2CSimpleTransactionType;
        req.replyAddress = 0xa1;
        req.replyBuffer = (vm_address_t)reply;
        req.replyBytes = length;
    }
    IOReturn result = IOI2CSendRequest(connection, 0, &req);
    if (result || req.result)
        return result ? result : req.result;
    if (req.sendBytes != size || req.replyBytes != length)
        return kIOReturnUnderrun;
    return kIOReturnSuccess;
}

IOReturn edid_read(IOI2CConnectRef connection, uint8_t offset, uint8_t *reply, unsigned length) {
    if (!length || length > 256u - offset)
        return kIOReturnBadArgument;
    return transfer(connection, &offset, 1, reply, length);
}

IOReturn edid_write_byte(IOI2CConnectRef connection, uint8_t offset, uint8_t value) {
    uint8_t bytes[] = {offset, value};
    return transfer(connection, bytes, sizeof(bytes), NULL, 0);
}
