# Lector NOR MX29GL128F con Raspberry Pi Pico

## Estado actual y historia del proyecto

Este proyecto nació como un intento real de recuperar y leer la memoria NOR de
una PlayStation 3 modificada por el usuario. La consola tenía originalmente un
problema en BT/Wi-Fi y ya no permitía actualizarse normalmente, por lo que el
objetivo era usar QCFW para sortear ese bloqueo sin depender de HEN.

Durante las primeras pruebas de montaje fue posible obtener una lectura parcial
del ID antes de que una mala conexión, soldadura o corta introdujera problemas
en el montaje. Una vez aparecieron cortocircuitos o conexiones inválidas, el
comportamiento posterior ya no permitió considerar la lectura como fiable.
También se observaron valores variables y respuestas inconsistentes, por lo que
no se puede afirmar sin una inspección eléctrica independiente que el circuito
dañara permanentemente la NOR MX29GL128F.

La memoria fue soldada nuevamente a la PS3 para comprobar su comportamiento.
El dump completo obtenido posteriormente fue reproducible, pero no superó
validaciones con PyPS3tools ni mostró las cabeceras PS3 esperadas en los
formatos normales o invertidos probados. Por tanto, el dump incluido o generado
durante las pruebas no debe considerarse una imagen válida para restaurar la
consola sin más análisis.

Este repositorio conserva el prototipo como un ejercicio de recuperación,
diagnóstico y aprendizaje. Los comandos de borrado y programación no están
implementados ni deben asumirse seguros por el estado actual del código.

### Autoría y colaboración

Casi todo el prototipo, el firmware C, la interfaz Tkinter, la documentación y
parte del diagnóstico fueron preparados o revisados con asistencia de
inteligencia artificial. El repositorio se publica para que un programador con
experiencia en NOR flash, electrónica o PS3 pueda revisar, corregir, simplificar
y aportar al proyecto.

Pull requests y revisiones externas son bienvenidas. Cualquier modificación
de cableado, secuencias de memoria o tratamiento de voltajes debe validarse
contra la hoja de datos exacta y con una prueba física controlada.

Guía inicial basada en [pinout nor pico.txt](./pinout%20nor%20pico.txt). El pinout es una propuesta de cableado, todavía no una conexión validada contra la hoja de datos ni una prueba sobre hardware.

## Objetivo y alcance

- El firmware principal es **C con el Pico SDK** (`firmware/`): pruebas de pines, direccionamiento, identificación y volcado por USB serie.
- La interfaz de escritorio (`pin_tester.py`) usa ese firmware para probar el montaje, leer la NOR y actualizar el UF2 sin MicroPython.
- Los scripts MicroPython (`main.py`, `pin_test_firmware.py`) quedan como referencia histórica y no son necesarios para el flujo actual.
- No implementar ni activar borrado, programación o comandos de escritura en esta etapa.

## Advertencias antes de conectar

1. Verificar cada número de pin y los requisitos eléctricos contra la hoja de datos exacta del MX29GL128F y el encapsulado instalado. No alimentar ni cablear la memoria basándose únicamente en este documento.
2. Según lo indicado para este montaje, se levantaron de la placa los dos pines de alimentación de la NOR (VCC y VCCQ). Confirmar con multímetro que ambos están aislados de las alimentaciones de la placa. Esto no aísla las líneas de señal: mantener la placa PS3 apagada y comprobar que las demás conexiones no interfieren ni reciben alimentación por las señales. Alimentar la NOR desde una fuente regulada de 3,3 V con GND común al Pico.
3. La Pico y la NOR deben compartir GND y trabajar a niveles compatibles de 3,3 V. No aplicar 5 V ni tensión VHV/ACC a GPIO, VCC o VCCQ.
4. GP0–GP7 deben permanecer como entradas de alta impedancia durante la lectura. No habilitar sus salidas mientras la NOR pueda estar conduciendo DQ.
5. Mantener WE# inactivo en HIGH. El texto fuente dice «Pull-up 10k a 3.3V + Trenzar con GND»; aclarar que «trenzar» describe el tendido físico y **no** conectar WE# eléctricamente a GND. Si no se puede confirmar, detener el montaje.
6. Usar desacoplo cerca de cada integrado y comprobar continuidad, orientación del TSOP-56 y ausencia de cortocircuitos antes de alimentar.

## Material descrito por el pinout

