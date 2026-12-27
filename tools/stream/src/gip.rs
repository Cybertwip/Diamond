// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//! USB Game Input Protocol for wired controllers with no system gamepad driver.
//! Keep the wire exchange in sync with PowerEngine's GipUSB and GipGamepad.
use crate::controls::{Pending, Report};
use rusb::{Context, Device, DeviceHandle, Direction, Error, Result, TransferType, UsbContext};
use std::{
    sync::{atomic::{AtomicBool, Ordering::Relaxed}, Arc, Mutex},
    thread,
    time::{Duration, Instant},
};

const VIRTUA: &str = "Virtua J36 GIP Gamepad";
const PDP: u16 = 0x0e6f;

fn product(vid: u16, pid: u16) -> Option<&'static str> {
    match (vid, pid) {
        (0x1209, 1) => Some(VIRTUA),
        (PDP, _) => Some("PDP Xbox GIP Controller"),
        (0x045e, 0x02d1 | 0x02dd | 0x02e3 | 0x02ea | 0x0b00 | 0x0b12 | 0x0b13) =>
            Some("Microsoft Xbox GIP Controller"),
        (0x24c6, 0x541a | 0x542a) => Some("PowerA Xbox GIP Controller"),
        _ => None,
    }
}

#[derive(Default)]
struct Protocol {
    sequence: u8,
    report: Report,
}

#[derive(Debug, PartialEq)]
enum Packet {
    Announce,
    Input,
    Guide,
    Other,
}

impl Protocol {
    fn ack(&mut self, data: &[u8]) -> Option<[u8; 13]> {
        let &[opcode, flags, seq, len, ..] = data else { return None };
        if flags & 0x10 == 0 {
            return None;
        }
        self.sequence = self.sequence.wrapping_add(1);
        Some([1, 0x20, self.sequence, 9, 0, opcode, flags, seq, len, 0, 0, 0, 0])
    }

    fn decode(&mut self, data: &[u8]) -> Packet {
        // Ignore partial reports, chunks and other clients on this USB interface.
        if data.len() < 4 || data.len() < 4 + usize::from(data[3]) || data[1] & 0xcf != 0 {
            return Packet::Other;
        }
        match data[0] {
            2 => Packet::Announce,
            7 if data[3] >= 1 => {
                self.report[1] = (self.report[1] & !0x40) | ((data[4] & 1) << 6);
                Packet::Guide
            }
            0x20 if data[3] >= 14 => {
                // PAD1 stores D-pad, ABXY, shoulders, triggers, View, Menu, Guide,
                // then stick clicks. Guide arrives on its own GIP channel.
                let word = |i: usize| u16::from_le_bytes([data[i], data[i+1]]);
                let buttons = u32::from(word(4));
                let mask = ((buttons >> 8) & 0x0f)
                    | (buttons & 0xf0)
                    | ((buttons >> 4) & 0x300)
                    | (u32::from(word(6) >= 256) << 10)
                    | (u32::from(word(8) >= 256) << 11)
                    | ((buttons & 0x08) << 9)
                    | ((buttons & 0x04) << 11)
                    | (u32::from(self.report[1] & 0x40) << 8)
                    | ((buttons & 0xc000) << 1);
                self.report[..4].copy_from_slice(&mask.to_le_bytes());
                for i in 0..4 {
                    let value = i32::from(word(10 + i*2) as i16);
                    let axis = if value.abs() < 4915 { 0 } else {
                        (value * 127 + value.signum() * 16384) / 32768
                    };
                    self.report[4+i] = (if i%2 == 0 { axis } else { -axis }) as i8 as u8;
                }
                Packet::Input
            }
            _ => Packet::Other,
        }
    }
}

struct Port {
    handle: DeviceHandle<Context>,
    input: u8,
    output: u8,
    in_bulk: bool,
    out_bulk: bool,
    buffer: Vec<u8>,
    protocol: Protocol,
}

impl Port {
    fn open(device: &Device<Context>, descriptor: &rusb::DeviceDescriptor, virtua: bool) -> Result<Self> {
        let config = device.active_config_descriptor().or_else(|_| device.config_descriptor(0))?;
        for alt in config.interfaces().flat_map(|iface| iface.descriptors()) {
            if alt.interface_number() != 0 || alt.class_code() != 0xff
                || (virtua && (alt.sub_class_code(), alt.protocol_code()) != (0x47, 0xd0)) {
                continue;
            }
            let endpoint = |direction| alt.endpoint_descriptors().find(|ep|
                ep.direction() == direction && matches!(ep.transfer_type(), TransferType::Interrupt | TransferType::Bulk));
            let (Some(input), Some(output)) = (endpoint(Direction::In), endpoint(Direction::Out)) else { continue };
            let handle = device.open()?;
            // Never detach xpad, GameController or a HID driver. The J36 shares
            // its development VID/PID, so check the exact product as well.
            if handle.kernel_driver_active(0) == Ok(true)
                || (virtua && handle.read_product_string_ascii(descriptor)? != VIRTUA) {
                return Err(Error::Busy);
            }
            if handle.active_configuration()? != config.number() {
                handle.set_active_configuration(config.number())?;
            }
            handle.claim_interface(0)?;
            if alt.setting_number() != 0 {
                handle.set_alternate_setting(0, alt.setting_number())?;
            }
            return Ok(Self {
                handle,
                input: input.address(),
                output: output.address(),
                in_bulk: input.transfer_type() == TransferType::Bulk,
                out_bulk: output.transfer_type() == TransferType::Bulk,
                buffer: vec![0; usize::from(input.max_packet_size()).max(64)],
                protocol: Protocol::default(),
            });
        }
        Err(Error::NotFound)
    }

