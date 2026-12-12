#!/usr/bin/env python3
"""Mark II active self-test: speaker, microphones, fan, LED ring, camera.

No questions asked. The speaker plays three short tones and the microphones
must hear them; the fan is switched on and the microphones must hear it get
louder; the LED ring is driven and the PWM block checked for the fan-overlay
conflict; the camera takes one frame that must not be blank.

Run through ./install.sh --selftest, which first stops PipeWire and LVA so
the raw ALSA devices are free. Needs passwordless sudo for the LED ring
(/dev/mem, GPIO) and the fan/LED system services.

Exit status 0 only if nothing FAILed. --json FILE also writes the results.
Thresholds are deliberately loose; tune them with the numbers it prints.
"""
import argparse, json, math, mmap, os, struct, subprocess, sys, tempfile, time, wave

MIC = os.environ.get("MARK2_MIC", "plughw:CARD=sj201,DEV=1")
SPK = os.environ.get("MARK2_SPK", "plughw:CARD=sj201,DEV=0")
RATE = 16000
TONES = (600, 1500, 3000)            # Hz, each TONE_S long after LEAD_S of silence
LEAD_S, TONE_S = 1.0, 0.6
TONE_MIN_DB = 15                     # tone must beat the silent baseline by this
FAN_MIN_DB = 3                       # fan-on low band must beat fan-off by this
FAN_PIN = 13                         # SJ201 fan, active-low

results = []
def report(name, status, detail=""):
    results.append({"test": name, "status": status, "detail": detail})
    print(f"  {status:4}  {name}" + (f": {detail}" if detail else ""), flush=True)

def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)

# --- audio helpers -----------------------------------------------------------
def read_wav(path):
    """Mono float samples (first channel) and per-channel RMS."""
    with wave.open(path) as w:
        n, ch, raw = w.getnframes(), w.getnchannels(), w.readframes(w.getnframes())
    s = struct.unpack(f"<{n * ch}h", raw)
    chans = [s[c::ch] for c in range(ch)]
    rms = [math.sqrt(sum(x * x for x in c) / max(len(c), 1)) for c in chans]
    return [x / 32768 for x in chans[0]], rms

def goertzel_db(x, freq):
    """Power of one frequency in x, in dB (arbitrary reference)."""
    k = 2 * math.cos(2 * math.pi * freq / RATE)
    s1 = s2 = 0.0
    for v in x:
        s1, s2 = v + k * s1 - s2, s1
    p = s1 * s1 + s2 * s2 - k * s1 * s2
    return 10 * math.log10(p / len(x) + 1e-12)

def band_db(x, lo, hi, step=20):
    """Summed power over lo..hi Hz, in dB."""
    return 10 * math.log10(sum(10 ** (goertzel_db(x, f) / 10) for f in range(lo, hi + 1, step)))

def write_tones(path):
    frames = [0.0] * int(LEAD_S * RATE)
    for f in TONES:
        n = int(TONE_S * RATE)
        frames += [0.3 * math.sin(2 * math.pi * f * i / RATE) * min(1, i / 400, (n - i) / 400)
                   for i in range(n)]
    frames += [0.0] * int(0.3 * RATE)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(b"".join(struct.pack("<h", int(v * 32767)) for v in frames))
    return len(frames) / RATE

def record(path, seconds):
    return subprocess.Popen(["arecord", "-q", "-D", MIC, "-r", str(RATE), "-f", "S16_LE",
                             "-c", "2", "-d", str(math.ceil(seconds)), path],
                            stderr=subprocess.PIPE, text=True)

def analyse_tones(x):
    """dB margin of each tone over the same frequency in the silent lead-in."""
    base = x[int(0.2 * RATE):int((LEAD_S - 0.1) * RATE)]
    out = {}
    for i, f in enumerate(TONES):
        a = int((LEAD_S + i * TONE_S + 0.1) * RATE)
        seg = x[a:a + int((TONE_S - 0.2) * RATE)]
        out[f] = goertzel_db(seg, f) - goertzel_db(base, f)
    return out

# --- tests -------------------------------------------------------------------
def test_mic_and_speaker(tmp):
    tone, rec = os.path.join(tmp, "tone.wav"), os.path.join(tmp, "loop.wav")
    length = write_tones(tone)
    r = record(rec, length + 0.5)
    time.sleep(0.3)                                  # let capture start first
    play = run(["aplay", "-q", "-D", SPK, tone])
    r.wait()
    if r.returncode:
        report("Microphone capture", "FAIL", f"arecord on {MIC}: {r.stderr.strip()[:120]}")
        report("Speaker to microphone", "FAIL", "no recording")
        return
    x, rms = read_wav(rec)
    if max(rms) < 1:
        report("Microphone capture", "FAIL", f"digital silence (RMS {rms})")
    elif max(rms) > 30000:
        report("Microphone capture", "FAIL", f"clipping (RMS {[round(v) for v in rms]})")
    else:
        report("Microphone capture", "PASS", f"RMS per channel {[round(v) for v in rms]}")
    if play.returncode:
        report("Speaker to microphone", "FAIL", f"aplay on {SPK}: {play.stderr.strip()[:120]}")
        return
    margins = analyse_tones(x)
    detail = ", ".join(f"{f} Hz +{m:.0f} dB" for f, m in margins.items())
    report("Speaker to microphone", "PASS" if min(margins.values()) >= TONE_MIN_DB else "FAIL", detail)