- Raspberry Pi Pico de 3,3 V.
- Tres registros de desplazamiento 74HC595 en cascada para las líneas de dirección.
- NOR Macronix MX29GL128F en TSOP-56.
- Resistencias pull-up de 10 kΩ y condensadores de desacoplo de 100 nF.
- Resistencia serie de 47–100 Ω en SHCP, según el documento fuente.

## Conexiones Pico ↔ NOR

Los números de «Pin Pico» son los números físicos de la placa Pico; «GP» identifica el GPIO.

### Bus de datos DQ0–DQ7

| GPIO Pico | Pin Pico | Señal NOR | Pin NOR | Uso |
|---|---:|---|---:|---|
| GP0 | 1 | DQ0 | 35 | Bit 0 |
| GP1 | 2 | DQ1 | 37 | Bit 1 |
| GP2 | 4 | DQ2 | 39 | Bit 2 |
| GP3 | 5 | DQ3 | 41 | Bit 3 |
| GP4 | 6 | DQ4 | 44 | Bit 4 |
| GP5 | 7 | DQ5 | 46 | Bit 5 |
| GP6 | 9 | DQ6 | 48 | Bit 6 |
| GP7 | 10 | DQ7 | 50 | Bit 7 |

DQ8–DQ14 (pines NOR 36, 38, 40, 42, 45, 47 y 49) quedan sin conectar según el documento fuente. BYTE# se fija a LOW para seleccionar el modo de 8 bits.

### Señales de control

| GPIO Pico | Pin Pico | Señal NOR | Pin NOR | Dirección/estado |
|---|---:|---|---:|---|
| GP10 | 14 | CE# | 32 | Salida, activo LOW; pull-up de 10 kΩ a 3,3 V |
| GP11 | 15 | OE# | 34 | Salida, activo LOW |
| GP12 | 16 | WE# | 13 | Salida, mantener HIGH; pull-up de 10 kΩ a 3,3 V |
| GP13 | 17 | RESET# | 14 | Salida, mantener HIGH; pull-up de 10 kΩ a 3,3 V |
| GP14 | 19 | BYTE# | 53 | Salida fija LOW para modo de 8 bits |
| GP15 | 20 | RY/BY# | 17 | Entrada open-drain; pull-up de 10 kΩ a 3,3 V |

RY/BY# indica ocupado en LOW y listo en HIGH, de acuerdo con el documento fuente. No es necesario para la secuencia mínima de lectura si la hoja de datos confirma los tiempos de acceso.

### Interfaz con los 74HC595

| GPIO Pico | Pin Pico | Señal | Conexión |
|---|---:|---|---|
| GP18 | 24 | SHCP / SRCLK | SHCP de los tres 74HC595; resistencia serie de 47–100 Ω propuesta |
| GP19 | 25 | DS / SER | DS del primer 74HC595 |
| GP20 | 26 | STCP / RCLK | STCP de los tres 74HC595 |

Cascada: Q7' (pin 9) del primer 74HC595 → DS (pin 14) del segundo; Q7' del segundo → DS del tercero.

En cada 74HC595: VCC (pin 16) a 3,3 V, GND (pin 8) a GND común, MR# (pin 10) a 3,3 V y OE# (pin 13) a GND. Colocar un condensador de 100 nF entre VCC y GND junto a cada integrado.

## Mapa de dirección

Los tres registros proporcionan 24 señales. El mapa fuente asigna las salidas Q0–Q7 de cada registro en orden ascendente:

| 74HC595 | Q0 | Q1 | Q2 | Q3 | Q4 | Q5 | Q6 | Q7 |
|---|---|---|---|---|---|---|---|---|
| Primero (byte bajo) | A-1 (NOR 51) | A0 (31) | A1 (26) | A2 (25) | A3 (24) | A4 (23) | A5 (22) | A6 (21) |
| Segundo (byte medio) | A7 (20) | A8 (10) | A9 (9) | A10 (8) | A11 (7) | A12 (6) | A13 (5) | A14 (4) |
| Tercero (byte alto) | A15 (3) | A16 (54) | A17 (19) | A18 (18) | A19 (11) | A20 (12) | A21 (15) | A22 (2) |

La secuencia de bytes indicada por el mapa es byte alto, byte medio y byte bajo al desplazar en cascada, de modo que el byte bajo quede en el registro más próximo a DS. Confirmar el orden de bits y bytes con una prueba de continuidad/medición antes de leer la memoria.

