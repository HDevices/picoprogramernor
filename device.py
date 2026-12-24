"""Utilidades de dispositivo para el programador NOR.

Contiene la comunicacion serie con el firmware C, la deteccion de unidades
USB de la Raspberry Pi Pico y las rutinas de despliegue de firmware.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import urllib.request
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import serial
from serial.tools import list_ports

APP_VERSION = "3.8"
FIRMWARE_VERSION = "3.8"
BAUDRATE = 115200

UF2_MAGIC_START0 = 0x0A324655
UF2_MAGIC_START1 = 0x9E5D5157
UF2_MAGIC_END = 0x0AB16F30

BOARDS = {
    "Raspberry Pi Pico": "RPI_PICO",
    "Raspberry Pi Pico W": "RPI_PICO_W",
    "Raspberry Pi Pico 2": "RPI_PICO2",
    "Raspberry Pi Pico 2 W": "RPI_PICO2_W",
}

DOWNLOAD_URL = "https://micropython.org/download/{slug}/"
FIRMWARE_BASE = "https://micropython.org"
USER_AGENT = "NOR-Programmer/{}".format(APP_VERSION)


class DeviceError(RuntimeError):
    """Error controlado de comunicacion o despliegue."""


@dataclass(frozen=True)
class DriveInfo:
    path: Path
    label: str
    kind: str  # "bootsel" o "micropython"
    detail: str = ""

    @property
    def display(self) -> str:
        if self.detail:
            return "{} · {} ({})".format(self.label, self.detail, self.path)
        return "{} ({})".format(self.label, self.path)


# ---------------------------------------------------------------------------
# Deteccion de puertos y unidades
# ---------------------------------------------------------------------------


def list_serial_ports():
    """Devuelve la lista de puertos serie detectados por pyserial."""
    return list(list_ports.comports())


def _linux_mounts() -> list[Path]:
    mounts: list[Path] = []
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                parts = line.split()
                if len(parts) < 2:
                    continue
                device = parts[0]
                mountpoint = parts[1].replace("\\040", " ")
                if device.startswith("/dev/") and mountpoint != "/":
                    mounts.append(Path(mountpoint))
    except OSError:
        pass
    return mounts


def _candidate_mounts() -> list[Path]:
    if os.name == "nt":
        roots = []
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            candidate = Path("{}:\\".format(letter))
            try:
                if candidate.exists():
                    roots.append(candidate)
            except OSError:
                continue
        return roots

    if sys.platform == "darwin":
        volumes = Path("/Volumes")
        if not volumes.exists():
            return []
        return [item for item in volumes.iterdir() if item.is_dir()]

    mounts = _linux_mounts()
    for base in ("/media", "/run/media", "/mnt"):
        root = Path(base)
        if not root.exists():
            continue
        try:
            for child in root.iterdir():
                if not child.is_dir():
                    continue
                mounts.append(child)
                try:
                    for nested in child.iterdir():
                        if nested.is_dir():
                            mounts.append(nested)
                except OSError:
                    pass
        except OSError:
            pass

    unique: list[Path] = []
    seen = set()
    for mount in mounts:
        key = str(mount)
        if key not in seen:
            seen.add(key)
            unique.append(mount)
    return unique


def _display_label(path: Path) -> str:
    name = path.name.strip()
    if name:
        return name
    return path.drive or str(path)


def _read_first_line(path: Path) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.readline().strip()
    except OSError:
        return ""


def _read_uf2_model(path: Path) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.lower().startswith("model:"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return ""


def find_drives() -> list[DriveInfo]:
    """Busca unidades de arranque (BOOTSEL) y de MicroPython montadas."""
    drives: list[DriveInfo] = []
    seen = set()

    for mount in _candidate_mounts():
        try:
            if not mount.is_dir():
                continue
        except OSError:
            continue

        key = str(mount)
        if key in seen:
            continue

        uf2_info = mount / "INFO_UF2.TXT"
        boot_out = mount / "boot_out.txt"

        try:
            if uf2_info.exists():
                drives.append(
                    DriveInfo(
                        path=mount,
                        label=_display_label(mount),
                        kind="bootsel",
                        detail=_read_uf2_model(uf2_info),
                    )
                )
                seen.add(key)
                continue
        except OSError:
            pass

        try:
            if boot_out.exists():
                first_line = _read_first_line(boot_out)
                lower = first_line.lower()
                if "micropython" in lower or "circuitpython" in lower:
                    drives.append(
                        DriveInfo(
                            path=mount,
                            label=_display_label(mount),
                            kind="micropython",
                            detail=first_line,
                        )
                    )
                    seen.add(key)
        except OSError:
            pass

    drives.sort(key=lambda item: (item.kind != "bootsel", str(item.path)))
    return drives


# ---------------------------------------------------------------------------
# Despliegue de firmware
# ---------------------------------------------------------------------------


def validate_uf2(path) -> Path:
    """Comprueba la firma UF2 para evitar copiar archivos incorrectos."""
    source = Path(path)
    if source.suffix.lower() != ".uf2":
        raise DeviceError("El archivo seleccionado no tiene extension .uf2")

    try:
        with open(source, "rb") as handle:
            header = handle.read(512)
    except OSError as error:
        raise DeviceError("No se pudo leer {}: {}".format(source, error)) from error

    if len(header) < 512:
        raise DeviceError("El archivo UF2 esta incompleto o es demasiado pequeno.")

    start0, start1 = struct.unpack_from("<II", header, 0)
    end = struct.unpack_from("<I", header, 508)[0]
    if (start0, start1, end) != (UF2_MAGIC_START0, UF2_MAGIC_START1, UF2_MAGIC_END):
        raise DeviceError("El archivo no es un UF2 valido (firma incorrecta).")
    return source


def _copy_with_progress(
    source: Path,
    destination: Path,
    progress: Callable[[int, int], None] | None = None,
    chunk_size: int = 64 * 1024,
) -> int:
    total = source.stat().st_size
    written = 0
    with open(source, "rb") as reader, open(destination, "wb") as writer:
        while True:
            chunk = reader.read(chunk_size)
            if not chunk:
                break
            writer.write(chunk)
            written += len(chunk)
            if progress is not None:
                progress(written, total)
        writer.flush()
        try:
            os.fsync(writer.fileno())
        except OSError:
            pass
    return written


def install_uf2(
    uf2_path,
    drive: DriveInfo,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Copia un UF2 a la unidad BOOTSEL. El bootloader reinicia solo."""
    source = validate_uf2(uf2_path)
    if drive.kind != "bootsel":
        raise DeviceError("La unidad seleccionada no esta en modo BOOTSEL.")

    destination = drive.path / source.name
    total = source.stat().st_size
    written = 0

    try:
        with open(source, "rb") as reader, open(destination, "wb") as writer:
            while True:
                chunk = reader.read(64 * 1024)
                if not chunk:
                    break
                writer.write(chunk)
                written += len(chunk)
                if progress is not None:
                    progress(written, total)
            writer.flush()
            try:
                os.fsync(writer.fileno())
            except OSError:
                pass
    except OSError as error:
        # El bootloader puede desmontar la unidad justo al recibir el ultimo
        # bloque. Si ya se escribio todo, la instalacion es correcta.
        if written >= total:
            return destination
        raise DeviceError("No se pudo copiar el UF2: {}".format(error)) from error

    return destination


