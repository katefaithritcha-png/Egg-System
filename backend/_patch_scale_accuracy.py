# -*- coding: utf-8 -*-
from pathlib import Path
import re

path = Path(r"c:\Egg System\Egg System\firmware\esp32_cam_egg_station\esp32_cam_egg_station.ino")
text = path.read_text(encoding="utf-8", errors="replace")

m = re.search(
    r'    Serial\.printf\("Calibrating %\.0fg[\s\S]*?announceEggRemoved = false;',
    text,
)
if not m:
    raise SystemExit("c50 block not found")

replacement = r'''    Serial.printf("Calibrating %.0fg — keep reference STILL (no hands)…\n", known);
    Serial.println("Formula: factor = restDelta / knownGrams");
    Serial.println("         grams  = restDelta / factor   (same method as egg)");
#if EGG_DEVKIT
    long peak = 0;
    long savedCal = calRestD;
    calRestD = 0;
    long d = sampleRestDelta(48, 1500UL, &peak);
    calRestD = savedCal;
    if (d < 0) {
      Serial.printf("CAL fail — few samples (peak=%ld). Hold %.0fg STILL, c50\n", peak, known);
      return;
    }
    long span = 0;
#else
    delay(1200);
    long dbuf[64];
    int dn = 0;
    long peak = 0;
    long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
    for (int i = 0; i < SCALE_READS; i++) {
      long adc = 0;
      if (!readAdc(&adc) || !hxRawOk(adc) || hxStuck(adc)) { delay(55); continue; }
      long dd = adc - zero; if (dd < 0) dd = -dd;
      if (dd > peak) peak = dd;
      if (dd >= 10 && dd <= 200 && dn < 64) dbuf[dn++] = dd;
      delay(55);
    }
    if (dn < 8) {
      Serial.printf("CAL fail — only %d samples (peak=%ld). Hold %.0fg STILL, c50\n", dn, peak, known);
      return;
    }
    long d = softCalD(dbuf, dn);
    long span = softTrimSpanD(dbuf, dn);
#endif
    if (d < 5 || d > 150) {
      Serial.printf("CAL fail — d=%ld unstable (peak=%ld). Rest %.0fg gently, c50\n", d, peak, known);
      return;
    }
    if (d < EGG_CAL_MIN_D) {
      Serial.printf("CAL REJECTED d=%ld — too soft (need rest d>=%ld)\n", d, EGG_CAL_MIN_D);
      Serial.println("Check mount/wiring before more software tweaks");
      return;
    }
    if (d < 18) {
      Serial.printf("WARNING: soft cal d=%ld — fix mount air-gap for better accuracy\n", d);
    }
    factor = (float)d / known;
    if (factor < FACTOR_MIN) factor = FACTOR_MIN;
    if (factor > FACTOR_MAX) factor = FACTOR_MAX;
    gPerCount = 1.0f / factor;
#if EGG_DEVKIT
    calRestD = d;
    calKnownG = known;
#endif
    scale.set_scale(factor);
    saveFactor();
    float shown = serialGramsFromD(d);
    Serial.println("========== CALIBRATION OK ==========");
    Serial.printf("Known weight:        %.1f g\n", known);
    Serial.printf("Rest delta (d):      %ld\n", d);
    Serial.printf("factor = d/known:    %.6f\n", factor);
    Serial.printf("Readback:            %.1f g\n", shown);
#if EGG_DEVKIT
    {
      float errPct = pctErrorG(shown, known);
      Serial.printf("%% error:             %.2f %%\n", errPct);
      (void)span;
      if (errPct > 2.0f) Serial.println("WARNING: %%error > 2% — repeat c50 with still reference");
    }
#endif
    Serial.println("Sizes: S45-55 M55-60 L60-70 J70-100");
    Serial.println("NEXT: remove weight → t → put egg → egg");
    Serial.println("====================================");
    needIdlePrint = false;
    idleShownOk = true;
    eggSession = false;
    eggSessionAt = 0;
    eggSeenHits = 0;
    weightShown = false;
    eggResultPrinted = false;
    announceEggRemoved = false;'''

text = text[: m.start()] + replacement + text[m.end() :]

text = text.replace(
    """      if (dEmaAbs < 10.0f && dNow < 12) {
        Serial.printf("Post-GATE tare (quiet dEMA=%.0f)\\n", dEmaAbs);
        tareMedianNow("post-gate");
        dEmaAbs = 0;
      } else {
        Serial.printf("Skip post-GATE tare (residual dEMA=%.0f) — type t on empty\\n",
                      dEmaAbs);
      }""",
    """      // Never auto-tare after GATE — that doubled the next egg (~50→100g).
      Serial.println("Pad settle — type t on empty if grams look wrong");""",
)

