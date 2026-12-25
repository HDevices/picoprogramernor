#include "protocol.h"

#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

#include "hardware/gpio.h"
#include "nor_bus.h"
#include "pico/bootrom.h"
#include "pico/stdlib.h"
#include "pico/time.h"

static uint32_t crc32_table[256];
static bool reader_mode;
static repeating_timer_t address_pulse_timer;
static bool address_pulse_active;
static volatile bool address_pulse_high;
static volatile uint32_t address_pulse_base;
static volatile uint32_t address_pulse_mask;
static uint32_t address_pulse_half_period_us;

static bool address_pulse_tick(repeating_timer_t *timer) {
    (void)timer;
    address_pulse_high = !address_pulse_high;
    nor_set_address(address_pulse_high
                    ? (address_pulse_base ^ address_pulse_mask)
                    : address_pulse_base);
    return true;
}

static void stop_address_pulse(bool restore_base) {
    if (!address_pulse_active) {
        return;
    }

    cancel_repeating_timer(&address_pulse_timer);
    address_pulse_active = false;
    address_pulse_high = false;
    address_pulse_half_period_us = 0;
    if (restore_base) {
        nor_set_address(address_pulse_base);
    }
}

void protocol_init(void) {
    reader_mode = false;
    address_pulse_active = false;
    address_pulse_high = false;
    address_pulse_base = 0;
    address_pulse_mask = 0;
    address_pulse_half_period_us = 0;
    for (uint32_t index = 0; index < 256; ++index) {
        uint32_t value = index;
        for (int bit = 0; bit < 8; ++bit) {
            value = (value & 1u) ? (0xEDB88320u ^ (value >> 1)) : (value >> 1);
        }
        crc32_table[index] = value;
    }
}

static void append(char *buffer, size_t size, size_t *used, const char *format, ...) {
    if (*used >= size) {
        return;
    }

    va_list args;
    va_start(args, format);
    int written = vsnprintf(buffer + *used, size - *used, format, args);
    va_end(args);

    if (written > 0) {
        *used += (size_t)written;
        if (*used >= size) {
            *used = size - 1;
        }
    }
}

static void handle_status(void) {
    char modes[320];
    char values[320];
    size_t mode_count = 0;
    size_t value_count = 0;

    modes[0] = '\0';
    values[0] = '\0';

    for (unsigned index = 0; index < NOR_PIN_COUNT; ++index) {
        int gpio = NOR_PINS[index];
        append(modes, sizeof(modes), &mode_count, "%s%d:%s",
               index == 0 ? "" : ",", gpio, nor_pin_mode(gpio));
        append(values, sizeof(values), &value_count, "%s%d:%d",
               index == 0 ? "" : ",", gpio, gpio_get((uint)gpio));
    }

    printf("OK STATUS version=%s mode=%s pulse=%s pulse_base=%06lX "
           "pulse_mask=%06lX pulse_half_period_us=%lu address=%06lX "
           "modes=%s values=%s\n",
           NOR_FIRMWARE_VERSION,
           reader_mode ? "READ" : "TEST",
           address_pulse_active ? "ON" : "OFF",
           (unsigned long)address_pulse_base,
           (unsigned long)address_pulse_mask,
           address_pulse_active
               ? (unsigned long)address_pulse_half_period_us : 0ul,
           (unsigned long)nor_current_address(),
           modes,
           values);
}

static bool require_mode(bool reading) {
    if (reader_mode == reading) {
        return true;
    }

    printf("ERR comando disponible solo en modo %s\n",
           reading ? "lectura" : "pruebas");
    return false;
}

static void handle_mode(const char *args) {
    char mode[8];
    if (sscanf(args, "%7s", mode) != 1) {
        printf("ERR uso: MODE <TEST|READ>\n");
        return;
    }

    if (strcasecmp(mode, "TEST") == 0) {
        stop_address_pulse(false);
        nor_safe_state();
        reader_mode = false;
    } else if (strcasecmp(mode, "READ") == 0) {
        stop_address_pulse(false);
        nor_safe_state();
        reader_mode = true;
    } else {
        printf("ERR modo no valido; usa TEST o READ\n");
        return;
    }

    printf("OK MODE %s\n", reader_mode ? "READ" : "TEST");
}

static void handle_setpin(const char *args) {
    if (!require_mode(false)) {
        return;
    }
    stop_address_pulse(true);

    int gpio = -1;
    char mode[8];
    int value = 0;

    int fields = sscanf(args, "%d %7s %d", &gpio, mode, &value);
    if (fields < 2) {
        printf("ERR uso: SETPIN <gpio> <in|out> [0|1]\n");
        return;
    }

    bool output;
    if (strcasecmp(mode, "out") == 0) {
        output = true;
    } else if (strcasecmp(mode, "in") == 0) {
        output = false;
    } else {
        printf("ERR %s\n", nor_status_text(NOR_ERR_BAD_MODE));
        return;
    }

    int result = 0;
    nor_status_t status = nor_set_pin(gpio, output, value, &result);
    if (status != NOR_OK) {
        printf("ERR %s\n", nor_status_text(status));
        return;
    }

    printf("OK PIN %d %s %d\n", gpio, nor_pin_mode(gpio), result);
}

