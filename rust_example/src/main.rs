//! # Esempio Rust: 8N1 HW + parità EVEN in SW
//!
//! Stessa identica logica del file Python equivalente.
//!
//! Vedere [`../README.md`] per la spiegazione dettagliata del problema e
//! perché è necessario questo workaround su UART ARMv7 SAMA5 / atmel_serial.
//!
//! ## Build locale
//! ```bash
//! cargo build --release
//! ```
//!
//! ## Cross-compile per ARMv7 (Microchip SAMA5, musl statico)
//! ```bash
//! rustup target add armv7-unknown-linux-musleabihf
//! cargo install cargo-zigbuild
//! cargo zigbuild --release --target armv7-unknown-linux-musleabihf
//! ```

use std::io::{Read, Write};
use std::time::Duration;

use clap::Parser;
use log::{debug, info, warn};
use serialport::{ClearBuffer, DataBits, FlowControl, Parity, SerialPort, StopBits};

// ---------------------------------------------------------------------------
// 1. Helpers pure per encode/decode parity EVEN
// ---------------------------------------------------------------------------

/// Calcola il numero di '1' nel byte (popcount).
/// Usiamo un loop semplice per rendere la funzione "banale da tradurre in
/// qualsiasi altro linguaggio"; i compilatori Rust/LLVM riconoscono il
/// pattern e generano l'istruzione `popcnt` nativa quando disponibile.
#[inline]
fn popcount_u8(mut b: u8) -> u8 {
    let mut cnt = 0u8;
    for _ in 0..8 {
        cnt += b & 1;
        b >>= 1;
    }
    cnt
}

/// Decodifica un byte letto con seriale 8N1: MSB = parity EVEN, 7 bit bassi = dato.
///
/// Ritorna `(dato_7_bit, parity_ok)`
#[inline]
pub fn sw_decode_even_parity(raw_byte: u8) -> (u8, bool) {
    let parity_bit = (raw_byte >> 7) & 0x01;
    let data       = raw_byte & 0x7F;
    let ones       = popcount_u8(data);
    let total      = ones + parity_bit;
    let ok         = (total & 1) == 0;
    (data, ok)
}

/// Codifica un dato 7-bit + parity EVEN in un byte a 8 bit, da spedire su 8N1.
#[inline]
pub fn sw_encode_even_parity(data_7_bit: u8) -> u8 {
    let data       = data_7_bit & 0x7F;
    let ones       = popcount_u8(data);
    let parity_bit = if ones % 2 == 0 { 0u8 } else { 1u8 };
    data | (parity_bit << 7)
}

// ---------------------------------------------------------------------------
// 2. Canale seriale: 8N1 + parity SW
// ---------------------------------------------------------------------------

pub struct SerialChannel {
    port: Box<dyn SerialPort>,
    unget_buf: Option<u8>,
    debug: bool,
}

impl SerialChannel {
    /// Apre la porta SEMPRE in 8N1 (parity NONE a livello HW).
    /// La parity EVEN viene calcolata in software da `getc/putc`.
    pub fn open(
        path: &str,
        baud: u32,
        timeout: Duration,
        debug: bool,
    ) -> Result<Self, Box<dyn std::error::Error>> {
        info!(
            "Opening serial port {} @ {} baud, 8N1, timeout={:?} \
             [compat: 8N1 hw, 7E1 sw parity EVEN (come geiger.py)]",
            path, baud, timeout
        );

        let port = serialport::new(path, baud)
            .data_bits(DataBits::Eight)
            .parity(Parity::None)
            .stop_bits(StopBits::One)
            .flow_control(FlowControl::None)
            .timeout(timeout)
            .open()?;

        let mut ch = SerialChannel { port, unget_buf: None, debug };

        // DTR/RTS = alti per sicurezza.
        let _ = ch.port.write_request_to_send(true);
        let _ = ch.port.write_data_terminal_ready(true);
        ch.port.clear(ClearBuffer::All)?;

        Ok(ch)
    }

