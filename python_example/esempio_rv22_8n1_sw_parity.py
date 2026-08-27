#!/usr/bin/env python3
"""
esempio_rv22_8n1_sw_parity.py
=============================

Esempio MINIMO e AUTO-CONTENUTO per dimostrare la fix "8N1 hardware +
parita' EVEN in software" al problema della UART ARMv7/Microchip SAMA5 che
non supporta nativamente la modalita' 7E1 a livello hardware.

VEDI ANCHE:
  ../README.md    -> spiegazione tecnica completa del problema
  ../rust_example -> implementazione equivalente in Rust

Dipendenze:
    pip install pyserial

Utilizzo (sul target ARM o su qualsiasi macchina Linux con seriale):
    python esempio_rv22_8n1_sw_parity.py --port /dev/ttyS0 --baud 300
    python esempio_rv22_8n1_sw_parity.py --port /dev/ttyUSB0 --baud 9600 --debug
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from dataclasses import dataclass
from typing import Optional, Tuple

try:
    import serial
except ImportError:
    print("[ERRORE] Modulo 'pyserial' non trovato.  Esegui:  pip install pyserial")
    sys.exit(2)


# ---------------------------------------------------------------------------
# 1. FUNZIONI BASE: codifica / decodifica parita' EVEN in SW
# ---------------------------------------------------------------------------

def _popcount(b: int) -> int:
    """Restituisce il numero di bit a '1' nel byte 'b' (0..0xFF).

    Python >= 3.10 ha 'int.bit_count()'; per compatibilita' usiamo la
    versione "pura" che si puo' replicare in C / Rust / qualsiasi altro
    linguaggio esattamente allo stesso modo.
    """
    b &= 0xFF
    cnt = 0
    while b:
        cnt += b & 1
        b >>= 1
    return cnt


def sw_decode_even_parity(raw_byte: int,
                          *,
                          log_parity_errors: bool = True,
                          logger: Optional[logging.Logger] = None,
                          ) -> Tuple[int, bool]:
    """Decodifica un byte arrivato in modalita' 8N1 trattando l'MSB come
    bit di parita' EVEN.

    Restituisce:
        (data_7_bit, parity_was_ok)
        - data_7_bit : int in [0..0x7F]   (dato logico 7-bit)
        - parity_was_ok : True se il conteggio degli '1' era PARI,
                          False se c'e' stato un parity-error.
    """
    raw_byte &= 0xFF
    parity_bit = (raw_byte >> 7) & 0x01
    data       = raw_byte & 0x7F
    ones_count = _popcount(data)
    total      = ones_count + parity_bit
    ok         = (total % 2) == 0

    if not ok and log_parity_errors and logger is not None:
        logger.warning("Parity ERROR: raw=0x%02x data=0x%02x parity=%d ones=%d",
                       raw_byte, data, parity_bit, ones_count)
    return data, ok


def sw_encode_even_parity(data_7_bit: int) -> int:
    """Calcola un byte a 8 bit da spedire su una seriale 8N1 tale che il
    dispositivo remoto (che legge in 7E1 HW) lo ricevera' come dato logico
    'data_7_bit' con parita' EVEN corretta.
    """
    data_7_bit &= 0x7F
    ones = _popcount(data_7_bit)
    parity_bit = 0 if (ones % 2 == 0) else 1
    return data_7_bit | (parity_bit << 7)


# ---------------------------------------------------------------------------
# 2. WRAPPER MINIMO di una seriale 8N1 + parity SW
# ---------------------------------------------------------------------------

@dataclass
class Uart8n1SwEvenParity:
    """Piccolo wrapper attorno a pyserial:
      - APRTE LA PORTA SEMPRE in 8N1 (nessuna parity HW)
      - PER OGNI BYTE LETTO  -> sw_decode_even_parity()
      - PER OGNI BYTE SCRITTO -> sw_encode_even_parity()
    """

    port_path: str
    baudrate:  int = 300
    timeout_s: float = 1.0
    debug:     bool = False

    def __post_init__(self) -> None:
        self.log = logging.getLogger("uart8n1")
        self._ser: Optional[serial.Serial] = None

    # ---- lifecycle -------------------------------------------------------
    def open(self) -> None:
        self.log.info("Apro seriale %s @ %d baud, 8N1 (parity EVEN sw-only)",
                      self.port_path, self.baudrate)
        self._ser = serial.Serial(
            port=self.port_path,
            baudrate=self.baudrate,
            bytesize=serial.EIGHTBITS,        # <-- 8 bit (non 7!)
            parity=serial.PARITY_NONE,         # <-- NESSUNA parity HW (non EVEN!)
            stopbits=serial.STOPBITS_ONE,
            timeout=self.timeout_s,
            xonxoff=False,
            rtscts=False,
            dsrdtr=False,
        )
        # Forza DTR e RTS attivi come sicurezza per periferiche che si
        # alimentano tramite phantom-power o hanno bisogno dei handshake.
        try:
            self._ser.dtr = True
            self._ser.rts = True
        except Exception:
            pass
        self._ser.reset_input_buffer()
        self._ser.reset_output_buffer()
        self.log.info("Seriale OK. fd=%s", getattr(self._ser, "fd", "n/a"))

    def close(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            finally:
                self._ser = None

    # ---- RX --------------------------------------------------------------
    def getc(self) -> Optional[int]:
        """Legge 1 byte, applica la parity sw.
        Ritorna:
           None       = timeout / nessun byte
           int [0..0x7F] = dato logico valido
        """
        assert self._ser is not None, "Devi chiamare open() prima"
        raw = self._ser.read(1)
        if not raw:
            return None
        data, _ok = sw_decode_even_parity(raw[0], logger=self.log)
        if self.debug:
            self.log.debug("RX raw=0x%02x -> data=0x%02x '%s'",
                           raw[0], data,
                           chr(data) if 0x20 <= data < 0x7F else '.')
        return data

    # ---- TX --------------------------------------------------------------
    def putc(self, data_7_bit: int) -> None:
        assert self._ser is not None
        wire_byte = sw_encode_even_parity(data_7_bit)
        if self.debug:
            self.log.debug("TX data=0x%02x -> wire=0x%02x", data_7_bit, wire_byte)
        self._ser.write(bytes([wire_byte]))

    def puts(self, data_bytes: bytes) -> None:
        assert self._ser is not None
        out = bytes(sw_encode_even_parity(b) for b in data_bytes)
        if self.debug:
            self.log.debug("TX %d bytes -> %s", len(data_bytes), out.hex())
        self._ser.write(out)


# ---------------------------------------------------------------------------
# 3. ESEMPIO CONCRETO: parser minimo frame RV22 (sonda Geiger)
# ---------------------------------------------------------------------------

RV22_FRAME_LEN = 7  # subito dopo il '%' arrivano: exp m1 m2 m3 tip all CR


def rv22_parse_loop(uart: Uart8n1SwEvenParity,
                    *,
                    exit_after_n_frames: Optional[int] = None,
                    ) -> int:
    """Ascolta la sonda RV22 e stampa ogni misura ricevuta.

    Formato atteso (caratteri 7-bit, tutti ASCII tranne CR):
      '%'   exp   m1   m2   m3   tip   all   0x0D

    Ritorna il numero di frame completi ricevuti.
    """
    log = logging.getLogger("rv22")
    n_parsed = 0
    state    = "WAIT_START"   # WAIT_START o IN_FRAME
    buf: list[int] = []

    def _print_frame(b7: list[int]) -> None:
        try:
            exp_b, m1_b, m2_b, m3_b, tip_b, all_b, cr_b = b7
        except ValueError:
            return
        exp = chr(exp_b); m1 = chr(m1_b); m2 = chr(m2_b); m3 = chr(m3_b)
        tip = chr(tip_b); allarm = chr(all_b)
        cr = cr_b
        log.info("RICEVUTO frame RV22 -> exp=%s dose=%s%s%s tip=%s all=%s cr=0x%02x",
                 exp, m1, m2, m3, tip, allarm, cr)
        # Controlli semantici minimi (come nel C originale rv22.c):
        if not (b'0' <= exp_b <= b'6'):
            log.warning("  exp fuori range '0'..'6': 0x%02x '%s'", exp_b, exp)
        if tip_b not in (b'0'[0], b'1'[0], b'@'[0]):
            log.warning("  tip non in {0,1,@}: 0x%02x", tip_b)
        if not (b'0' <= all_b <= b'4'):
            log.warning("  livello allarme fuori range: 0x%02x", all_b)
        if cr_b != 0x0D:
            log.warning("  CR mancante, atteso 0x0D trovato 0x%02x", cr_b)

    try:
        while True:
            byte = uart.getc()
            if byte is None:
                continue  # timeout, riprova
            if state == "WAIT_START":
                if byte == ord('%'):
                    state = "IN_FRAME"
                    buf = [ord('%')]
                # ignoriamo qualsiasi altro byte finche' non inizia un frame
                else:
                    if log.isEnabledFor(logging.DEBUG):
                        log.debug("Scarto byte fuori-frame: 0x%02x '%s'",
                                  byte, chr(byte) if 0x20 <= byte < 0x7F else '.')
                continue

            # state == IN_FRAME
            buf.append(byte)
            if len(buf) == RV22_FRAME_LEN + 1:
                # abbiamo gia' '%' + 7 caratteri
                _print_frame(buf[1:])
                n_parsed += 1
                state = "WAIT_START"
                buf = []
                if exit_after_n_frames is not None and n_parsed >= exit_after_n_frames:
                    return n_parsed
    except KeyboardInterrupt:
        log.info("Interrotto dall'utente (Ctrl+C)")
        return n_parsed


# ---------------------------------------------------------------------------
# 4. MAIN
# ---------------------------------------------------------------------------

def _configure_logging(debug: bool) -> None:
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(
        description="Esempio 8N1 + parity SW per dispositivi 7E1 (es. sonda RV22)",
    )
    p.add_argument("--port",  required=True, help="Dispositivo seriale (es. /dev/ttyS0)")
    p.add_argument("--baud",  type=int, default=300, help="Baud rate (default 300)")
    p.add_argument("--timeout", type=float, default=1.0, help="Timeout lettura s (default 1.0)")
    p.add_argument("--debug", action="store_true", help="Stampa ogni byte ricevuto")
    p.add_argument("--max-frames", type=int, default=None,
                   help="Esci dopo N frame ricevuti (default: infinito)")
    p.add_argument("--test-encdec", action="store_true",
                   help="Esegui self-test interno di encode/decode ed esci")
    args = p.parse_args(argv)
    _configure_logging(args.debug)
    log = logging.getLogger("main")

    # --- Self-test (utile per assicurarsi che la logica parity sia corretta)
    if args.test_encdec:
        log.info("Self-test encode/decode parita' EVEN SW ...")
        fail = 0
        for valore in (0x00, 0x25, 0x30, 0x31, 0x38, 0x0D, 0x40, 0x7F, 0x55, 0x01):
            w = sw_encode_even_parity(valore)
            d, ok = sw_decode_even_parity(w, log_parity_errors=False)
            if d != valore or not ok:
                log.error("FAIL: 0x%02x -> enc 0x%02x -> dec 0x%02x ok=%s",
                          valore, w, d, ok)
                fail += 1
        if fail == 0:
            log.info("Self-test OK: encode/decode parity SW perfettamente simmetrici")
        else:
            log.error("Self-test FALLITO (%d errori) -- ricontrolla la logica!", fail)
            return 1
        return 0

    # --- Loop seriale --------------------------------------------------
    uart = Uart8n1SwEvenParity(
        port_path=args.port,
        baudrate=args.baud,
        timeout_s=args.timeout,
        debug=args.debug,
    )
    try:
        uart.open()
        log.info("Attendo frame RV22 su %s (Ctrl+C per fermarmi) ...", args.port)
        n = rv22_parse_loop(uart, exit_after_n_frames=args.max_frames)
        log.info("Fine. Frame ricevuti = %d", n)
        return 0
    except serial.SerialException as e:
        log.error("Errore apertura / uso seriale: %s", e)
        return 3
    finally:
        uart.close()


if __name__ == "__main__":
    sys.exit(main())
