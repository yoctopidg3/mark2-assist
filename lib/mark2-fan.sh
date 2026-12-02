#!/usr/bin/env bash
# Mark II fan: on/off by CPU temperature, driving GPIO13 as a plain pin.
# The SJ201 fan is active-low: pin low = fan on, pin high = fan off.
# Replaces the kernel pwm-fan overlay, which shares the PWM block with the
# LED ring (GPIO12) and corrupts its data stream.
ON_C=${ON_C:-55}     # fan on at or above this (deg C)
OFF_C=${OFF_C:-45}   # fan off at or below this
PIN=13
fan_on()  { pinctrl set $PIN op dl; }
fan_off() { pinctrl set $PIN op dh; }
trap 'fan_on; exit 0' TERM INT   # fail safe: leave the fan running
state=""
while :; do
  t=$(( $(cat /sys/class/thermal/thermal_zone0/temp) / 1000 ))
  if   [ "$t" -ge "$ON_C" ]  && [ "$state" != on ];  then fan_on;  state=on;  echo "fan on  (${t}C)"
  elif [ "$t" -le "$OFF_C" ] && [ "$state" != off ]; then fan_off; state=off; echo "fan off (${t}C)"
  elif [ -z "$state" ]; then fan_on; state=on; echo "fan on  (${t}C, between thresholds at start)"
  fi
  [ -n "$ONCE" ] && exit 0
  sleep 5
done