El mapa representa 24 líneas de dirección en modo de 8 bits. La capacidad y el rango exactos deben confirmarse en la hoja de datos de la variante instalada; no asumir que el número de líneas por sí solo valida el tamaño de dump.

## Alimentación y conexiones fijas de la NOR

| Señal | Pin NOR | Conexión descrita |
|---|---:|---|
| VCC | 43 | 3,3 V regulados; 100 nF a VSS |
| VCCQ | 29 | 3,3 V regulados; 100 nF a VSS |
| VSS | 33 y 52 | GND común con Pico y 74HC595 |
| WP#/ACC | 16 | Pull-up de 10 kΩ a 3,3 V; nunca aplicar VHV cerca del Pico |

Confirmar en la hoja de datos si se requieren condensadores adicionales, resistencia/pull-up en otras señales o condiciones específicas de encendido.

## Instalación del firmware C

El firmware está en [`firmware/`](./firmware/) y se compila con el Pico SDK. En Arch Linux:

```bash
sudo pacman -S --needed base-devel git cmake ninja arm-none-eabi-gcc arm-none-eabi-newlib
git clone https://github.com/raspberrypi/pico-sdk.git "$HOME/pico-sdk" --recurse-submodules
export PICO_SDK_PATH="$HOME/pico-sdk"
```

Añade el `export` a `~/.zshrc` o `~/.bashrc`. Después:

```bash
cd firmware
./build.sh
```

El resultado es `firmware/build/nor_reader.uf2`. Para otra placa usa `PICO_BOARD=pico_w`, `pico2` o `pico2_w`.

Para instalarlo, mantén pulsado **BOOTSEL** mientras conectas la Pico y copia el UF2 a la unidad `RPI-RP2`/`RP2350`. También puedes hacerlo desde la pestaña **Firmware** de la aplicación: compila, pulsa **Reiniciar en BOOTSEL** (con la Pico ya conectada por serie) o conecta en BOOTSEL manualmente, y pulsa **Instalar firmware**.

La Pico se reinicia y aparece como `/dev/ttyACM0` (o similar). El firmware expone un protocolo de texto documentado en [`firmware/README.md`](./firmware/README.md).

## Interfaz de escritorio

La aplicación [`pin_tester.py`](./pin_tester.py) es una ventana Tkinter con las secciones Conexión, Pines, Direcciones, Lector NOR, Firmware y Monitor.

### Arquitectura en una frase

El PC no toca la NOR directamente: la app envía comandos de texto por USB a la Pico, y el firmware C ejecuta esos comandos sobre los GPIO y los 74HC595. La app muestra el resultado y guarda los archivos.

### Dos modos separados

- **Leer NOR**: para cuando la memoria ya está cableada y alimentada. El firmware entra en modo lectura, aplica estado seguro y solo acepta `READ`, `ID` y `DUMP`.
- **Pruebas de pines**: para verificar GPIO y direcciones con la NOR apagada y desconectada. Solo este modo acepta `SETPIN`, `READPIN` y `SETADDR`.

La selección se hace en **Conexión → Modo de trabajo**. Si eliges **Leer NOR**, la app cambia el firmware a modo lectura automáticamente, abre **Lector NOR** y lanza la lectura del ID.

Debajo de la cabecera hay una **franja de estado siempre visible**:

- Gris: sin conexión; muestra el perfil elegido.
- Ámbar: **MODO PRUEBAS** · la NOR debe estar desconectada.
- Verde: **MODO LECTURA** · la NOR debe estar conectada y alimentada.

La franja cambia de color y de texto según el modo real que reporta el firmware, no solo según lo que se haya elegido en el formulario. El botón de la franja permite cambiar de modo o ir a Conexión. La página **Lector NOR** repite el mismo aviso para que no haya duda del estado activo. Volver a pruebas exige confirmar que la NOR está desconectada.

1. Instala Tkinter si no está disponible y la dependencia de Python:

   ```bash
   sudo pacman -S --needed python tk
   python -m pip install -r requirements.txt
   ```