# Also match without escaped newlines in source
old_pg = """      if (dEmaAbs < 10.0f && dNow < 12) {
        Serial.printf("Post-GATE tare (quiet dEMA=%.0f)\\n", dEmaAbs);
        tareMedianNow("post-gate");
        dEmaAbs = 0;
      } else {
        Serial.printf("Skip post-GATE tare (residual dEMA=%.0f) — type t on empty\\n",
                      dEmaAbs);
      }"""
# Real file has actual newlines
idx = text.find("Post-GATE tare (quiet dEMA=")
if idx < 0:
    idx = text.find("Skip post-GATE tare")
if idx > 0:
    # replace surrounding if/else block
    block_start = text.rfind("if (dEmaAbs < 10.0f", 0, idx)
    if block_start < 0:
        block_start = text.rfind("if (dEmaAbs", 0, idx)
    block_end = text.find("}", text.find("}", idx) + 1) + 1
    if block_start > 0 and block_end > block_start:
        text = (
            text[:block_start]
            + 'Serial.println("Pad settle — type t on empty if grams look wrong");\n'
            + text[block_end:]
        )
        print("post-gate tare disabled")
else:
    print("post-gate block not found (may already be patched)")

# Auto-weigh: lock with settled median burst instead of EMA average
old_auto = """    if ((readyPrint || forcePrint) && restSampleN >= needRest) {
      if (commitEggResult(restSampleSum / (float)restSampleN)) {
        restSampleN = 0;
        restSampleSum = 0;
#if EGG_DEVKIT
        servoResumePulses();
#endif
      }
    }
    if (!weightShown && !eggResultPrinted && bendAge >= giveUpMs) {
      // Prefer best resting sample even if count is short (soft under-read).
      float tryG = (restSampleN > 0)
          ? (restSampleSum / (float)restSampleN)
          : sessionBestRestG;
      if (tryG < minSampleG && sessionBestRestG >= minSampleG) {
        tryG = sessionBestRestG;
      }
      if (tryG >= minSampleG) {
        commitEggResult(tryG);
#if EGG_DEVKIT
        servoResumePulses();
#endif
      }"""

new_auto = """    if ((readyPrint || forcePrint) && restSampleN >= needRest) {
#if EGG_DEVKIT
      // Accurate lock: same settled median burst as Serial "egg" / c50.
      long peakB = 0;
      long dLock = sampleRestDelta(40, 600UL, &peakB);
      float lockG = (dLock >= 12) ? serialGramsFromD(dLock) : (restSampleSum / (float)restSampleN);
      if (commitEggResult(lockG)) {
        restSampleN = 0;
        restSampleSum = 0;
        servoResumePulses();
      }
#else
      if (commitEggResult(restSampleSum / (float)restSampleN)) {
        restSampleN = 0;
        restSampleSum = 0;
      }
#endif
    }
    if (!weightShown && !eggResultPrinted && bendAge >= giveUpMs) {
#if EGG_DEVKIT
      long peakB = 0;
      long dLock = sampleRestDelta(40, 400UL, &peakB);
      float tryG = (dLock >= 12) ? serialGramsFromD(dLock) : sessionBestRestG;
#else
      float tryG = (restSampleN > 0)
          ? (restSampleSum / (float)restSampleN)
          : sessionBestRestG;
#endif
      if (tryG < minSampleG && sessionBestRestG >= minSampleG) {
        tryG = sessionBestRestG;
      }
      if (tryG >= minSampleG) {
        commitEggResult(tryG);
#if EGG_DEVKIT
        servoResumePulses();
#endif
      }"""

if old_auto in text:
    text = text.replace(old_auto, new_auto)
    print("auto-weigh lock patched")
else:
    print("WARN: auto-weigh block not exact match")

text = text.replace("FW 2026-10-31m C50-RATIO", "FW 2026-10-31n ACCURATE")
text = text.replace("FW 2026-10-31k MEDIAN-WEIGH", "FW 2026-10-31n ACCURATE")

# Remove orphaned servoPause before c50 if still present
text = text.replace(
    """#if EGG_DEVKIT
    if (scaleMotionBusy()) {
      Serial.println("Scale busy (servo moving) — wait, then c50");
      return;
    }
    servoPausePulses();
#endif
    Serial.printf("Calibrating %.0fg""",
    """#if EGG_DEVKIT
    if (scaleMotionBusy()) {
      Serial.println("Scale busy (servo moving) — wait, then c50");
      return;
    }
#endif
    Serial.printf("Calibrating %.0fg""",
)

path.write_text(text, encoding="utf-8")
print("OK", path)
print("ACCURATE", "ACCURATE" in text)
print("sampleRestDelta cal", text.count("sampleRestDelta(48, 1500UL"))
print("sampleRestDelta auto", text.count("sampleRestDelta(40,"))
