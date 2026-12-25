#ifndef NOR_BUS_H
#define NOR_BUS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define NOR_FIRMWARE_VERSION "3.8"
#define NOR_ADDRESS_MASK 0xFFFFFFu
#define NOR_MEMORY_SIZE 0x1000000u
#define NOR_ADDRESS_SETTLE_US 5u

/* Bus de datos DQ0-DQ7 */
#define PIN_DQ0 0
#define PIN_DQ1 1
#define PIN_DQ2 2
#define PIN_DQ3 3
#define PIN_DQ4 4
#define PIN_DQ5 5
#define PIN_DQ6 6
#define PIN_DQ7 7

/* Control de la NOR */
#define PIN_CE 10
#define PIN_OE 11
#define PIN_WE 12
#define PIN_RESET 13
#define PIN_BYTE 14
#define PIN_RYBY 15

/* Registros de desplazamiento 74HC595 */
#define PIN_SHCP 18
#define PIN_DS 19
#define PIN_STCP 20

typedef enum {
    NOR_OK = 0,
    NOR_ERR_UNKNOWN_PIN,
    NOR_ERR_INPUT_ONLY,
    NOR_ERR_BAD_MODE,
    NOR_ERR_BAD_ADDRESS,
    NOR_ERR_BAD_LENGTH,
} nor_status_t;

/*
 * Resultado del diagnostico del bus de datos. Permite distinguir un bus
 * flotante de una NOR que si esta conduciendo DQ.
 */
typedef struct {
    uint8_t float_down;   /* DQ con pull-down interno, chip sin seleccionar. */
    uint8_t float_up;     /* DQ con pull-up interno, chip sin seleccionar. */
    uint8_t read_zero;    /* Lectura normal en la direccion 0x000000. */
    uint8_t selected_up;  /* Lectura con pull-up mientras CE# y OE# estan LOW. */
} nor_probe_result_t;

typedef struct {
    uint8_t manufacturer;
    uint8_t device_1;
    uint8_t device_2;
} nor_id_candidate_t;

extern const int NOR_PINS[];
extern const unsigned NOR_PIN_COUNT;

void nor_init(void);
void nor_safe_state(void);

void nor_set_address(uint32_t address);
uint32_t nor_current_address(void);

uint8_t nor_read_byte(uint32_t address);
bool nor_read_id(uint8_t *manufacturer, uint8_t *device);
void nor_scan_id_candidates(nor_id_candidate_t candidates[8]);
void nor_bus_probe(nor_probe_result_t *result);

bool nor_pin_is_known(int gpio);
const char *nor_pin_mode(int gpio);

nor_status_t nor_set_pin(int gpio, bool output, int value, int *result);
nor_status_t nor_read_pin(int gpio, int *result);

const char *nor_status_text(nor_status_t status);

#endif
