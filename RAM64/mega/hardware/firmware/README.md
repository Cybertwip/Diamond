# RAM64/6 · Arduino Mega 2560 · 16 MHz

[English wiring and checkout](../../docs/wiring.pdf) · [Cableado y prueba en español](../../docs/wiring-es.pdf) · [A0–A15](../kicad/pinout.csv)

Upload [RAM64.ino](RAM64/RAM64.ino) to a bare Mega 2560 over USB. Use **Mega 2560 → Upload** in the app or open the sketch in Arduino IDE. Unplug USB before wiring. Use 4–16 consecutive pins from A0. Each pin needs 1 kΩ or two 470 Ω resistors in series, then a 0.47 µF or 1 µF nonpolar film capacitor to GND. Select the wired count before connecting. Use discharged capacitors rated for 25 V or 50 V. Never apply 50 V. Upload RAM64/6 for cyclic scans and 750 kHz charging.

Carga [RAM64.ino](RAM64/RAM64.ino) en la Mega 2560 sin componentes conectados, por USB. Usa **Mega 2560 → Subir** o abre el programa en Arduino IDE. Retira el USB antes de cablear. Usa de 4 a 16 pines consecutivos desde A0. Cada pin necesita 1 kΩ o dos resistencias de 470 Ω en serie y un capacitor de película de 0,47 µF o 1 µF sin polaridad hacia GND. Usa capacitores descargados de 25 V o 50 V. Nunca apliques 50 V. Instala RAM64/6 para la lectura cíclica y la carga a 750 kHz.

## Serial protocol

Use 115200 baud, 8N1, ASCII, LF or CRLF, one command at a time. Close the panel before opening a serial monitor. Opening the port can reset the Mega. On reset all cell pins start as inputs with refresh disabled. The panel verifies the exact identity before requesting initialization. Upgrade older sketches with **Upload**. The examples below use the default 61-count spacing.

| Request | Reply and operation |
| --- | --- |
| `HELLO` | `RAM64/6 MEGA2560 RC16`. Identifies the sketch without driving any pins. RC16 is the maximum bank size. |
| `INIT 61 4` | Sets the voltage step (14–922 ADC counts) and count (4–16 cells). Zeros A0–A3, enables refresh and returns an ADC frame. When shrinking the bank, the sketch discharges the retired pins once. |
| `INIT 61` | Omitting the count selects all 16 cells. Equivalent to `INIT 61 16`. The next two examples use this setting. |
| `WRITE 0 486F6C61206D756E` | Writes eight bytes from address 0. The first byte 48 gives A0 = 8 and A1 = 4. Returns an ADC frame. |
| `WRITE 7 AB` | Writes just the last byte. Use uppercase hex pairs for up to 8 bytes at a time. Addresses start at 0 and must fit the configured capacity. |
| `INIT 14 16` | Experimental maximum of 12 bytes, using 64 levels at codes 51 through 933. The read margin is ±6 counts. |
| `WRITE 10 ABCD` | With the preceding setting, writes AB and CD to the final two byte addresses, 10 and 11 in decimal. |
| `TAIL 0F` | For a bank with four remaining bits, e.g. `INIT 20 4`, sets those bits to 1. The high padding bits must be zero. Returns an ADC frame. |
| `SCAN 42` | Streams addressed blocks with scan ID 42. The panel uses this for memory reads on RAM64/6. |
| `READ` | Returns `ADC`, the active step and one fresh decimal reading per pin in order from A0, then the pulse counter. |
| `OFF` | Stops refresh, discharges each active cell sequentially through its resistor, releases the pins and returns `OK`. |

**SCAN** accepts an unsigned decimal ID from 0 to 65535. The host advances the ID for each request and wraps at 65536. For a five-cell bank with step 14, one possible response is

```text
BLOCK 42 14 A0 411 520
BLOCK 42 14 A2 632 744
BLOCK 42 14 A4 856
END 42 P36
```

Each block gives the request ID, ADC step, starting pin and one or two readings in eighths of an ADC count. The first reading is 411 / 8 = 51.375. The physical starting bit is the pin index times the active bits per cell. The final pin can be alone. The host checks the ID, step, next expected address, exact width, read windows and final END before publishing the bank. A missing or rejected block invalidates the scan. A fault can produce an ERR line after earlier blocks, with no END.

On each of eight visits per pin, the controller discards one conversion after switching channels and accumulates eight conversions. The two pins alternate. All 64 samples for each pin must fit the first sample's level window. Divide the sum by eight with rounding for the transmitted value. The Mega refreshes the bank after each completed block to limit drift. Samples are sequential. The device retains no copy of the payload after the scan. RAM64/5 and earlier use READ instead. [Block diagram](../../docs/wiring-6.png)

**Lectura por bloques.** `SCAN 42` identifica la lectura con el número 42. Cada bloque indica ese número, el paso, el primer pin y una o dos medias en octavos de cuenta ADC. La placa refresca la memoria tras cada bloque. El panel comprueba la secuencia completa antes de mostrarla. `END 42 P36` cierra la lectura e indica 36 pulsos de carga desde la inicialización. [Diagrama](../../docs/wiring-es-6.png)

