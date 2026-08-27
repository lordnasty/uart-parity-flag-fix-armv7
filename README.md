# UART Parity Flag Fix — ARMv7 / Microchip SAMA5 (Atmel)

> **Caso studio reale:** quando la UART hardware di un SoC embedded **non supporta
> correttamente la modalità `7E1`** (7 bit di dato + parità EVEN + 1 stop) in modo
> nativo, e bisogna ricorrere a una **emulazione software della parità** aprendo
> la porta a `8N1` e trattando l'ottavo bit come flag di parità.

Questo repository documenta il problema, ne spiega la causa a livello di
driver/termios e fornisce **due implementazioni di riferimento funzionanti**
(Python e Rust) estratte da un caso d'uso vero (sonda Geiger RV22 su stazione
RadLog XR33 con Microchip SAMA5 ARMv7).

---

## Sommario

1. [Il problema in una riga](#1-il-problema-in-una-riga)
2. [Quando succede](#2-quando-succede)
3. [Perché succede — cause tecniche](#3-perché-succede--cause-tecniche)
4. [Come diagnosticarlo](#4-come-diagnosticarlo)
5. [La soluzione: 8N1 HW + parità SW](#5-la-soluzione-8n1-hw--parit%C3%A0-sw)
6. [Esempi pratici](#6-esempi-pratici)
7. [Differenze vs approccio "classico" 7E1 HW](#7-differenze-vs-approccio-classico-7e1-hw)
8. [Checklist finale](#8-checklist-finale)

---

## 1. Il problema in una riga

> Su architetture **ARMv7** (in particolare il SoC **Microchip SAMA5 / at91**),
> aprire una porta seriale con impostazioni POSIX `7E1` (7 data bit + Even
> Parity) **potrebbe sembrare riuscire** (`tcsetattr` OK, `open()` OK) ma in
> pratica **non arriva nemmeno un byte** al programma, anche se il dispositivo
> sul cavo trasmette correttamente.

La stessa identica periferica, lo stesso cavo, lo stesso programma C/Python/Rust
**funzionano perfettamente su x86_64** ma **danno 0 byte letti** sulla SAMA5.

---

## 2. Quando succede

Il bug si manifesta quando **tutte** queste condizioni sono vere insieme:

| Condizione | Esempio reale |
|---|---|
| Architettura CPU | **ARMv7l** (armv7-unknown-linux-musleabihf / gnueabihf) |
| SoC / UART | **Microchip SAMA5** (driver `atmel_serial` / `at91-usart`) |
| Distro / kernel | Yocto scarthgap, kernel 6.18.x-linux4microchip |
| Modalità seriale richiesta | `7E1` (7 data, Even parity, 1 stop) — tipica di vecchi dispositivi industriali (sonde Geiger, RTU, moduli radio) |
| Tool seriale | Qualsiasi: `termios` da C, Python `pyserial`, Rust `serialport-rs` |

### Dispositivi tipici che usano 7E1

- Sonda radiamminometrica **RV22 / XR33** (Vigilfuoco)
- Moduli radio **ST51 / XR33** in alcune configurazioni
- Dispositivi Modbus RTU vecchi
- Terminali e stampanti industriali anni '90 / '00

---

## 3. Perché succede — cause tecniche

### 3.1 Breve richiamo: 7E1 a livello di frame RS-232

Un frame 7E1 è composto da **9 bit** sul cavo:

```
  1 Start bit (LOW)
+ 7 Data bit  (LSB first)
+ 1 Parity EVEN (il valore di questo bit è tale che il numero totale di '1'
|                nei 7 data + 1 parity risulti PARI)
+ 1 Stop bit  (HIGH)
= 10 bit totali sul wire (start+7+parity+stop)
```

Esempio: vogliamo spedire il byte logico **`%` = `0x25` = `0b010_0101`**
(7 bit):

```
Data bits:   0  1  0  0  1  0  1   (LSB first: 1 0 1 0 0 1 0)
Numero di 1: 1+0+1+0+0+1+0 = 3 (DISPARI)
Parity EVEN: bit di parità = 1 → così 3 + 1 = 4 (PARI)
Sul cavo (MSB del byte "wire"):  1_0100101  = 0xA5
```

### 3.2 Il ruolo del flag `ISTRIP` in termios (C POSIX)

Nel codice C originale funzionante su x86 (vedere `xr104/seriale.c`) c'è una
riga **fondamentale** che spesso le librerie high-level (pyserial, serialport-rs)
**non impostano di default**:

```c
tms.c_iflag = 0;
tms.c_iflag |= (INPCK | ISTRIP);   // <-- CRITICO!
```

Dove:

- `INPCK`  = abilita il **controllo della parità** in input (scarta i byte con
  parity error, o marca la struttura se c'è `PARMRK`).
- `ISTRIP` = **"taglia" l'ottavo bit** di ogni byte ricevuto, restituendo
  sempre `byte & 0x7F` prima di consegnarlo al processo.

### 3.3 Perché su SAMA5 non funziona il 7E1 nativo

Il driver `atmel_serial` / UART USART del SAMA5 ha **due limiti combinati** che
su x86 (driver 8250/16550 classico) non esistono:

1. **Il blocco CSIZE=7 + PARENB non è gestito in modo pulito in alcuni
   revisioni siliconiche / configurazioni del device-tree.** Il `tcsetattr`
   restituisce 0, quindi non hai errori, ma l'hardware FIFO non estrae
   correttamente i 7 bit dal frame e nessun byte arriva in lettura.

2. **`ISTRIP` non viene onorato quando `CS7` è selezionato,** perché il
   driver stesso dovrebbe già restituire byte a 7 bit. Se CS7 non funziona
   bene, non hai la "seconda chance" di `ISTRIP`.

Risultato: **0 byte letti, nessun errore, nessun framing error su `strace`**.
La seriale sembra "aperta" ma è completamente muta.

---

## 4. Come diagnosticarlo

### Checklist diagnostica (10 minuti)

Esegui questi test **nello stesso identico ordine** sul target ARM.

#### Step 1 — Verifica che il dispositivo fisico trasmetta (hardware OK)

Collega la periferica a un PC x86 (stesso cavo, stesso adattatore RS232-USB) e
verifica che arrivino byte. Se non arrivano neanche su x86, il problema NON è
questo bug: è la periferica spenta / cavo rotto.

#### Step 2 — Apri la porta in modalità "stupida" 8N1 e ascolta il raw

```bash
# Su ARM target:
stty -F /dev/ttyS0 300 cs8 -cstopb -parenb raw -echo -icanon min 0 time 10
timeout 10 cat /dev/ttyS0 | xxd | head -n 50
```

- **Se vedi byte esadecimali (es. `a5 31 38 ...`) → bingo.** La periferica
  parla ma la modalità 7E1 non riesce a decodificare. L'ottavo bit è lì, è
  vivo. Procedi alla soluzione §5.
- **Se non vedi nulla neanche in 8N1 raw → NON è questo bug.** È un problema
  fisico (cavo, alimentazione, DTR/RTS, sonda spenta).

#### Step 3 — Controlla driver + chip

```bash
uname -a
cat /sys/class/tty/ttyS0/device/modalias     # dovresti vedere "soc:atmel_usart" o simile
dmesg | grep -i "uart\|serial\|at91\|sama5"
```

Se l'output riporta `atmel_serial` o `at91-usart` o `sama5` + ARMv7 → **sei
nel caso bersaglio** di questo repository.

#### Step 4 — Prova il codice C "di riferimento" con `INPCK|ISTRIP`

Se compili ed esegui un programma C che imposta esplicitamente `ISTRIP` e
apre `CS7 | PARENB | ~PARODD` e **continua a darti 0 byte**, allora il bug
del driver è confermato al 100%: il 7E1 proprio non va su quella UART. Passa
alla soluzione §5.

---

## 5. La soluzione: 8N1 HW + parità SW

### Principio

**Smettiamo di chiedere all'hardware di fare 7E1, e facciamo noi in software.**

| | IMPOSTAZIONE FISICA | IMPOSTAZIONE LOGICA (SW) |
|---|---|---|
| **Dimensione byte** | `CS8` (8 bit) | Tronchiamo a 7 bit: `d = raw & 0x7F` |
| **Parità** | `-parenb` (NESSUNA parità HW) | Calcoliamo / verifichiamo la parità EVEN in SW sul MSB |
| **Stop bit** | `-cstopb` (1 bit) | invariato |
| **Controllo flusso** | `-crtscts -ixoff -ixon` | invariato |

### 5.1 Decodifica (RX — lato ascolto)

Ogni byte ricevuto in 8N1 ha l'ottavo bit = parity EVEN. Esempio:

```
  raw byte letto da seriale:  0xA5  =  1 0 1 0 0 1 0 1
                                                          │
              bit più significativo (MSB) ───────────────┘
                              = parity EVEN

  Dato logico = raw & 0x7F  →  0x25 = '%' (corretto!)

  Opzionale: possiamo anche verificare che la parità sia corretta:
    ones = popcount(raw & 0x7F)  → 3
    parity_bit = (raw >> 7) & 1  → 1
    ones + parity_bit = 4 → PARI ✓  (se DISPARI avremo parity error)
```

### 5.2 Codifica (TX — lato invio)

Se dobbiamo spedire comandi (raro per RV22, ma necessario per altri
dispositivi 7E1 come ST51 con comandi `@` o ENQ), calcoliamo noi il bit di
parità:

```
  Dato logico: '%' = 0x25 = 0b010_0101
  ones count   = popcount(0x25) = 3 (DISPARI)
  parity EVEN  = 1 (per renderlo PARI)
  wire byte    = 0x25 | (parity << 7) = 0xA5
  Spediamo 0xA5 in 8N1: il dispositivo remoto (che fa 7E1 HW) lo riceve
  come '%' con parità corretta.
```

### 5.3 Vantaggi di questo approccio

| | 7E1 HW nativo (non funzionante su SAMA5) | 8N1 + sw parity ✅ |
|---|---|---|
| Compatibilità SAMA5 | ❌ **0 byte** | ✅ 100% funzionante |
| Compatibilità x86 | ✅ | ✅ (lo SW non cambia) |
| `ISTRIP`/`INPCK` | indispensabili | non servono più |
| Controllo parity error | solo flag `PARMRK` | possiamo loggarlo in modo dettagliato |
| Overhead CPU | zero (HW) | trascurabile (~1 `popcount` per byte) |
| Fedeltà dati | byte-for-byte | **byte-for-byte identico** al layer superiore |

---

## 6. Esempi pratici

Questo repository contiene **due esempi eseguibili e pronti per essere
adattati** al vostro dispositivo 7E1:

### 6.1 Esempio Python (`python_example/esempio_rv22_8n1_sw_parity.py`)

- Usa `pyserial` (dipendenza: `pip install pyserial`)
- Riproduce l'approccio dello script `geiger.py` originale
- Include funzioni helper `sw_decode_even_parity` e `sw_encode_even_parity`
- Parser minimo per frame RV22: `% exp m1 m2 m3 tip all CR`

**Esecuzione:**
```bash
pip install pyserial
cd python_example
python esempio_rv22_8n1_sw_parity.py --port /dev/ttyS0 --baud 300
```

### 6.2 Esempio Rust (`rust_example/`)

- Progetto Cargo standalone, dipendenza da `serialport` 4.x
- Cross-compilabile per `armv7-unknown-linux-musleabihf` con `cargo-zigbuild`
- Stessa identica logica di parity SW dell'esempio Python
- Struttura `SerialChannel` con `getc()`, `try_getc()`, `putc()`, `puts()`

**Build (locale x86):**
```bash
cd rust_example
cargo build --release
```

**Cross-compile per ARMv7 SAMA5 (musl statico, consigliato per Yocto):**
```bash
cargo install cargo-zigbuild   # se non lo hai
rustup target add armv7-unknown-linux-musleabihf
cargo zigbuild --release --target armv7-unknown-linux-musleabihf
```

Binario risultante (100% statico, non dipende da glibc):
`rust_example/target/armv7-unknown-linux-musleabihf/release/uart_parity_fix_example`

**Esecuzione sul target:**
```bash
scp rust_example/target/armv7-unknown-linux-musleabihf/release/uart_parity_fix_example root@192.168.210.42:/tmp/
ssh root@192.168.210.42  "/tmp/uart_parity_fix_example --port /dev/ttyS0 --baud 300"
```

### 6.3 File di esempio configurazione

- `config.example.yml` — struttura YAML di configurazione
  compatibile con il flag `compat_8n1_sw_parity: true`

---

## 7. Differenze vs approccio "classico" 7E1 HW

| Concetto | 7E1 HW "puro" | 8N1 + sw parity (la nostra patch) |
|---|---|---|
| `termios` `c_cflag` | `CS7 \| PARENB \| CLOCAL \| CREAD` | `CS8 \| CLOCAL \| CREAD` (NESSUN `PARENB`) |
| `termios` `c_iflag` | **deve** avere `INPCK \| ISTRIP` | **opzionale** (non serve, noi facciamo lo strip in SW) |
| Byte da `read(…)` | sempre `0x00..0x7F` (ISTRIP o CS7) | `0x00..0xFF` (MSB = parity) |
| Parity error check | tramite `PARMRK` + ioctl (complicato) | banale: `(popcount(raw & 0x7F) + raw>>7) % 2 != 0` |
| Prestazioni | Massime | ~0,01% di overhead CPU (non misurabile su 300 baud 😄) |
| Portabilità | dipendente dal driver UART | **indipendente** — funziona ovunque funzioni 8N1 |

---

## 8. Checklist finale

Quando ti trovi davanti a una periferica 7E1 che "non parla" su ARM:

- [ ] **Su x86, stesso cavo, stesso adattatore RS232, la periferica parla e
       arrivano byte.** (Se no: problema hardware, non è questo bug.)
- [ ] **La porta in 8N1 raw sul target ARM vede byte (cat \| xxd).**
       (Se no: problema fisico / DTR / alimentazione.)
- [ ] **Il SoC è SAMA5 / at91 / ARMv7.** (Se è x86 o i.MX6 probabilmente puoi
       usare 7E1 vero.)
- [ ] **Hai provato il programma C con `INPCK\|ISTRIP\|CS7\|PARENB` e ricevi
       comunque 0 byte.** (Conferma il bug driver.)
- [ ] ✅ **Applica la soluzione 8N1 HW + parity SW.** Funziona.

---

## Riferimenti / fonti

- POSIX `termios` — IEEE Std 1003.1-2017
- Microchip SAMA5D3 Series Datasheet — USART section
- `xr104/seriale.c`, `rv22.c` — codice C originale stazione RadLog XR33
- geiger.py / geiger_rs — reimplementazioni di riferimento

---

## Autore

Progetto creato da **Cosimo Lattanzio (CLattanzio75)** — SCAI Solution Group
Spa. Rilasciato a scopo didattico / di riferimento sotto licenza MIT (vedi
`LICENSE`).
