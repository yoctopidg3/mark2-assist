#!/bin/bash
# =============================================================================
# Mark II Assist: active hardware self-test, no questions asked.
# Run: ./install.sh --selftest [--json FILE] [--skip audio,fan,leds,camera]
#
# Plays tones, spins the fan, lights the LED ring and takes a camera frame.
# PipeWire and LVA are stopped for the duration so the raw ALSA devices are
# free, and restored afterwards (same helpers as mark2-hardware-test.sh).
# =============================================================================
# shellcheck source=lib/common.sh
source "$(dirname "$0")/common.sh"
# shellcheck source=lib/hardware-test.sh
source "$(dirname "$0")/hardware-test.sh"

if [ "$(id -u)" -eq 0 ]; then
    echo "Run this as the logged-in Mark II user, without sudo." >&2
    exit 1
fi

echo ""
echo -e "${CYAN}  Mark II Assist: hardware self-test${NC}"
echo ""
hw_install_cleanup
hw_stop_conflicts || exit 1
python3 "$(dirname "$0")/selftest.py" "$@"