static void handle_readpin(const char *args) {
    if (!require_mode(false)) {
        return;
    }
    stop_address_pulse(true);

    int gpio = -1;
    if (sscanf(args, "%d", &gpio) != 1) {
        printf("ERR uso: READPIN <gpio>\n");
        return;
    }

    int result = 0;
    nor_status_t status = nor_read_pin(gpio, &result);
    if (status != NOR_OK) {
        printf("ERR %s\n", nor_status_text(status));
        return;
    }

    printf("OK PIN %d %s %d\n", gpio, nor_pin_mode(gpio), result);
}

static void handle_setaddr(const char *args) {
    if (!require_mode(false)) {
        return;
    }

    unsigned int address = 0;
    if (sscanf(args, "%x", &address) != 1 || address > NOR_ADDRESS_MASK) {
        printf("ERR %s\n", nor_status_text(NOR_ERR_BAD_ADDRESS));
        return;
    }

    stop_address_pulse(false);
    nor_set_address(address);
    printf("OK ADDR %06X\n", address);
}

static void handle_pulse(const char *args) {
    if (!require_mode(false)) {
        return;
    }

    unsigned int base = 0;
    unsigned int mask = 0;
    unsigned long half_period_us = 0;
    if (sscanf(args, "%x %x %lu", &base, &mask, &half_period_us) != 3) {
        printf("ERR uso: PULSE <base_hex> <mask_hex> <semiperiodo_us>\n");
        return;
    }
    if (base > NOR_ADDRESS_MASK || mask == 0 || mask > NOR_ADDRESS_MASK) {
        printf("ERR base o mascara fuera del rango de 24 bits\n");
        return;
    }
    if (half_period_us < 1000 || half_period_us > 10000000ul) {
        printf("ERR semiperiodo fuera de rango (1000..10000000 us)\n");
        return;
    }

    stop_address_pulse(true);
    nor_safe_state();
    address_pulse_base = base;
    address_pulse_mask = mask;
    address_pulse_half_period_us = (uint32_t)half_period_us;
    address_pulse_high = true;
    address_pulse_active = true;
    nor_set_address(address_pulse_base ^ address_pulse_mask);

    if (!add_repeating_timer_us(
            -(int64_t)half_period_us, address_pulse_tick, NULL,
            &address_pulse_timer)) {
        address_pulse_active = false;
        address_pulse_high = false;
        address_pulse_half_period_us = 0;
        nor_set_address(address_pulse_base);
        printf("ERR no se pudo iniciar el temporizador de pulsos\n");
        return;
    }

    printf("OK PULSE RUNNING base=%06X mask=%06X half_period_us=%lu\n",
           base, mask, half_period_us);
}

static void handle_stop_pulse(void) {
    bool was_active = address_pulse_active;
    stop_address_pulse(true);
    printf("OK PULSE %s\n", was_active ? "STOPPED" : "IDLE");
}

static void handle_read(const char *args) {
    if (!require_mode(true)) {
        return;
    }

    unsigned int address = 0;
    if (sscanf(args, "%x", &address) != 1 || address > NOR_ADDRESS_MASK) {
        printf("ERR %s\n", nor_status_text(NOR_ERR_BAD_ADDRESS));
        return;
    }

    uint8_t value = nor_read_byte(address);
    printf("OK DATA %02X\n", value);
}

static void handle_id(void) {
    if (!require_mode(true)) {
        return;
    }

    uint8_t manufacturer = 0;
    uint8_t device = 0;
    nor_read_id(&manufacturer, &device);
    printf("OK ID %02X %02X\n", manufacturer, device);
}

static void handle_id_scan(void) {
    if (!require_mode(true)) {
        return;
    }

    nor_id_candidate_t candidates[8];
    nor_scan_id_candidates(candidates);
    printf("OK IDSCAN "
           "c0=%02X/%02X/%02X "
           "c1=%02X/%02X/%02X "
           "c2=%02X/%02X/%02X "
           "c3=%02X/%02X/%02X "
           "c4=%02X/%02X/%02X "
           "c5=%02X/%02X/%02X "
           "c6=%02X/%02X/%02X "
           "c7=%02X/%02X/%02X\n",
           candidates[0].manufacturer,
           candidates[0].device_1,
           candidates[0].device_2,
           candidates[1].manufacturer,
           candidates[1].device_1,
           candidates[1].device_2,
           candidates[2].manufacturer,
           candidates[2].device_1,
           candidates[2].device_2,
           candidates[3].manufacturer,
           candidates[3].device_1,
           candidates[3].device_2,
           candidates[4].manufacturer,
           candidates[4].device_1,
           candidates[4].device_2,
           candidates[5].manufacturer,
           candidates[5].device_1,
           candidates[5].device_2,
           candidates[6].manufacturer,
           candidates[6].device_1,
           candidates[6].device_2,
           candidates[7].manufacturer,
           candidates[7].device_1,
           candidates[7].device_2);
}

