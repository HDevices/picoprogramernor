# Firmware C del lector NOR

Firmware para Raspberry Pi Pico (RP2040) y Pico 2 (RP2350) que sustituye al
puente MicroPython. Expone por USB serie un protocolo de texto para pruebas de
pines y lectura de la NOR.

## Requisitos en Arch Linux

```bash
sudo pacman -S --needed base-devel git cmake ninja arm-none-eabi-gcc arm-none-eabi-newlib
```

`picotool` es opcional; el SDK genera el `.uf2` con `elf2uf2`.

```bash
git clone https://github.com/raspberrypi/pico-sdk.git "$HOME/pico-sdk" --recurse-submodules
export PICO_SDK_PATH="$HOME/pico-sdk"
```

Añade el `export` a tu `~/.zshrc` o `~/.bashrc` si no quieres repetirlo.

## Compilar

```bash
cd firmware
./build.sh
```

Para otra placa:

```bash
PICO_BOARD=pico_w ./build.sh
PICO_BOARD=pico2 ./build.sh
PICO_BOARD=pico2_w ./build.sh
```

El resultado es `firmware/build/nor_reader.uf2`.

## Flashear

1. Desconecta la alimentación del montaje.
2. Mantén pulsado **BOOTSEL** mientras conectas la Pico por USB.
3. Aparecerá una unidad `RPI-RP2` (o `RP2350` en Pico 2).
4. Copia `nor_reader.uf2` a esa unidad, o usa la pestaña **Firmware** de la app.
5. La Pico se reinicia y aparece como puerto serie (`/dev/ttyACM0`).

## Protocolo

Comandos de texto terminados en `\n`. Respuestas `OK ...` o `ERR ...`.
Para `DUMP`, después de la cabecera `OK DUMP <n>` se envían `n` bytes binarios
y al final una línea `OK CRC <crc32>`.

| Comando | Respuesta | Descripción |
|---|---|---|
| `PING` | `OK PONG 3.7` | Comprueba que el firmware está vivo. |
| `STATUS` | `OK STATUS version=... mode=TEST\|READ pulse=... ...` | Estado del modo, pulso y pines. |
| `MODE TEST\|READ` | `OK MODE TEST\|READ` | Cambia de modo y coloca primero el bus en estado seguro. |
| `SETPIN <gpio> <in\|out> [0\|1]` | `OK PIN <gpio> <modo> <valor>` | Prueba de pines; solo en modo TEST y con la NOR desconectada. |
| `READPIN <gpio>` | `OK PIN <gpio> <modo> <valor>` | Lee un GPIO; solo en modo TEST. |
| `SETADDR <hex>` | `OK ADDR <hex>` | Carga los 24 bits en los 74HC595; solo en modo TEST. |
| `PULSE <base_hex> <mask_hex> <semiperiodo_us>` | `OK PULSE RUNNING ...` | Alterna por temporizador las salidas indicadas por la máscara; solo en modo TEST. Semiperiodo: 1000–10000000 µs. |
| `STOPPULSE` | `OK PULSE STOPPED\|IDLE` | Detiene la oscilación y restaura la dirección base. |
| `READ <hex>` | `OK DATA <byte>` | Lee un byte de la NOR; solo en modo READ. |
| `ID` | `OK ID <fabricante> <dispositivo>` | Secuencia Autoselect AMD; solo en modo READ. |
| `PROBE` | `OK PROBE float_down=.. float_up=.. read=.. selected_up=..` | Diagnóstico de DQ: distingue un bus flotante de una NOR que sí conduce; solo en modo READ. |
| `DUMP <inicio_hex> <longitud>` | `OK DUMP <n>` + datos + `OK CRC <crc32>` | Volcado binario con CRC32; solo en modo READ. |
| `SAFE` | `OK SAFE` | CE/OE/WE/RESET altos, BYTE bajo, DQ entradas. |
| `BOOTSEL` | `OK BOOTSEL` | Reinicia la Pico en el cargador UF2 (`reset_usb_boot`). |
| `HELP` | `OK HELP ...` | Lista los comandos disponibles. |

### Ejemplo con `minicom` o `picocom`

```
PING
STATUS
MODE TEST
PULSE 000000 000001 500000
STOPPULSE
PULSE 000000 FFFFFF 500000
STOPPULSE
MODE READ
ID
READ 000000
SAFE
```

## Notas de seguridad

- Este firmware **no implementa borrado ni programación de la NOR**. En modo
  READ solo consulta memoria y ejecuta la secuencia Autoselect; en modo TEST
  genera señales de diagnóstico para GPIO y 74HC595.
- Los comandos `SETPIN`, `READPIN` y `SETADDR` solo se aceptan en modo TEST.
  `SETPIN` puede poner DQ como salidas; usa `MODE TEST` únicamente con la NOR
  apagada y desconectada de todas las señales. La app solicita confirmación,
  pero el firmware no detecta físicamente el cableado.
- `PULSE` solo oscila las salidas de dirección mediante el temporizador de la
  Pico y solo se acepta en modo TEST. Usa la NOR desconectada; `STOPPULSE`,
  `SAFE` y los cambios de modo detienen el temporizador.
  La máscara `000001` conmuta solo A-1; `800000` conmuta solo A22; `FFFFFF`
  conmuta A-1…A22 en el mismo latch. La frecuencia es `1 / (2 × semiperiodo)`.
- `MODE READ` aplica el estado seguro y bloquea los comandos de prueba.
  `READ`, `ID` y `DUMP` solo se aceptan en modo READ.
- `ID` prueba las variantes comunes de Autoselect compatibles con AMD en modo
  byte (`BYTE#=LOW`): `0x0AAA/0x0555/0x0AAA` y `0x555/0x2AA/0x555`, leyendo
  el dispositivo en `0x0001` o `0x0002`. Selecciona `C2` como fabricante y
  devuelve el primer resultado C2 encontrado. En un MX29GL128F debe devolver
  `C2 7E`.
- `PROBE` no escribe en la NOR. Primero lee DQ con pull-down y pull-up
  internos (chip sin seleccionar) y después repite la lectura con pull-up
  mientras CE# y OE# están bajos. Si `selected_up` sigue siendo `00`, la NOR
  está conduciendo el bus; si sube a `FF`, DQ queda flotante y conviene revisar
  VCC/VCCQ, GND, CE# y OE#.
- `SAFE` deja el bus en alta impedancia y los controles inactivos.
- Verifica la hoja de datos de la variante exacta antes de conectar.