    fn send(&self, data: &[u8]) -> Result<()> {
        let timeout = Duration::from_millis(100);
        let written = if self.out_bulk {
            self.handle.write_bulk(self.output, data, timeout)
        } else {
            self.handle.write_interrupt(self.output, data, timeout)
        }?;
        if written != data.len() { return Err(Error::Io); }
        Ok(())
    }

    fn receive(&mut self, ms: u64) -> Result<Packet> {
        let timeout = Duration::from_millis(ms);
        let size = if self.in_bulk {
            self.handle.read_bulk(self.input, &mut self.buffer, timeout)
        } else {
            self.handle.read_interrupt(self.input, &mut self.buffer, timeout)
        }?;
        if size == 0 { return Err(Error::Io); }
        let data = &self.buffer[..size];
        if let Some(reply) = self.protocol.ack(data) {
            self.send(&reply)?;
        }
        Ok(self.protocol.decode(data))
    }

    fn drain(&mut self, timeout: u64, stop: &AtomicBool) -> Result<()> {
        for _ in 0..30 {
            if stop.load(Relaxed) { return Err(Error::Interrupted); }
            match self.receive(timeout) {
                Ok(_) => (),
                Err(Error::Timeout) => break,
                Err(err) => return Err(err),
            }
        }
        Ok(())
    }

    fn initialize(&mut self, pdp: bool, stop: &AtomicBool) -> Result<()> {
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline {
            if stop.load(Relaxed) { return Err(Error::Interrupted); }
            match self.receive(100) {
                Ok(Packet::Announce | Packet::Input) => break,
                Ok(_) | Err(Error::Timeout) => (),
                Err(err) => return Err(err),
            }
        }
        // The extended power command really is 13 bytes with a 0x0f length.
        thread::sleep(Duration::from_millis(20));
        for packet in [
            &[5, 0x20, 0, 1, 0][..],
            &[5, 0x20, 0, 0x0f, 6, 0, 0, 0, 0, 0, 0, 0x55, 0x53][..],
        ] {
            self.send(packet)?;
            thread::sleep(Duration::from_millis(50));
            self.drain(80, stop)?;
        }
        if pdp {
            for packet in [
                &[0x0a, 0x20, 0, 3, 0, 1, 0x14][..],
                &[6, 0x20, 0, 2, 1, 0][..],
                &[6, 0x20, 0, 2, 2, 0][..],
            ] {
                self.send(packet)?;
                thread::sleep(Duration::from_millis(30));
            }
        }
        self.drain(50, stop)
    }
}

#[cfg(test)]
#[test]
#[ignore = "Requires an unclaimed wired GIP controller. Does not contact the handheld."]
fn wired_controller() {
    let context = Context::new().unwrap();
    let stop = AtomicBool::new(false);
    for usb in context.devices().unwrap().iter() {
        let Ok(desc) = usb.device_descriptor() else { continue };
        let Some(name) = product(desc.vendor_id(), desc.product_id()) else { continue };
        if name == VIRTUA { continue; }
        eprintln!("{name} {:04x}:{:04x}", desc.vendor_id(), desc.product_id());
        for a in usb.config_descriptor(0).unwrap().interfaces().flat_map(|i|i.descriptors()) {
            eprintln!("interface {} {:02x}/{:02x}/{:02x}",a.interface_number(),a.class_code(),a.sub_class_code(),a.protocol_code());
        }
        let mut port = Port::open(&usb, &desc, false).expect("claim gamepad");
        let start = Instant::now();
        port.initialize(desc.vendor_id()==PDP, &stop).expect("initialize GIP");
        eprintln!("Initialized in {:?}, {} ACKs", start.elapsed(), port.protocol.sequence);
        let mut count = 0;
        let deadline = Instant::now() + Duration::from_secs(3);
        let mut failures = 0;
        while Instant::now() < deadline {
            match port.receive(8) {
                Ok(Packet::Input) => count += 1,
                Ok(Packet::Announce) => panic!("controller restarted"),
                Ok(_) | Err(Error::Timeout) => (),
                Err(err) => {
                    failures+=1;
                    eprintln!("read GIP failed after {count} reports: {err}");
                    assert!(failures < 9);
                    thread::sleep(Duration::from_millis(8));
                }
            }
        }
        eprintln!("Read {count} input reports in 3 seconds");
        assert!(count > 0);
        return;
    }
    panic!("No supported wired controller");
}
