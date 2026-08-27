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

1. Il problema in una riga
2. Quando succede
3. Perché succede — cause tecniche
4. Come diagnosticarlo
5. La soluzione: 8N1 HW + parità SW
6. Esempi pratici
7. Differenze vs approccio "classico" 7E1 HW
8. Checklist finale
9. Autore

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

## 8. Checklist finale

Quando ti trovi davanti a una periferica 7E1 che "non parla" su ARM:

- [ ] **Su x86, stesso cavo, stesso adattatore RS232, la periferica parla e
       arrivano byte.** (Se no: problema hardware, non è questo bug.)
- [ ] **La porta in 8N1 raw sul target ARM vede byte (cat | xxd).**
       (Se no: problema fisico / DTR / alimentazione.)
- [ ] **Il SoC è SAMA5 / at91 / ARMv7.** (Se è x86 o i.MX6 probabilmente puoi
       usare 7E1 vero.)
- [ ] ✅ **Applica la soluzione 8N1 HW + parity SW.** Funziona.

---

## Autore

Progetto creato da **Cosimo Lattanzio (CLattanzio75)** — SCAI Solution Group
Spa. Rilasciato a scopo didattico / di riferimento sotto licenza MIT.

(Contenuto completo e file sorgente negli altri file del repository.)
