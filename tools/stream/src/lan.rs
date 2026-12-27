// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use crate::{
    usb::{Request, Result, Session},
    video::LIMIT,
};
use if_addrs::{IfAddr, Ifv4Addr};
use rustls::{ClientConfig, ClientConnection, RootCertStore, StreamOwned};
use ssh_key::{
    rand_core::{OsRng, RngCore},
    HashAlg, PrivateKey,
};
use std::{
    collections::BTreeSet,
    io::{self, Read, Write},
    net::{Ipv4Addr, SocketAddr, TcpStream, UdpSocket},
    sync::Mutex,
    time::{Duration, Instant},
};

pub const PORT: u16 = 47785;
const PROTOCOL: &str = "DIAMOND-STREAM/1";
type Stream = StreamOwned<ClientConnection, TcpStream>;
const AV: &[u8] = b"diamond-av/1";
const DUPLEX: &[u8] = b"diamond-av/2";
const PAD: &[u8] = b"diamond-pad/1";

fn local(net: &Ifv4Addr, ip: Ipv4Addr) -> bool {
    let mask = u32::from(net.netmask);
    ip.is_private()
        && ip != net.ip
        && net.broadcast != Some(ip)
        && (u32::from(ip) & mask) == (u32::from(net.ip) & mask)
}

pub fn discover() -> Result<Vec<Ipv4Addr>> {
    let mut nonce = [0; 16];
    OsRng
        .try_fill_bytes(&mut nonce)
        .map_err(|e| e.to_string())?;
    let nonce = hex::encode(nonce);
    let find = format!("{PROTOCOL} FIND {nonce}");
    let reply = format!("{PROTOCOL} HERE {nonce}");
    let socket = UdpSocket::bind((Ipv4Addr::UNSPECIFIED, 0))?;
    socket.set_broadcast(true)?;
    let mut nets = Vec::new();
    for iface in if_addrs::get_if_addrs()? {
        if let IfAddr::V4(net) = iface.addr {
            if let Some(broadcast) = net.broadcast {
                if net.ip.is_private()
                    && net.prefixlen < 31
                    && socket.send_to(find.as_bytes(), (broadcast, PORT)).is_ok()
                {
                    nets.push(net);
                }
            }
        }
    }
    if nets.is_empty() {
        return Ok(vec![]);
    }
    let mut peers = BTreeSet::new();
    let mut buf = [0u8; 96];
    let deadline = Instant::now() + Duration::from_millis(550);
    while let Some(left) = deadline.checked_duration_since(Instant::now()) {
        socket.set_read_timeout(Some(left.max(Duration::from_millis(1))))?;
        match socket.recv_from(&mut buf) {
            Ok((n, SocketAddr::V4(peer)))
                if peer.port() == PORT
                    && buf[..n] == *reply.as_bytes()
                    && nets.iter().any(|net| local(net, *peer.ip())) =>
            {
                peers.insert(*peer.ip());
                if peers.len() >= 32 {
                    break;
                }
            }
            Ok(_) => (),
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock
                ) =>
            {
                break
            }
            Err(e) => return Err(e.into()),
        }
    }
    Ok(peers.into_iter().collect())
}

pub fn connect(address: SocketAddr, key: &PrivateKey) -> Result<Stream> {
    let timeout = Duration::from_secs(4);
    let mut socket = TcpStream::connect_timeout(&address, timeout)?;
    socket.set_nodelay(true)?;
    socket.set_read_timeout(Some(timeout))?;
    socket.set_write_timeout(Some(timeout))?;

    // Discovery is a hint. Scope the advertised certificate to this connection
    // only. Authenticate the PC with a proof bound to this exact TLS session.
    let mut size = [0; 2];
    socket.read_exact(&mut size)?;
    let length = u16::from_be_bytes(size) as usize;
    if !(128..=2048).contains(&length) {
        return Err("Invalid stream certificate".into());
    }
    let mut der = vec![0; length];
    socket.read_exact(&mut der)?;
    let mut roots = RootCertStore::empty();
    roots.add(der.into())?;
    let mut config =
        ClientConfig::builder_with_provider(rustls::crypto::ring::default_provider().into())
            .with_protocol_versions(&[&rustls::version::TLS13])?
            .with_root_certificates(roots)
            .with_no_client_auth();
    config.alpn_protocols = vec![DUPLEX.to_vec(), AV.to_vec(), PAD.to_vec()];
    let mut conn = ClientConnection::new(config.into(), "diamond-stream.local".try_into()?)?;
    conn.complete_io(&mut socket)?;
    let nonce = conn.export_keying_material([0u8; 32], b"EXPORTER-Diamond-Stream", None)?;
    let public = &key
        .public_key()
        .key_data()
        .ed25519()
        .ok_or("Invalid debug key")?
        .0;
    let proof = key.sign("diamond-stream", HashAlg::Sha512, &nonce)?;
    let mut stream = StreamOwned::new(conn, socket);
    stream.write_all(&[public.as_slice(), proof.signature_bytes()].concat())?;
    let mut status = [0];
    stream.read_exact(&mut status)?;
    match status[0] {
        0 => Ok(stream),
        1 => Err("This computer needs approval. Pair once over USB Debug.".into()),
        2 => Err("Another computer is already streaming from this J36.".into()),
        _ => Err("The handheld declined the video connection.".into()),
    }
}