    /// Mette un byte indietro nel buffer (utile per parser pushback).
    pub fn ungetc(&mut self, b: u8) {
        self.unget_buf = Some(b);
    }

    /// Legge 1 byte e applica la parity-sw; ritorna `None` se timeout.
    pub fn getc(&mut self) -> Result<Option<u8>, Box<dyn std::error::Error>> {
        if let Some(pb) = self.unget_buf.take() {
            return Ok(Some(pb));
        }
        let mut buf = [0u8; 1];
        let res = self.port.read(&mut buf);
        match res {
            Ok(0) => Ok(None),
            Ok(1) => {
                let (data, ok) = sw_decode_even_parity(buf[0]);
                if !ok {
                    warn!(
                        "Parity ERROR raw=0x{:02x} data=0x{:02x}",
                        buf[0], data
                    );
                }
                if self.debug {
                    debug!(
                        "RX raw=0x{:02x} -> data=0x{:02x} '{}'",
                        buf[0],
                        data,
                        if (0x20..0x7F).contains(&data) { data as char } else { '.' }
                    );
                }
                Ok(Some(data))
            }
            Ok(n) => panic!("read ha restituito {} byte (atteso 1)", n),
            Err(e) if e.kind() == std::io::ErrorKind::TimedOut => Ok(None),
            Err(e) => Err(Box::new(e)),
        }
    }

    /// Come `getc` ma non mette a rischio l'ownership in caso di errore.
    /// (Separato solo per facilitare l'uso nei parser.)
    pub fn try_getc(&mut self) -> Option<u8> {
        match self.getc() {
            Ok(b) => b,
            Err(e) => {
                warn!("try_getc error: {}", e);
                None
            }
        }
    }

    /// Scrive un byte 7-bit sul cavo 8N1 + parity sw.
    pub fn putc(&mut self, b: u8) -> Result<(), Box<dyn std::error::Error>> {
        let wire = sw_encode_even_parity(b);
        if self.debug {
            debug!("TX data=0x{:02x} -> wire=0x{:02x}", b, wire);
        }
        self.port.write_all(&[wire])?;
        Ok(())
    }

    /// Scrive una sequenza di byte 7-bit.
    pub fn puts(&mut self, data: &[u8]) -> Result<(), Box<dyn std::error::Error>> {
        let buf: Vec<u8> = data.iter().copied().map(sw_encode_even_parity).collect();
        if self.debug {
            debug!("TX {} bytes -> {}", buf.len(), hex(&buf));
        }
        self.port.write_all(&buf)?;
        Ok(())
    }
}

fn hex(b: &[u8]) -> String {
    let mut s = String::with_capacity(b.len() * 2);
    for byte in b {
        use std::fmt::Write as _;
        let _ = write!(s, "{:02x}", byte);
    }
    s
}

// ---------------------------------------------------------------------------
// 3. Parser minimo frame RV22
// ---------------------------------------------------------------------------

const RV22_FRAME_LEN: usize = 7; // exp, m1, m2, m3, tip, all, CR (dopo '%')

pub fn rv22_loop(
    ch: &mut SerialChannel,
    max_frames: Option<usize>,
) -> Result<usize, Box<dyn std::error::Error>> {
    info!("In attesa frame RV22 (Ctrl+C per terminare)...");
    let mut parsed = 0usize;
    let mut state: u8 = 0;   // 0 = WAIT '%', 1 = IN_FRAME
    let mut buf = [0u8; RV22_FRAME_LEN];
    let mut i = 0usize;

    loop {
        let Some(b) = ch.getc()? else { continue };
        match state {
            0 => {
                if b == b'%' {
                    state = 1;
                    i = 0;
                } else {
                    debug!("Skip byte fuori-frame: 0x{:02x}", b);
                }
            }
            1 => {
                buf[i] = b;
                i += 1;
                if i == RV22_FRAME_LEN {
                    state = 0;
                    parsed += 1;
                    print_frame(&buf);
                    if let Some(m) = max_frames {
                        if parsed >= m {
                            return Ok(parsed);
                        }
                    }
                }
            }
            _ => unreachable!(),
        }
    }
}