2. Para leer la NOR: con todo apagado, conecta la memoria (3,3 V, GND común, BYTE# a LOW y el resto del pinout). Alimenta el circuito.
3. Ejecuta `python pin_tester.py`, elige el puerto de la Pico, selecciona **Leer NOR**, marca la confirmación y pulsa **Conectar y leer ID**. Debe aparecer `C2 7E` para un MX29GL128F.
4. Para probar pines: apaga todo, desconecta la NOR de **todas** las señales, selecciona **Pruebas de pines**, confirma y pulsa **Conectar en modo pruebas**.
5. En **Pines** puedes cambiar entrada/salida y alternar o leer el nivel. GP15 es solo entrada. En **Direcciones** puedes conmutar cada bit, aplicar patrones y ver un mapa visual de los tres 74HC595. Para observar pulsos periódicos usa **Oscilador para osciloscopio**: selecciona una salida o todas, configura la dirección base y el semiperiodo, y pulsa **Oscilar**. El temporizador de la Pico genera los cambios; USB solo inicia y detiene la prueba.
6. Para volver al otro modo, usa el botón de la barra superior. Volver a pruebas exige desconectar la NOR y confirmar la advertencia. Al desconectar la app, la confirmación se borra y hay que volver a marcarla.

### Prueba segura de los 74HC595 sin la NOR

Antes de conectar la memoria puedes usar la pestaña **Pines** y **Direcciones** con la NOR aislada, o el script heredado [`test_shift_registers.py`](./test_shift_registers.py) desde MicroPython. En ambos casos:

1. Apaga la alimentación antes de desconectar o conectar cables. Deja el Pico y los 74HC595 alimentados a 3,3 V con GND común.
2. Mantén CE#, OE#, WE# y RESET# en HIGH, BYTE# en LOW y DQ0–DQ7 como entradas. No pulses WE# ni envíes comandos a la NOR.
3. Mide respecto a GND: GP10–GP13 deben permanecer HIGH y GP14 LOW. Comprueba los patrones `000000`, `FFFFFF`, `555555` y `AAAAAA` en las salidas de dirección y después un bit cada vez.
4. Al terminar, aplica **Estado seguro**, apaga todo y solo entonces reconecta la NOR.

Con un osciloscopio, conecta la punta a la salida de dirección que quieres observar y la referencia a GND común. Para una sola línea, elige la salida; las demás quedan en la base. **Todas** conmuta las 24 salidas juntas en el flanco de latch. La aplicación muestra el nivel esperado para una dirección estática; introduce el voltaje medido, ajusta los límites LOW/HIGH según la alimentación y la hoja de datos del 74HC595, y pulsa **Comparar**. El historial conserva hasta 50 comparaciones con dirección, salida y resultado (correcto, diferente o indeterminado). La aplicación no controla ni captura el osciloscopio.

Esta prueba valida los niveles de control y las salidas de dirección, no confirma que la NOR funcione ni que la secuencia Autoselect sea correcta.

La aplicación y el firmware separan las operaciones en dos modos. **Leer NOR** restablece los pines a un estado seguro, bloquea los comandos de prueba y solo permite `READ`, `ID` y `DUMP`. **Pruebas de pines** permite configurar GPIO y direcciones y debe usarse solo con la NOR apagada y desconectada. La selección se hace antes de conectar y también puede cambiarse desde la barra superior. Esta separación es un interbloqueo de software; no detecta el cableado real.

## Referencia MicroPython (heredado)

[`main.py`](./main.py) y [`pin_test_firmware.py`](./pin_test_firmware.py) fueron el prototipo inicial. Se conservan para comparar la secuencia Autoselect y el cableado, pero el flujo actual no requiere MicroPython ni Thonny. Si los usas, recuerda que `pin_test_firmware.py` se guardaba como `main.py` en la Pico y ocupaba el mismo puerto serie.

## Lista de verificación previa a la primera prueba

- [ ] Obtener y revisar la hoja de datos de la variante exacta y el diagrama de pines del encapsulado.
- [ ] Confirmar que todas las tensiones son 3,3 V y que existe GND común.
- [ ] Confirmar cómo se aísla la NOR de la placa PS3 y que la placa no está alimentada.
- [ ] Resolver la nota ambigua de WE# y comprobar que WE# permanece HIGH.
- [ ] Verificar continuidad de A-1…A22, DQ0…DQ7, controles y cascada de los 74HC595.
- [ ] Probar primero con señales de control inactivas y sin permitir escrituras.
- [ ] Validar unas pocas lecturas repetidas antes de intentar una lectura completa.