RAM64/5 and RAM64/6 append `P<number>` to each ADC frame. For example, `ADC 14 51 65 79 93 P36` reports four readings and 36 pull-up pulses across the bank. The unsigned 32-bit pulse counter resets on a valid INIT and wraps after 2³² pulses. A rejection leaves the old configuration intact. RAM64/2 through RAM64/4 omit this field.

**Fine charging.** During INIT, WRITE and TAIL, a small positive error near a target can trigger one burst per cell. Each group of three pulses enables the pull-up for 11, 11 and 10 CPU clocks, with high-impedance gaps of 10, 11 and 11 clocks. Up to 16 groups run atomically, about 64 µs at 16 MHz. The loop uses the selected pin's PORT bit with its direction set to input. It releases the pin before ADC sampling. It rechecks the ADC after the burst even if the change is smaller than one count. Autonomous refresh and verification corrections use the faster ordinary drive path to limit drift on other cells. See the [timing diagram](../../docs/wiring-5.png).

**Carga fina.** RAM64/5 y RAM64/6 añaden `P<número>` al final de cada respuesta ADC. El contador se reinicia al inicializar la memoria. Una ráfaga puede añadir carga al acercarse al objetivo. El pin se queda en alta impedancia entre pulsos y antes de medir con el ADC. El refresco se realiza sin ráfagas. [Diagrama de tiempos](../../docs/wiring-es-5.png).

Targets start at code 51, advance by the selected step and never exceed 973. The default 61-count step uses codes 51 through 966. The panel checks the step and exact reading count in each frame. Multiply [bits per cell](../../README.md#voltage-step-and-total-ram) by the selected count. `WRITE` addresses complete bytes. `TAIL` addresses any remaining bits. Both preserve neighboring bits by reading shared cells first. Invalid step or count returns `ERR STEP` without changing the active configuration. An invalid byte or tail write returns `ERR WRITE`.

The desktop panel compresses and decompresses [zRAM](../../README.md#zram-compressed-memory) using these physical transfers. The sketch always refreshes actual measured levels. The panel accepts RAM64/5 with single-frame ADC data, RAM64/4 at all supported spacings without the pulse counter, and RAM64/3 at spacings of 20 counts or more. RAM64/2 also requires all 16 cells. It rejects unsupported settings before sending INIT.

The firmware drives one pin at a time through its series resistance. It switches to high impedance, discards the first conversion and takes the median of the next three. It allows 24 correction attempts to settle within `min(7, floor(step/6))` counts. After a pulse crosses the target, the pulse calculation uses a 380 µs scale in place of 900 µs for the remaining corrections on that write.

Before acknowledging `INIT`, `WRITE` or `TAIL`, the firmware measures the bank again. Each written cell must be within its requested level's read window with at least two counts to spare. The firmware can correct those cells twice and scans the entire bank again after each pass. The returned ADC frame contains the final measurements. The requested levels are local to that command. Later reads and refreshes use only the measured charge. Refresh starts when the command loop is free after a gap of 5 ms at 14–29 counts per step or 20 ms at wider spacings.

For experimental spacings below 20 counts, the sketch also checks for a refresh after 12 ms between cell writes. It refreshes only pins outside that write. The first verification scan uses the tighter settling tolerance. For correction pulses up to 12 µs the AVR sets the selected direction bit directly and restores it before measuring. This avoids the minimum pulse duration imposed by pinMode on fast branches. Try 61 counts first, then 29 and finally 14. Run **Test cells** after each change. A pass at one spacing does not validate a narrower one.

An unstable cell stops refresh and latches a fault until initialization. For example, `ERR A2 WRITE 87 51` means the last ADC reading was 87 and the write failed to settle at 51. `ERR A2 READ 0 51` means the reading exceeded the allowed distance of `min(24, floor((step-1)/2))` counts from the nearest level. Older sketches report only `ERR A2`. `ERR INIT` means the bank is inactive.

At a step of 20, `ERR A1 READ 361 371` means the voltage is exactly halfway between 351 and 371. The last field is the rounded center. The previous value is unknown. Try 29 counts to keep five bits per capacitor with a wider read window.

Con `INIT 61 4` la placa fija el paso en 61 cuentas, pone a cero A0–A3 y activa el refresco. Se admiten pasos de 14 a 922 cuentas y de 4 a 16 celdas. Los pasos menores de 20 son experimentales. Con `INIT 14 16` hay 12 bytes en las direcciones 0–11. Prueba las celdas con 61, 29 y 14 cuentas en ese orden. Sin cantidad, `INIT 61` usa las 16. `READ` devuelve el paso y una lectura por pin activo desde A0. `TAIL` escribe los bits restantes después de los bytes completos. El panel comprime y descomprime zRAM. `ERR A<n>` indica una celda inestable y detiene el refresco. Desconecta el USB, revisa esa rama y repite la prueba. `OFF` descarga las celdas activas y deja los pines como entradas. Un error de un nivel completo puede pasar inadvertido. La memoria es experimental y volátil.
