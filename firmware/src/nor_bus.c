#include "nor_bus.h"

#include "hardware/gpio.h"
#include "pico/stdlib.h"
#include "pico/time.h"

const int NOR_PINS[] = {
    PIN_DQ0, PIN_DQ1, PIN_DQ2, PIN_DQ3, PIN_DQ4, PIN_DQ5, PIN_DQ6, PIN_DQ7,
    PIN_CE, PIN_OE, PIN_WE, PIN_RESET, PIN_BYTE, PIN_RYBY,
    PIN_SHCP, PIN_DS, PIN_STCP,
};

const unsigned NOR_PIN_COUNT = sizeof(NOR_PINS) / sizeof(NOR_PINS[0]);

static volatile uint32_t current_address = 0;

static inline void init_output(uint pin, int value) {
    /* Carga el pestillo antes de habilitar la salida para evitar glitches. */
    gpio_init(pin);
    gpio_put(pin, value ? 1 : 0);
    gpio_set_dir(pin, GPIO_OUT);
}

/*
 * 74HC595 a 3,3 V: tW(SHCP/STCP) >= 20 ns y tSU(DS) >= 20 ns.
 * A 125 MHz cada NOP son 8 ns; 6 NOPs (~48 ns) por fase dejan margen
 * suficiente frente a la capacidad extra del cableado.
 */
static inline void shift_delay(void) {
    __asm volatile(
        "nop\nnop\nnop\nnop\nnop\nnop"
    );
}

static inline void clock_address_bit(uint8_t value) {
    gpio_put(PIN_DS, value & 1u);
    shift_delay();          /* setup de DS antes de SHCP */
    gpio_put(PIN_SHCP, 1);
    shift_delay();          /* ancho alto de SHCP */
    gpio_put(PIN_SHCP, 0);
    shift_delay();          /* ancho bajo de SHCP y hold de DS */
}

void nor_init(void) {
    nor_safe_state();
}

void nor_safe_state(void) {
    /* DQ0-DQ7 en alta impedancia. */
    gpio_init_mask(0xFFu);
    gpio_set_dir_in_masked(0xFFu);

    /* Controles inactivos y modo de 8 bits. */
    init_output(PIN_CE, 1);
    init_output(PIN_OE, 1);
    init_output(PIN_WE, 1);
    init_output(PIN_RESET, 1);
    init_output(PIN_BYTE, 0);

    gpio_init(PIN_RYBY);
    gpio_set_dir(PIN_RYBY, GPIO_IN);

    /* Registros de desplazamiento en reposo. */
    init_output(PIN_SHCP, 0);
    init_output(PIN_DS, 0);
    init_output(PIN_STCP, 0);

    nor_set_address(0);
}

void __not_in_flash_func(nor_set_address)(uint32_t address) {
    address &= NOR_ADDRESS_MASK;

    /* La direccion solo cambia con CE# y OE# inactivos. */
    gpio_put(PIN_CE, 1);
    gpio_put(PIN_OE, 1);

    /*
     * La cascada recibe primero el byte alto, luego el medio y por ultimo
     * el bajo, de modo que el byte bajo queda en el registro mas cercano
     * a DS (ver README).
     */
    for (int shift = 16; shift >= 0; shift -= 8) {
        uint8_t value = (uint8_t)((address >> shift) & 0xFFu);
        for (int bit = 7; bit >= 0; --bit) {
            clock_address_bit((uint8_t)((value >> bit) & 1u));
        }
    }

    gpio_put(PIN_STCP, 1);
    shift_delay();
    gpio_put(PIN_STCP, 0);
    shift_delay();

    current_address = address;
}

uint32_t nor_current_address(void) {
    return current_address;
}

/*
 * En modo byte, A-1 no es el bit 0 de la direccion logica. El mapa fisico
 * tiene A-1 en A-1 y los bytes comienzan en A0, por lo que la direccion
 * logica debe desplazarse un bit antes de cargar los 74HC595.
 */
static inline void nor_set_byte_address(uint32_t address) {
    nor_set_address((address << 1) & NOR_ADDRESS_MASK);
}