def install_bridge(
    source_path,
    drive: DriveInfo,
    filename: str = "main.py",
) -> Path:
    """Instala el firmware puente en la unidad MicroPython."""
    source = Path(source_path)
    if not source.is_file():
        raise DeviceError("No se encontro el firmware puente: {}".format(source))
    if drive.kind != "micropython":
        raise DeviceError("La unidad seleccionada no es una unidad MicroPython.")

    destination = drive.path / filename
    temporary = drive.path / (filename + ".tmp")

    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, destination)
        return destination
    except OSError as error:
        try:
            temporary.unlink()
        except OSError:
            pass
        try:
            shutil.copyfile(source, destination)
            return destination
        except OSError as fallback_error:
            raise DeviceError(
                "No se pudo escribir {}: {}".format(destination, fallback_error)
            ) from error


def verify_bridge(source_path, drive: DriveInfo, filename: str = "main.py") -> bool:
    """Comprueba que el main.py de la Pico coincide con el firmware local."""
    source = Path(source_path)
    destination = drive.path / filename
    try:
        return source.read_bytes() == destination.read_bytes()
    except OSError as error:
        raise DeviceError("No se pudo verificar la instalacion: {}".format(error)) from error


def latest_firmware_url(board_slug: str) -> tuple[str, str]:
    """Obtiene la URL del UF2 estable mas reciente para una placa."""
    page = DOWNLOAD_URL.format(slug=board_slug)
    request = urllib.request.Request(page, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            html = response.read().decode("utf-8", "replace")
    except Exception as error:
        raise DeviceError(
            "No se pudo consultar la pagina de MicroPython: {}".format(error)
        ) from error

    matches = re.findall(r'href="(/resources/firmware/[^"]+\.uf2)"', html)
    if not matches:
        raise DeviceError("No se encontro ningun firmware .uf2 para esa placa.")

    relative = matches[0]
    filename = relative.rsplit("/", 1)[-1]
    version = filename[:-4].rsplit("-", 1)[-1] if filename.endswith(".uf2") else filename
    return FIRMWARE_BASE + relative, version


def download_firmware(
    url: str,
    destination_dir=None,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Descarga un UF2 y devuelve su ruta local."""
    filename = url.rsplit("/", 1)[-1] or "firmware.uf2"
    target_dir = Path(destination_dir or (Path(tempfile.gettempdir()) / "nor_programmer_firmware"))
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / filename

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=90) as response, open(destination, "wb") as handle:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, total)
    except Exception as error:
        try:
            destination.unlink()
        except OSError:
            pass
        raise DeviceError("No se pudo descargar el firmware: {}".format(error)) from error

    return validate_uf2(destination)


# ---------------------------------------------------------------------------
# Comunicacion serie con el firmware puente
# ---------------------------------------------------------------------------


class SerialLink:
    """Enlace de texto por USB serie con bloqueo para uso desde varios hilos.

    Protocolo del firmware C:
      - comandos ASCII terminados en '\\n'
      - respuestas 'OK ...' o 'ERR ...'
      - DUMP: 'OK DUMP <n>\\n' + n bytes binarios + '\\nOK CRC <crc32>\\n'
    """

    def __init__(self, log: Callable[[str, str], None] | None = None):
        self._serial = None
        self._lock = threading.Lock()
        self._log = log or (lambda kind, text: None)

    @property
    def is_open(self) -> bool:
        return self._serial is not None and self._serial.is_open

    @property
    def port(self) -> str | None:
        return self._serial.port if self._serial is not None else None

    def open(self, port: str) -> None:
        with self._lock:
            self._close_locked()
            try:
                self._serial = serial.Serial(
                    port,
                    baudrate=BAUDRATE,
                    timeout=0.35,
                    write_timeout=1,
                )
                self._serial.reset_input_buffer()
            except Exception as error:
                self._serial = None
                raise DeviceError(
                    "No se pudo abrir {}: {}".format(port, error)
                ) from error
            self._log("info", "Puerto abierto: {}".format(port))

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None

    def _read_response_line(self, deadline: float, log: bool = True) -> str | None:
        while time.monotonic() < deadline:
            try:
                line = self._serial.readline()
            except Exception as error:
                raise DeviceError(
                    "Error al leer del puerto: {}".format(error)
                ) from error
            if not line:
                continue
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            if log:
                self._log("rx", text)
            return text
        return None

    def command(
        self, line: str, timeout: float = 4.0, log: bool = True
    ) -> list[str]:
        with self._lock:
            if not self.is_open:
                raise DeviceError("No hay conexion serie activa.")

            message = line.strip()
            if log:
                self._log("tx", message)
            try:
                self._serial.write((message + "\n").encode("utf-8"))
                self._serial.flush()
            except Exception as error:
                raise DeviceError(
                    "Error al escribir en el puerto: {}".format(error)
                ) from error

            deadline = time.monotonic() + timeout
            while True:
                text = self._read_response_line(deadline, log=log)
                if text is None:
                    break
                if text.startswith("ERR "):
                    raise DeviceError(text[4:].strip())
                if text.startswith("OK "):
                    return text[3:].split()
                # Mensajes de arranque o ruido: se registran y se ignoran.

            raise TimeoutError(
                "La Pico no respondio. Comprueba que el firmware C este "
                "instalado y que Thonny u otro programa no tenga el puerto abierto."
            )

    def dump(
        self,
        start: int,
        length: int,
        destination=None,
        progress: Callable[[int, int], None] | None = None,
    ) -> tuple[int, bytes | None]:
        """Solicita un volcado binario con CRC32.

        Si destination es una ruta, escribe el archivo de forma atomica.
        Si es un objeto con write(), escribe ahi. Si es None, acumula bytes.
        Devuelve (crc32, datos); datos es None cuando se escribe a archivo.
        """
        if start < 0 or length < 0 or start + length > 0x1000000:
            raise DeviceError("Rango de volcado fuera de la memoria de 16 MB.")

        with self._lock:
            if not self.is_open:
                raise DeviceError("No hay conexion serie activa.")

            message = "DUMP {:06X} {}".format(start, length)
            self._log("tx", message)
            try:
                self._serial.write((message + "\n").encode("utf-8"))
                self._serial.flush()
            except Exception as error:
                raise DeviceError(
                    "Error al escribir en el puerto: {}".format(error)
                ) from error

            deadline = time.monotonic() + 10.0
            header = None
            while True:
                text = self._read_response_line(deadline)
                if text is None:
                    raise TimeoutError("La Pico no respondio al comando DUMP.")
                if text.startswith("ERR "):
                    raise DeviceError(text[4:].strip())
                if text.startswith("OK DUMP "):
                    header = text.split()
                    break
                if text.startswith("OK "):
                    raise DeviceError("Respuesta inesperada al DUMP: {}".format(text))

            try:
                expected = int(header[2])
            except (IndexError, ValueError) as error:
                raise DeviceError("Cabecera DUMP no valida.") from error
            if expected != length:
                raise DeviceError(
                    "La Pico anuncio {} bytes pero se pidieron {}.".format(
                        expected, length
                    )
                )

            path = None
            output = None
            buffer = bytearray() if destination is None else None

            if destination is not None:
                if hasattr(destination, "write"):
                    output = destination
                else:
                    path = Path(destination)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    output = open(path.with_name(path.name + ".part"), "wb")

            crc = 0
            received = 0
            last_data = time.monotonic()

            try:
                while received < length:
                    try:
                        chunk = self._serial.read(min(65536, length - received))
                    except Exception as error:
                        raise DeviceError(
                            "Error al leer el volcado: {}".format(error)
                        ) from error

                    if chunk:
                        received += len(chunk)
                        crc = zlib.crc32(chunk, crc)
                        if output is not None:
                            output.write(chunk)
                        else:
                            buffer.extend(chunk)
                        last_data = time.monotonic()
                        if progress is not None:
                            progress(received, length)
                    elif time.monotonic() - last_data > 10.0:
                        raise TimeoutError(
                            "Se interrumpio el volcado en el byte {}/{}.".format(
                                received, length
                            )
                        )

                if output is not None:
                    output.flush()
                    try:
                        os.fsync(output.fileno())
                    except (OSError, AttributeError):
                        pass
            finally:
                if path is not None and output is not None:
                    output.close()

            crc &= 0xFFFFFFFF

            # Cierra la respuesta: linea vacia + OK CRC <hex>
            deadline = time.monotonic() + 10.0
            while True:
                text = self._read_response_line(deadline)
                if text is None:
                    raise TimeoutError("No se recibio el CRC final del volcado.")
                if text.startswith("ERR "):
                    raise DeviceError(text[4:].strip())
                if text.startswith("OK CRC "):
                    try:
                        reported = int(text.split()[2], 16)
                    except (IndexError, ValueError) as error:
                        raise DeviceError("CRC final no valido.") from error
                    if reported != crc:
                        raise DeviceError(
                            "CRC incorrecto: firmware 0x{:08X}, PC 0x{:08X}.".format(
                                reported, crc
                            )
                        )
                    break

            if path is not None:
                os.replace(path.with_name(path.name + ".part"), path)
                return crc, None
            return crc, bytes(buffer) if buffer is not None else None


def parse_status(tokens: list[str]) -> dict:
    """Convierte la respuesta de STATUS en un diccionario util."""
    result = {"modes": {}, "values": {}}
    for token in tokens:
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        if key in ("modes", "values"):
            for item in value.split(","):
                if ":" not in item:
                    continue
                gpio_text, raw_value = item.split(":", 1)
                try:
                    gpio = int(gpio_text)
                except ValueError:
                    continue
                if key == "modes":
                    result["modes"][gpio] = raw_value
                else:
                    try:
                        result["values"][gpio] = int(raw_value)
                    except ValueError:
                        pass
        elif key == "address":
            try:
                result["address"] = int(value, 16)
            except ValueError:
                pass
        else:
            result[key] = value
    return result


def default_firmware_path() -> Path:
    """Devuelve la ruta del UF2 C compilado, aunque no exista todavia."""
    return Path(__file__).resolve().parent / "firmware" / "build" / "nor_reader.uf2"