pub fn capabilities(stream: &Stream) -> (bool, bool) {
    let protocol = stream.conn.alpn_protocol();
    let av = protocol == Some(AV) || duplex(stream);
    (av, av || protocol == Some(PAD))
}

pub fn duplex(stream: &Stream) -> bool {
    stream.conn.alpn_protocol() == Some(DUPLEX)
}

// StreamOwned holds &mut ClientConnection through blocking reads. Read
// ciphertext outside the lock so the input writer can use the same paired
// TLS session even when the peer is still producing the next video packet.
struct Duplex {
    conn: Mutex<ClientConnection>,
    socket: TcpStream,
}

impl Duplex {
    fn send(&self, request: Request) -> Result<()> {
        let mut msg = [0u8; 9];
        let bytes: &[u8] = match request {
            Request::Frame { .. } => b"V",
            Request::Input(None) => b"R",
            Request::Input(Some(report)) => {
                msg[0] = b'I';
                msg[1..].copy_from_slice(&report);
                &msg
            }
        };
        let mut conn = self.conn.lock().unwrap();
        let mut socket = &self.socket;
        let mut tls = rustls::Stream::new(&mut *conn, &mut socket);
        tls.write_all(bytes)?;
        tls.flush()?;
        Ok(())
    }
}

impl Read for &Duplex {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        loop {
            match self.conn.lock().unwrap().reader().read(buf) {
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => (),
                result => return result,
            }
            let mut ciphertext = [0u8; 16384];
            let n = (&self.socket).read(&mut ciphertext)?;
            if n == 0 {
                return Err(io::ErrorKind::UnexpectedEof.into());
            }
            let mut bytes = &ciphertext[..n];
            let mut conn = self.conn.lock().unwrap();
            while !bytes.is_empty() {
                if conn.read_tls(&mut bytes)? == 0 {
                    return Err(io::ErrorKind::UnexpectedEof.into());
                }
                conn.process_new_packets().map_err(io::Error::other)?;
            }
        }
    }
}

pub fn live(stream: Stream, session: &Session, wake: &impl Fn()) -> Result<()> {
    let link = Duplex {
        conn: Mutex::new(stream.conn),
        socket: stream.sock,
    };
    session.duplex(
        wake,
        |request| link.send(request),
        |packet| receive(&mut &link, true, packet),
    )
}

pub fn next(
    stream: &mut Stream,
    pad: Option<crate::controls::Report>,
    packet: &mut Vec<u8>,
) -> Result<()> {
    let (audio, controls) = capabilities(stream);
    let mut request = [0u8; 9];
    let n = if let Some(report) = pad.filter(|_| controls) {
        request[0] = if audio { b'B' } else { b'P' };
        request[1..].copy_from_slice(&report);
        9
    } else {
        request[0] = if audio { b'A' } else { b'F' };
        1
    };
    stream.write_all(&request[..n])?;
    receive(stream, audio, packet)
}

fn receive(stream: &mut impl Read, audio: bool, packet: &mut Vec<u8>) -> Result<()> {
    let mut size = [0; 4];
    stream.read_exact(&mut size)?;
    let length = u32::from_le_bytes(size) as usize;
    if length > if audio { crate::usb::AV_LIMIT } else { LIMIT } {
        return Err("Invalid Wi-Fi frame length".into());
    }
    packet.resize(length, 0);
    stream.read_exact(packet)?;
    Ok(())
}