uint8_t __not_in_flash_func(nor_read_byte)(uint32_t address) {
    gpio_set_dir_in_masked(0xFFu);
    nor_set_byte_address(address);

    /* Da tiempo a que se estabilicen Q0-Q7 de los tres 74HC595. */
    busy_wait_us(NOR_ADDRESS_SETTLE_US);

    gpio_put(PIN_CE, 0);
    gpio_put(PIN_OE, 0);
    busy_wait_us(1);

    uint8_t value = (uint8_t)(gpio_get_all() & 0xFFu);

    gpio_put(PIN_OE, 1);
    gpio_put(PIN_CE, 1);
    return value;
}

static void __not_in_flash_func(nor_write_command)(uint32_t address, uint8_t value) {
    gpio_put(PIN_CE, 1);
    gpio_put(PIN_OE, 1);

    /* DQ como salidas con el dato del comando. */
    gpio_set_dir_out_masked(0xFFu);
    gpio_put_masked(0xFFu, value);

    nor_set_byte_address(address);
    busy_wait_us(NOR_ADDRESS_SETTLE_US);

    gpio_put(PIN_CE, 0);
    gpio_put(PIN_WE, 0);
    busy_wait_us(1);
    gpio_put(PIN_WE, 1);
    busy_wait_us(1);
    gpio_put(PIN_CE, 1);

    /* Libera el bus de datos. */
    gpio_set_dir_in_masked(0xFFu);
    busy_wait_us(1);
}

bool __not_in_flash_func(nor_read_id)(uint8_t *manufacturer, uint8_t *device) {
    /*
     * El MX29GL128F acepta variantes compatibles de Autoselect segun la
     * interpretacion de A-1 en modo byte. Se prueban ambas convenciones
     * habituales sin secuencias de borrado o programacion.
     */
    static const struct {
        uint32_t unlock1;
        uint32_t unlock2;
        uint32_t command;
        uint32_t device_address;
    } candidates[] = {
        {0x0555u, 0x02AAu, 0x0555u, 0x0001u},
        {0x0555u, 0x02AAu, 0x0555u, 0x0002u},
        {0x0AAAu, 0x0555u, 0x0AAAu, 0x0001u},
        {0x0AAAu, 0x0555u, 0x0AAAu, 0x0002u},
    };

    uint8_t fallback_manufacturer = 0;
    uint8_t fallback_device = 0;

    for (unsigned index = 0;
         index < sizeof(candidates) / sizeof(candidates[0]); ++index) {
        nor_write_command(candidates[index].unlock1, 0xAAu);
        nor_write_command(candidates[index].unlock2, 0x55u);
        nor_write_command(candidates[index].command, 0x90u);

        uint8_t manufacturer_value =
            nor_read_byte(0x0000u);
        uint8_t device_value =
            nor_read_byte(candidates[index].device_address);

        if (index == 0) {
            fallback_manufacturer = manufacturer_value;
            fallback_device = device_value;
        }

        nor_write_command(0x0000u, 0xF0u);

        if (manufacturer_value == 0xC2u) {
            *manufacturer = manufacturer_value;
            *device = device_value;
            return true;
        }
    }

    *manufacturer = fallback_manufacturer;
    *device = fallback_device;
    return true;
}

void __not_in_flash_func(nor_scan_id_candidates)(
    nor_id_candidate_t candidates[4]) {
    if (candidates == NULL) {
        return;
    }

    static const struct {
        uint32_t unlock1;
        uint32_t unlock2;
        uint32_t command;
    } sequences[] = {
        {0x0AAAu, 0x0555u, 0x0AAAu},
        {0x0555u, 0x02AAu, 0x0555u},
        {0x0555u, 0x0555u, 0x0555u},
        {0x02AAu, 0x0555u, 0x02AAu},
    };

    for (unsigned index = 0;
         index < sizeof(sequences) / sizeof(sequences[0]); ++index) {
        nor_write_command(sequences[index].unlock1, 0xAAu);
        nor_write_command(sequences[index].unlock2, 0x55u);
        nor_write_command(sequences[index].command, 0x90u);

        candidates[index].manufacturer = nor_read_byte(0x0000u);
        candidates[index].device_1 = nor_read_byte(0x0001u);
        candidates[index].device_2 = nor_read_byte(0x0002u);

        nor_write_command(0x0000u, 0xF0u);
    }
}

