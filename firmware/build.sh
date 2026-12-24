#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [[ -z "${PICO_SDK_PATH:-}" ]]; then
    if [[ -d "$HOME/pico-sdk" ]]; then
        export PICO_SDK_PATH="$HOME/pico-sdk"
    else
        echo "ERROR: define PICO_SDK_PATH antes de compilar." >&2
        echo "Ejemplo: export PICO_SDK_PATH=\"\$HOME/pico-sdk\"" >&2
        exit 1
    fi
fi

BOARD="${PICO_BOARD:-pico}"

cmake -S . -B build -G Ninja -DPICO_BOARD="$BOARD"
cmake --build build

echo
echo "Firmware generado:"
echo "  $(pwd)/build/nor_reader.uf2"
