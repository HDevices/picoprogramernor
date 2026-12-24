from machine import Pin
from time import sleep


ce = Pin(10, Pin.OUT, value=1)
oe = Pin(11, Pin.OUT, value=1)
we = Pin(12, Pin.OUT, value=1)
reset = Pin(13, Pin.OUT, value=1)
byte = Pin(14, Pin.OUT, value=0)

data = [Pin(gp, Pin.IN) for gp in range(8)]
shcp = Pin(18, Pin.OUT, value=0)
ds = Pin(19, Pin.OUT, value=0)
stcp = Pin(20, Pin.OUT, value=0)


def set_address(address):
    for value in (address >> 16, address >> 8, address):
        for bit in range(7, -1, -1):
            ds.value((value >> bit) & 1)
            shcp.value(1)
            shcp.value(0)

    stcp.value(1)
    stcp.value(0)


patterns = [0x000000, 0xFFFFFF, 0x555555, 0xAAAAAA]
patterns.extend(1 << bit for bit in range(24))

print("Prueba 74HC595: NOR desconectada, bus DQ en entradas.")
print("Controles: CE#/OE#/WE#/RESET# HIGH; BYTE# LOW.")

while True:
    for address in patterns:
        set_address(address)
        print("Direccion esperada en salidas: 0x{:06X}".format(address))
        sleep(3)
