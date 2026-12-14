// SPDX-License-Identifier: GPL-2.0-only
// Joinet J13 GS702C aotg_udc.0. Stock udc.ko gives the CMU, reset,
// port, PHY and PIO offsets. This revision uses 0x40a for external IRQ.
#include "usb.h"

#define R32(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define U8(a) (*(volatile uint8_t *)(0xb0240000u+(a)))
#define U16(a) (*(volatile uint16_t *)(0xb0240000u+(a)))
#define U32(a) R32(0xb0240000u+(a))
#define EP0 U8(2)
#define USBIRQ U8(0x18c)
#define INIRQ U8(0x188)
#define OUTIRQ U8(0x18a)
#define USBCS U8(0x1a3)
#define RESET_EP U8(0x1a2)
#define OUTCS U8(11)
#define INCS U8(15)

static void settle(unsigned us) {
    // Conservative delay during startup only. No dependency on a clock IRQ.
    for (unsigned i=0;i<us*512;i++) __asm__ volatile("nop");
}

static void phy(unsigned address, unsigned value) {
    U8(0x405) = value;
    unsigned lo = address&15, hi = address>>4;
    U8(0x404) = lo|16; settle(2);
    U8(0x404) = lo; settle(2);
    U8(0x404) = hi|16; settle(2);
    U8(0x404) = hi; settle(2);
    U8(0x404) = hi|16; settle(2);
}

static int init_port(void) {
    // Stock usbpll clock gate plus AOTG0 PHY and controller enables.
    R32(0xb0150080) |= 0x1500;
    settle(200);
    if ((R32(0xb0150080)&0x1500)!=0x1500) return -1;
    R32(0xb01500ac) &= ~8u;
    settle(3);
    R32(0xb01500ac) |= 8;
    settle(200);
    for (int i=0;U8(0x400)&1;i++) {
        if (i==10000) return -1;
        settle(2);
    }
    phy(0xe2,0x34);
    phy(0xe7,11);
    phy(0xe7,15);
    phy(0xe2,0x3c);
    phy(0xe4,4);
    phy(0x84,0x1a);
    U8(0x406)=16;
    R32(0xb0158090)=0;
    settle(2);
    R32(0xb0158090)=0x0f00003f;
    settle(10000);
    USBCS |= 64;
    settle(20000);
    USBIRQ = 255;
    U8(0x1bc) = 255;
    U8(0x1c0) = 255;
    U8(0x40a) = U8(0x40a);
    U8(0x40a) = 13;
    U8(0x40c) |= 128;
    U8(0x198) = 0x39;
    U8(0x194) = 1;
    U8(0x196) = 1;
    USBCS &= ~64;
    return 0;
}

static void reset_ep(unsigned ep) {
    RESET_EP = ep;
    RESET_EP = ep | 0x60; // FIFO and data toggle
}

static void write_packet(unsigned ep,const uint8_t *data,unsigned size) {
    // EP0 is a window. EP1/2 are fixed-address 32-bit FIFOs.
    for (unsigned i=0;i<size;i+=4) {
        uint32_t word = 0;
        for (unsigned j=0;j<4 && i+j<size;j++) word |= (uint32_t)data[i+j]<<(8*j);
        if (!ep) U32(0x100+i)=word;
        else U32(0x80+ep*4)=word;
    }
    if (!ep) U8(1)=size;
    else {
        U16(ep*8+4)=size;
        U8(ep*8+7)=0;
    }
}

static void endpoints(struct usb *u) {
    U8(10)=U8(14)=U8(22)=0;
    reset_ep(1);
    reset_ep(17);
    reset_ep(18);
    INIRQ = OUTIRQ = 255;
    if (!u->configured) return;
    U32(0x304)=0x80;
    U32(0x344)=0x480;
    U32(0x348)=0x880;
    U16(0x1e2)=U16(0x3e2)=u->packet;
    U16(0x3e4)=16;
    U8(10)=U8(14)=0x88;
    U8(22)=0x8c;
    U8(0x194)=7;
    U8(0x196)=3;
    OUTCS=0;
    static const uint8_t carrier[] = {0xa1,0x20,0,0,0,0,2,0,3,0};
    write_packet(2,carrier,sizeof carrier);
}

void usb_device(struct worker *w) {
    if (init_port()) return;
    struct usb u;
    usb_reset(&u,w,0);
    uint8_t data[USB_MPS];
    unsigned pos=0;
    int control=0;
    for (;;) {
        unsigned events=USBIRQ;
        if (events) USBIRQ=events;
        unsigned external=U8(0x40a);
        if (external&128) U8(0x40a)=external;
        if (U8(0x1bc)) U8(0x1bc)=U8(0x1bc);
        if (events&16) {
            usb_reset(&u,w,0);
            endpoints(&u);
            control=0;
        }
        if (events&32) u.packet=512;
        if (events&1) {
            uint8_t s[8];
            INIRQ=OUTIRQ=1;
            for (unsigned i=0;i<8;i++) s[i]=U8(0x180+i);
            control=usb_setup(&u,s);
            pos=0;
            if (control==USB_STALL) { EP0=1; control=0; }
            else if (control==USB_LINE) U8(0)=0;
            else if (!control) {
                if ((!s[0] && s[1]==9) || (s[0]==2 && s[1]==1)) endpoints(&u);
                // SET_ADDRESS is handled entirely by the Actions controller.
                if (s[0] || s[1]!=5) EP0=2;
            }
        }
        if (control>0 && (!pos || (INIRQ&1))) {
            INIRQ=1;
            unsigned n=(unsigned)control-pos;
            if (n>64) n=64;
            if (n) {
                write_packet(0,u.control+pos,n);
                pos+=n;
            } else {
                EP0=2; // release status-stage NAK
                control=0;
            }
        } else if (control==USB_LINE && (OUTIRQ&1)) {
            OUTIRQ=1;
            unsigned n=U8(0);
            for (unsigned i=0;i<7;i++) data[i]=U8(0x140+i);
            EP0=usb_line(&u,data,n) ? 1 : 2;
            control=0;
        }
        if (!u.configured) continue;
        if (INIRQ&6) INIRQ=INIRQ&6;
        if (INCS&2) continue;
        int n=usb_transmit(&u,data);
        if (n>=0) {
            write_packet(1,data,n);
        } else if ((OUTIRQ&2) && !(OUTCS&2)) {
            OUTIRQ=2;
            unsigned count=U16(8);
            if (count>u.packet) { reset_ep(1); usb_clear(&u); OUTCS=0; continue; }
            unsigned i=0;
            for (;i+4<=count;i+=4) {
                uint32_t word=U32(0x84);
                for (unsigned j=0;j<4;j++) data[i+j]=word>>(j*8);
            }
            while (i<count) data[i++]=U8(0x84);
            OUTCS=0;
            usb_receive(&u,data,count);
        }
    }
}
