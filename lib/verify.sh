#!/bin/bash
# =============================================================================
# Mark II Assist: post-install verification
# Run: ./install.sh --verify
#
# Read-only. Unlike mark2-hardware-test.sh it stops no services, plays no
# sound and asks no questions, so it is safe on a working unit, over SSH or
# from a script. Exit status is 0 only if every check passes.
#
# The satellite checks run only once lva.service has been installed.
# =============================================================================

# shellcheck source=lib/common.sh
source "$(dirname "$0")/common.sh"
# shellcheck source=lib/hardware-test.sh
source "$(dirname "$0")/hardware-test.sh"

# systemctl --user and pw-cli must talk to the session that owns the audio.
if [ "$(id -u)" -eq 0 ]; then
    echo "Run this as the logged-in Mark II user, without sudo." >&2
    exit 1
fi

FAILED=0

check() {   # name, hint shown on failure, command...
    local name="$1" hint="$2"
    shift 2
    if "$@" >/dev/null 2>&1; then
        echo -e "  ${GREEN}✓${NC} ${name}"
    else
        echo -e "  ${RED}✗${NC} ${name}"
        echo    "      ${hint}"
        FAILED=$((FAILED + 1))
    fi
}

alsa_lists_sj201() { "$1" -l 2>/dev/null | grep -qi sj201; }
amp_answers()      { PATH="$PATH:/usr/sbin" i2cdetect -y 1 0x2f 0x2f | grep -qiE '2f|UU'; }
user_active()      { systemctl --user is-active --quiet "$1"; }
# Value of an LVA option in lva.service, quoted or not, without "pipewire/".
lva_device() {
    sed -n -e "s/.*$1  *'\([^']*\)'.*/\1/p;t" -e "s/.*$1  *\([^ ']*\).*/\1/p" "$LVA_UNIT" \
        | sed 's|^pipewire/||'
}
pw_node()          { [ -n "$1" ] && pw-cli list-objects Node 2>/dev/null | grep -qF "\"$1\""; }

echo ""
echo -e "${CYAN}  Mark II Assist: verifying the install (read-only)${NC}"
echo ""
echo -e "${BLUE}  Hardware${NC}"

check "VocalFusion kernel module loaded" \
      "dmesg | grep -i vocalfusion      (rerun ./mark2-hardware-setup.sh if it was never built)" \
      hw_loaded_vocalfusion_module
check "SJ201 capture device in ALSA" \
      "arecord -l shows no sj201 card: check dtoverlay=sj201 in config.txt" \
      alsa_lists_sj201 arecord
check "SJ201 playback device in ALSA" \
      "aplay -l shows no sj201 card: check dtoverlay=sj201 in config.txt" \
      alsa_lists_sj201 aplay
check "TAS5806 amplifier answers on I2C 0x2f" \
      "check dtparam=i2c_arm=on, and that your user is in the i2c group" \
      amp_answers

# The satellite step replaces sj201.service with mark2-audio-init.service.
if systemctl --user is-enabled --quiet mark2-audio-init.service 2>/dev/null; then
    AUDIO_INIT=mark2-audio-init.service
else
    AUDIO_INIT=sj201.service
fi
check "${AUDIO_INIT} succeeded (microphone firmware, amplifier)" \
      "journalctl --user -b -u ${AUDIO_INIT}" \
      user_active "$AUDIO_INIT"

if systemctl is-enabled --quiet mark2-leds.service 2>/dev/null; then
    check "mark2-leds.service running (LED ring)" \
          "sudo journalctl -b -u mark2-leds.service" \
          systemctl is-active --quiet mark2-leds.service
fi

echo ""
echo -e "${BLUE}  Voice satellite${NC}"

LVA_UNIT="${HOME}/.config/systemd/user/lva.service"
if [ -f "$LVA_UNIT" ]; then
    # Check the audio devices LVA is actually told to use.
    LVA_IN=$(lva_device --audio-input-device)
    LVA_OUT=$(lva_device --audio-output-device)

    check "pipewire.service running" \
          "systemctl --user status pipewire" \
          user_active pipewire.service
    check "wireplumber.service running" \
          "systemctl --user status wireplumber" \
          user_active wireplumber.service
    check "PipeWire has LVA's microphone: ${LVA_IN:-not set in lva.service}" \
          "pw-cli list-objects Node | grep node.name      (then: systemctl --user restart pipewire wireplumber)" \
          pw_node "$LVA_IN"
    check "PipeWire has LVA's speaker: ${LVA_OUT:-not set in lva.service}" \
          "pw-cli list-objects Node | grep node.name      (then: systemctl --user restart pipewire wireplumber)" \
          pw_node "$LVA_OUT"
    check "lva.service running" \
          "journalctl --user -b -u lva" \
          user_active lva.service
else
    echo -e "  ${YELLOW}·${NC} lva.service not installed yet: satellite checks skipped"
fi

echo ""
if [ "$FAILED" -eq 0 ]; then
    echo -e "${GREEN}  All checks passed.${NC}"
    echo    "  To try microphone, speaker, LEDs and buttons by hand: ./mark2-hardware-test.sh"
else
    echo -e "${RED}  ${FAILED} check(s) failed.${NC}"
fi
echo ""
[ "$FAILED" -eq 0 ]