static inline void dq_set_pulls(bool up, bool down) {
    for (uint pin = 0; pin < 8; ++pin) {
        gpio_set_pulls(pin, up, down);
    }
}

static inline uint8_t dq_read(void) {
    return (uint8_t)(gpio_get_all() & 0xFFu);
}

void __not_in_flash_func(nor_bus_probe)(nor_probe_result_t *result) {
    if (result == NULL) {
        return;
    }

    /* Chip sin seleccionar: DQ debe quedar en alta impedancia. */
    gpio_put(PIN_CE, 1);
    gpio_put(PIN_OE, 1);
    gpio_put(PIN_WE, 1);
    gpio_set_dir_in_masked(0xFFu);

    dq_set_pulls(false, true);
    busy_wait_us(50);
    result->float_down = dq_read();

    dq_set_pulls(true, false);
    busy_wait_us(50);
    result->float_up = dq_read();

    dq_set_pulls(false, false);
    busy_wait_us(10);

    /* Lectura normal: si la NOR responde, su driver vence al pull-up. */
    result->read_zero = nor_read_byte(0x000000u);

    /*
     * Segunda lectura con pull-up activo y el chip seleccionado. Si la NOR
     * conduce 0x00, selected_up sigue siendo 0x00; si no conduce, sube a FF.
     */
    nor_set_address(0x000000u);
    busy_wait_us(NOR_ADDRESS_SETTLE_US);
    gpio_put(PIN_CE, 0);
    gpio_put(PIN_OE, 0);
    busy_wait_us(1);
    dq_set_pulls(true, false);
    busy_wait_us(50);
    result->selected_up = dq_read();
    dq_set_pulls(false, false);
    gpio_put(PIN_OE, 1);
    gpio_put(PIN_CE, 1);
}

bool nor_pin_is_known(int gpio) {
    for (unsigned index = 0; index < NOR_PIN_COUNT; ++index) {
        if (NOR_PINS[index] == gpio) {
            return true;
        }
    }
    return false;
}

const char *nor_pin_mode(int gpio) {
    return gpio_get_dir((uint)gpio) ? "out" : "in";
}

nor_status_t nor_set_pin(int gpio, bool output, int value, int *result) {
    if (!nor_pin_is_known(gpio)) {
        return NOR_ERR_UNKNOWN_PIN;
    }
    if (gpio == PIN_RYBY && output) {
        return NOR_ERR_INPUT_ONLY;
    }

    gpio_init((uint)gpio);
    if (output) {
        gpio_put((uint)gpio, value ? 1 : 0);
        gpio_set_dir((uint)gpio, GPIO_OUT);
    } else {
        gpio_set_dir((uint)gpio, GPIO_IN);
    }

    if (result != NULL) {
        *result = gpio_get((uint)gpio);
    }
    return NOR_OK;
}

nor_status_t nor_read_pin(int gpio, int *result) {
    if (!nor_pin_is_known(gpio)) {
        return NOR_ERR_UNKNOWN_PIN;
    }
    if (result != NULL) {
        *result = gpio_get((uint)gpio);
    }
    return NOR_OK;
}

const char *nor_status_text(nor_status_t status) {
    switch (status) {
        case NOR_OK:
            return "OK";
        case NOR_ERR_UNKNOWN_PIN:
            return "GPIO no incluido en el pinout";
        case NOR_ERR_INPUT_ONLY:
            return "GP15 solo puede ser entrada";
        case NOR_ERR_BAD_MODE:
            return "Modo no valido";
        case NOR_ERR_BAD_ADDRESS:
            return "Direccion fuera del rango de 24 bits";
        case NOR_ERR_BAD_LENGTH:
            return "Longitud fuera de rango";
        default:
            return "Error desconocido";
    }
}
