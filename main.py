"""Prototipo MicroPython heredado del lector NOR.

El flujo actual usa el firmware C de firmware/ y la app pin_tester.py.
Este archivo se conserva como referencia de la secuencia Autoselect.
"""

from machine import Pin
from time import sleep_us


DATA_PINS = (0, 1, 2, 3, 4, 5, 6, 7)


class NorReader:
    def __init__(self):
        self.data = [Pin(gp, Pin.IN) for gp in DATA_PINS]

        self.ce = Pin(10, Pin.OUT, value=1)
        self.oe = Pin(11, Pin.OUT, value=1)
        self.we = Pin(12, Pin.OUT, value=1)
        self.reset = Pin(13, Pin.OUT, value=1)
        self.byte = Pin(14, Pin.OUT, value=0)

        self.stcp = Pin(20, Pin.OUT, value=0)
        self.ds = Pin(19, Pin.OUT, value=0)
        self.shcp = Pin(18, Pin.OUT, value=0)

    def set_address(self, address):
        if not 0 <= address <= 0xFFFFFF:
            raise ValueError("La dirección debe estar entre 0x000000 y 0xFFFFFF")

        self.ce.value(1)
        self.oe.value(1)

        for value in (address >> 16, address >> 8, address):
            for bit in range(7, -1, -1):
                self.ds.value((value >> bit) & 1)
                self.shcp.value(1)
                self.shcp.value(0)

        self.stcp.value(1)
        self.stcp.value(0)

    def write_command(self, address, value):
        self.set_address(address)
        self.oe.value(1)

        for bit, pin in enumerate(self.data):
            pin.init(Pin.OUT, value=(value >> bit) & 1)

        self.ce.value(0)
        self.we.value(0)
        sleep_us(1)
        self.we.value(1)
        sleep_us(1)
        self.ce.value(1)

        for pin in self.data:
            pin.init(Pin.IN)

    def read_byte(self, address):
        self.set_address(address)
        for pin in self.data:
            pin.init(Pin.IN)

        self.ce.value(0)
        self.oe.value(0)
        sleep_us(1)

        value = 0
        for bit, pin in enumerate(self.data):
            value |= pin.value() << bit

        self.oe.value(1)
        self.ce.value(1)
        return value

    def read_id(self):
        # AMD-compatible autoselect sequence in 8-bit mode.
        self.write_command(0x555, 0xAA)
        self.write_command(0x2AA, 0x55)
        self.write_command(0x555, 0x90)

        try:
            manufacturer_id = self.read_byte(0x0000)
            device_id = self.read_byte(0x0001)
            return manufacturer_id, device_id
        finally:
            self.write_command(0x0000, 0xF0)


def main():
    reader = NorReader()
    manufacturer_id, device_id = reader.read_id()

    print("Manufacturer ID: 0x{:02X}".format(manufacturer_id))
    print("Device ID:       0x{:02X}".format(device_id))
    print("Lectura de ID terminada; no se ejecutaron comandos de borrado/programacion.")


if __name__ == "__main__":
    main()
