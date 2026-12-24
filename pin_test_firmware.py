"""Puente MicroPython heredado para pruebas de pines.

Sustituido por el firmware C de firmware/ y su protocolo de texto.
Se conserva solo como referencia del prototipo inicial.
"""

import json
import sys
from time import sleep_ms

from machine import Pin


GPIO_LABELS = {
    0: "DQ0",
    1: "DQ1",
    2: "DQ2",
    3: "DQ3",
    4: "DQ4",
    5: "DQ5",
    6: "DQ6",
    7: "DQ7",
    10: "CE#",
    11: "OE#",
    12: "WE#",
    13: "RESET#",
    14: "BYTE#",
    15: "RY/BY#",
    18: "SHCP",
    19: "DS",
    20: "STCP",
}

INPUT_ONLY = (15,)
pins = {}
pin_modes = {}


def configure_pin(gpio, mode, value=None):
    if gpio not in GPIO_LABELS:
        raise ValueError("GPIO no incluido en el pinout: GP{}".format(gpio))
    if gpio in INPUT_ONLY and mode != "in":
        raise ValueError("GP{} solo se permite como entrada".format(gpio))

    if mode == "in":
        pin = Pin(gpio, Pin.IN)
    elif mode == "out" and value in (0, 1):
        pin = Pin(gpio, Pin.OUT, value=value)
    else:
        raise ValueError("Modo o valor de salida no valido")

    pins[gpio] = pin
    pin_modes[gpio] = mode
    return pin


def shift_address(address):
    if not isinstance(address, int) or not 0 <= address <= 0xFFFFFF:
        raise ValueError("Direccion fuera del rango de 24 bits")

    for gpio in (18, 19, 20):
        if pin_modes.get(gpio) != "out":
            configure_pin(gpio, "out", 0)

    for value in (address >> 16, address >> 8, address):
        for bit in range(7, -1, -1):
            pins[19].value((value >> bit) & 1)
            pins[18].value(1)
            pins[18].value(0)

    pins[20].value(1)
    pins[20].value(0)


def safe_state():
    for gpio in (10, 11, 12, 13):
        configure_pin(gpio, "out", 1)
    configure_pin(14, "out", 0)

    for gpio in range(8):
        configure_pin(gpio, "in")
    configure_pin(15, "in")

    for gpio in (18, 19, 20):
        configure_pin(gpio, "out", 0)
    shift_address(0)


def handle(request):
    operation = request.get("op")

    if operation == "status":
        return {
            "ok": True,
            "modes": {str(gpio): mode for gpio, mode in pin_modes.items()},
        }

    if operation == "set_gpio":
        gpio = int(request["gpio"])
        mode = request["mode"]
        value = request.get("value")
        if value is not None:
            value = int(value)
        configure_pin(gpio, mode, value)
        return {
            "ok": True,
            "gpio": gpio,
            "label": GPIO_LABELS[gpio],
            "mode": pin_modes[gpio],
            "value": pins[gpio].value() if mode == "out" else None,
        }

    if operation == "read_gpio":
        gpio = int(request["gpio"])
        if gpio not in pins:
            configure_pin(gpio, "in")
        elif pin_modes[gpio] != "in":
            raise ValueError("GP{} esta configurado como salida".format(gpio))
        return {
            "ok": True,
            "gpio": gpio,
            "label": GPIO_LABELS[gpio],
            "value": pins[gpio].value(),
        }

    if operation == "set_address":
        address = int(request["value"])
        shift_address(address)
        return {"ok": True, "address": address}

    if operation == "safe_state":
        safe_state()
        return {"ok": True, "message": "Salidas en estado seguro"}

    raise ValueError("Operacion desconocida")


def main():
    safe_state()
    print("PINTEST_READY")

    while True:
        line = sys.stdin.readline()
        if not line:
            sleep_ms(10)
            continue

        try:
            request = json.loads(line)
            response = handle(request)
        except Exception as error:
            response = {"ok": False, "error": str(error)}

        print(json.dumps(response))


if __name__ == "__main__":
    main()