def fan(on):
    run(["sudo", "pinctrl", "set", str(FAN_PIN), "op", "dl" if on else "dh"])

def test_fan(tmp):
    """The fan has no tachometer, so listen to it."""
    levels = {}
    for state in (False, True):
        fan(state); time.sleep(2.5)                  # spin up / run down
        path = os.path.join(tmp, f"fan{int(state)}.wav")
        r = record(path, 2); r.wait()
        if r.returncode:
            report("Fan", "FAIL", f"arecord: {r.stderr.strip()[:120]}"); return
        levels[state] = band_db(read_wav(path)[0], 60, 600)
    fan(False)
    gain = levels[True] - levels[False]
    report("Fan", "PASS" if gain >= FAN_MIN_DB else "FAIL",
           f"60-600 Hz +{gain:.1f} dB with fan on (want {FAN_MIN_DB})")

LED_SNIPPET = r"""
import mmap, os, struct, time, neopixel
from adafruit_blinka.microcontroller.bcm283x.pin import D12
fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
m = mmap.mmap(fd, 4096, mmap.MAP_SHARED, mmap.PROT_READ, offset=0xFE20C000)
px = neopixel.NeoPixel(D12, 12, brightness=0.3, auto_write=False, pixel_order=neopixel.GRB)
for c in ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)):
    px.fill(c); px.show(); time.sleep(0.7)
print(hex(struct.unpack_from("<I", m, 0x20)[0]))
px.fill((0, 0, 0)); px.show(); px.deinit()
"""

def test_leds():
    """Nothing can see the ring, so check what breaks it: the fan overlay sharing
    the PWM block (RNG2 0x960, only LED 0 lit), onboard audio, old gpiod."""
    cfg = open("/boot/firmware/config.txt").read()
    bad = [l for l in cfg.splitlines() if "pwm-fan" in l and not l.lstrip().startswith("#")]
    if bad:
        report("LED ring: no PWM fan overlay", "FAIL", bad[0])
    if "dtparam=audio=off" not in cfg:
        report("LED ring: onboard audio off", "WARN", "dtparam=audio=off missing from config.txt")
    r = run(["sudo", "python3", "-c", LED_SNIPPET], timeout=30)
    if r.returncode:
        report("LED ring", "FAIL", r.stderr.strip().splitlines()[-1][:160] if r.stderr else "failed")
        return
    rng2 = r.stdout.strip()
    report("LED ring", "FAIL" if rng2 == "0x960" else "PASS",
           f"drove red/green/blue/white; PWM RNG2 {rng2}" + (" (fan overlay active)" if rng2 == "0x960" else ""))

def test_camera(tmp):
    path, w, h = os.path.join(tmp, "cam.yuv"), 640, 480
    r = run(["rpicam-still", "-n", "--immediate", "-t", "1", "--encoding", "yuv420",
             "--width", str(w), "--height", str(h), "-o", path], timeout=30)
    if r.returncode or not os.path.exists(path):
        last = (r.stderr.strip().splitlines() or ["no output"])[-1]
        report("Camera", "FAIL", last[:160]); return
    y = open(path, "rb").read(w * h)[::7]            # luma plane, sampled
    mean = sum(y) / len(y)
    sd = math.sqrt(sum((v - mean) ** 2 for v in y) / len(y))
    ok = 3 < mean < 252 and sd > 2
    report("Camera", "PASS" if ok else "FAIL", f"{w}x{h} frame, luma mean {mean:.0f}, sd {sd:.1f}")

# --- main --------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", help="also write results here")
    ap.add_argument("--skip", default="", help="comma list: audio,fan,leds,camera")
    a = ap.parse_args()
    skip = set(filter(None, a.skip.split(",")))
    stopped = [u for u in ("mark2-fan.service", "mark2-leds.service")
               if run(["systemctl", "is-active", "--quiet", u]).returncode == 0]
    if stopped:
        run(["sudo", "systemctl", "stop", *stopped])
    try:
        with tempfile.TemporaryDirectory() as tmp:
            if "audio" not in skip: test_mic_and_speaker(tmp)
            if "fan" not in skip: test_fan(tmp)
            if "leds" not in skip: test_leds()
            if "camera" not in skip: test_camera(tmp)
    finally:
        if stopped:
            run(["sudo", "systemctl", "start", *stopped])   # fan service fails safe: on
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"time": time.strftime("%FT%T%z"), "results": results}, f, indent=1)
    failed = [r for r in results if r["status"] == "FAIL"]
    print(f"\n  {len(results) - len(failed)}/{len(results)} passed" if not failed
          else f"\n  {len(failed)} FAILED: " + ", ".join(r["test"] for r in failed))
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