fn print_frame(f: &[u8; RV22_FRAME_LEN]) {
    let [exp, m1, m2, m3, tip, all, cr] = *f;
    info!(
        "RV22 frame -> exp={} dose={}{}{} tip={} all={} cr=0x{:02x}",
        exp as char, m1 as char, m2 as char, m3 as char, tip as char, all as char, cr
    );
    if !(b'0'..=b'6').contains(&exp) {
        warn!("  exp fuori range '0'..'6': 0x{:02x}", exp);
    }
    if !(tip == b'0' || tip == b'1' || tip == b'@') {
        warn!("  tip non in {{0,1,@}}: 0x{:02x}", tip);
    }
    if !(b'0'..=b'4').contains(&all) {
        warn!("  allarme fuori range '0'..'4': 0x{:02x}", all);
    }
    if cr != 0x0D {
        warn!("  CR atteso 0x0D, trovato 0x{:02x}", cr);
    }
}

// ---------------------------------------------------------------------------
// 4. Entry point + CLI
// ---------------------------------------------------------------------------

#[derive(Parser, Debug)]
#[command(version, about, long_about = None)]
struct Args {
    /// Porta seriale (es. /dev/ttyS0, /dev/ttyUSB0)
    #[arg(short, long)]
    port: String,

    /// Baud rate
    #[arg(short, long, default_value_t = 300)]
    baud: u32,

    /// Timeout lettura (ms)
    #[arg(long, default_value_t = 1000)]
    timeout_ms: u64,

    /// Stampa ogni byte ricevuto/trasmesso
    #[arg(long)]
    debug: bool,

    /// Esci dopo N frame ricevuti
    #[arg(long)]
    max_frames: Option<usize>,

    /// Self-test encode/decode parità
    #[arg(long)]
    test_encdec: bool,
}

fn self_test() -> bool {
    info!("Self-test encode/decode parity EVEN sw ...");
    let casi = [0x00u8, 0x25, 0x30, 0x31, 0x38, 0x0D, 0x40, 0x7F, 0x55, 0x01];
    let mut fail = 0usize;
    for v in casi {
        let w = sw_encode_even_parity(v);
        let (d, ok) = sw_decode_even_parity(w);
        if d != v || !ok {
            warn!("FAIL: 0x{v:02x} -> enc 0x{w:02x} -> dec 0x{d:02x} ok={ok}");
            fail += 1;
        }
    }
    if fail == 0 {
        info!("Self-test OK: simmetria encode/decode perfetta");
        true
    } else {
        warn!("Self-test FALLITO ({fail} errori)");
        false
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args = Args::parse();

    let mut log_filter = "uart_parity_fix_example=info";
    if args.debug {
        log_filter = "uart_parity_fix_example=debug";
    }
    env_logger::Builder::from_env(env_logger::Env::default().default_filter_or(log_filter))
        .format_timestamp_secs()
        .init();

    if args.test_encdec {
        let ok = self_test();
        return if ok { Ok(()) } else { Err("selftest failed".into()) };
    }

    let mut ch = SerialChannel::open(
        &args.port,
        args.baud,
        Duration::from_millis(args.timeout_ms),
        args.debug,
    )?;
    let n = rv22_loop(&mut ch, args.max_frames)?;
    info!("Fine. Frame ricevuti = {}", n);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parity_symmetry_all_bytes() {
        for v in 0..=0x7Fu8 {
            let w = sw_encode_even_parity(v);
            let (d, ok) = sw_decode_even_parity(w);
            assert_eq!(d, v);
            assert!(ok);
        }
    }

    #[test]
    fn parity_errors_detected() {
        // 0x25 = '%' -> enc 0xA5 (parity 1, ones=3 -> 4 pari).
        // Forziamo l'MSB a 0 -> ones=3 dispari -> errore.
        let (data, ok) = sw_decode_even_parity(0x25);
        assert_eq!(data, 0x25);
        assert!(!ok);
    }
}
