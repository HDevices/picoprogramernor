#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "nor_bus.h"
#include "pico/stdio_usb.h"
#include "pico/stdlib.h"
#include "protocol.h"

#define LINE_MAX 256

int main(void) {
    stdio_init_all();
    /* El protocolo DUMP envia bytes binarios: no convertir 0x0A en 0x0D 0x0A. */
    stdio_set_translate_crlf(&stdio_usb, false);
    protocol_init();
    nor_init();

    sleep_ms(200);
    printf("NOR_READY %s\n", NOR_FIRMWARE_VERSION);
    fflush(stdout);

    char line[LINE_MAX];
    size_t length = 0;
    bool overflow = false;

    while (true) {
        int character = getchar_timeout_us(1000);
        if (character == PICO_ERROR_TIMEOUT) {
            continue;
        }

        if (character == '\r') {
            continue;
        }

        if (character == '\n') {
            if (overflow) {
                printf("ERR linea demasiado larga\n");
                overflow = false;
            } else {
                line[length] = '\0';
                protocol_handle_line(line);
            }
            length = 0;
            continue;
        }

        if (length < sizeof(line) - 1) {
            line[length++] = (char)character;
        } else {
            overflow = true;
            length = 0;
        }
    }
}