static void handle_probe(void) {
    if (!require_mode(true)) {
        return;
    }

    nor_probe_result_t result = {0};
    nor_bus_probe(&result);
    printf("OK PROBE float_down=%02X float_up=%02X read=%02X selected_up=%02X\n",
           result.float_down, result.float_up, result.read_zero,
           result.selected_up);
}

static void handle_dump(const char *args) {
    if (!require_mode(true)) {
        return;
    }

    unsigned int start = 0;
    unsigned long length = 0;

    if (sscanf(args, "%x %lu", &start, &length) != 2) {
        printf("ERR uso: DUMP <direccion_hex> <longitud>\n");
        return;
    }
    if (start > NOR_ADDRESS_MASK ||
        length > (unsigned long)(NOR_MEMORY_SIZE - start)) {
        printf("ERR %s\n", nor_status_text(NOR_ERR_BAD_LENGTH));
        return;
    }

    printf("OK DUMP %lu\n", length);
    fflush(stdout);

    uint32_t crc = 0xFFFFFFFFu;
    uint8_t buffer[512];
    size_t used = 0;

    for (unsigned long offset = 0; offset < length; ++offset) {
        uint8_t value = nor_read_byte((uint32_t)(start + offset));
        crc = (crc >> 8) ^ crc32_table[(crc ^ value) & 0xFFu];
        buffer[used++] = value;
        if (used == sizeof(buffer)) {
            fwrite(buffer, 1, used, stdout);
            used = 0;
        }
    }

    if (used > 0) {
        fwrite(buffer, 1, used, stdout);
    }
    fflush(stdout);

    crc ^= 0xFFFFFFFFu;
    printf("\nOK CRC %08lX\n", (unsigned long)crc);
}

static void handle_safe(void) {
    stop_address_pulse(false);
    nor_safe_state();
    printf("OK SAFE\n");
}

static void handle_bootsel(void) {
    stop_address_pulse(false);
    nor_safe_state();
    printf("OK BOOTSEL\n");
    fflush(stdout);
    sleep_ms(50);
    reset_usb_boot(0, 0);
}

void protocol_handle_line(char *line) {
    while (*line == ' ' || *line == '\t') {
        ++line;
    }
    if (*line == '\0') {
        return;
    }

    char command[16];
    memset(command, 0, sizeof(command));
    if (sscanf(line, "%15s", command) != 1) {
        return;
    }

    const char *args = line + strlen(command);
    while (*args == ' ' || *args == '\t') {
        ++args;
    }

    if (strcasecmp(command, "PING") == 0) {
        printf("OK PONG %s\n", NOR_FIRMWARE_VERSION);
    } else if (strcasecmp(command, "STATUS") == 0) {
        handle_status();
    } else if (strcasecmp(command, "MODE") == 0) {
        handle_mode(args);
    } else if (strcasecmp(command, "SETPIN") == 0) {
        handle_setpin(args);
    } else if (strcasecmp(command, "READPIN") == 0) {
        handle_readpin(args);
    } else if (strcasecmp(command, "SETADDR") == 0) {
        handle_setaddr(args);
    } else if (strcasecmp(command, "PULSE") == 0) {
        handle_pulse(args);
    } else if (strcasecmp(command, "STOPPULSE") == 0) {
        handle_stop_pulse();
    } else if (strcasecmp(command, "READ") == 0) {
        handle_read(args);
    } else if (strcasecmp(command, "ID") == 0) {
        handle_id();
    } else if (strcasecmp(command, "IDSCAN") == 0) {
        handle_id_scan();
    } else if (strcasecmp(command, "PROBE") == 0) {
        handle_probe();
    } else if (strcasecmp(command, "DUMP") == 0) {
        handle_dump(args);
    } else if (strcasecmp(command, "SAFE") == 0) {
        handle_safe();
    } else if (strcasecmp(command, "BOOTSEL") == 0) {
        handle_bootsel();
    } else if (strcasecmp(command, "HELP") == 0) {
        printf("OK HELP PING STATUS MODE SETPIN READPIN SETADDR PULSE STOPPULSE READ ID IDSCAN PROBE DUMP SAFE BOOTSEL HELP\n");
    } else {
        printf("ERR comando desconocido: %s\n", command);
    }

    fflush(stdout);
}
