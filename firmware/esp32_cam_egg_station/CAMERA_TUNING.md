# SMARTSORT — camera quality, lighting and sensor notes

Firmware: `esp32_cam_egg_station.ino` (FW 2026-11-24cam).

## 1. What sensor is actually installed?

The code **does not assume** the sensor model any more. `camIdentifySensor()` reads
`sensor_t.id.PID` at every camera init and applies a matching profile:

| PID | Sensor | JPEG path | Streaming size selected at boot | Exposure default |
|-----|--------|-----------|---------------------------------|------------------|
| `0x26` (`0x2642` with VER) | OV2640 | Hardware JPEG, quality 10 | SVGA 800x600 first; VGA fallback (tunnel/no PSRAM) | Sensor AEC/AGC auto, AE level -2, gain ceiling 2X |
| `0x3660` | OV3660 | Hardware JPEG, quality 10 | SXGA 1280x1024 if the FPS probe passes, else SVGA/VGA | Sensor AEC/AGC auto, AE level -2, gain ceiling 2X |
| `0x5640` | OV5640 | Hardware JPEG, quality 10 | SVGA 800x600 primary; VGA fallback. SXGA is not probed by default to protect stream FPS | Sensor AEC/AGC auto, **night AEC2 on**, **AE level +2**, brightness 0, sharpness 1, **16X ceiling via raw register** (see §2) |
| `0x2145` / `0x2155` | GC2145 clone | **Software** RGB565 -> JPEG, Q20 LAN / Q30 tunnel | QVGA 320x240 only | Manual/host closed loop (proven stable) |
| other | unknown | Conservative fallback | HW: SVGA or fallback; soft: QVGA | Conservative |

The previous module was the **RHYX M21-45 / GC2145 clone** (PID `0x2145`), which
has **no hardware JPEG** and was limited to soft RGB565 QVGA 320x240. The installed
module is now an **OV5640 5MP** (PID `0x5640`), which does have hardware JPEG.
The firmware handles both without a code edit.

Verify on the real board after flashing:

```text
Serial:  Sensor PID=0x5640 VER=0x.. name=OV5640 hwJpeg=true
HTTP:    GET http://<cam-ip>:82/sensor
         {"pid":"0x5640","pidName":"OV5640","frame":"800x600","hwJpeg":true,...}
Heartbeat: sensorPid / sensorName / sensorFrame are included in /api/status.
```

If the PID is `0x26`/`0x2642` (OV2640) or `0x3660`, the matching hardware-JPEG
profile is selected automatically. If it is still `0x2145`, the old soft-QVGA
profile is used and the OV5640 module was not detected.

## 1a. OV5640 wiring and board compatibility

The OV5640 24-pin DVP ribbon module is **pin-compatible with the AI Thinker
ESP32-CAM 24-pin FFC socket**, so no GPIO pin numbers changed in the firmware.
The existing AI Thinker pin map is kept exactly:

| Signal | ESP32 GPIO | Notes |
|--------|------------|-------|
| PWDN | 32 | Active high; firmware drives it LOW during capture |
| RESET | -1 | Not used on the standard AI Thinker module |
| XCLK | 0 | 20 MHz in firmware; OV5640 driver generates its own PCLK |
| SCCB SDA (SIOD) | 26 | Sensor control bus |
| SCCB SCL (SIOC) | 27 | Sensor control bus |
| D0..D7 | 5, 18, 19, 21, 36, 39, 34, 35 | 8-bit DVP data bus |
| VSYNC | 25 | Frame sync |
| HREF | 23 | Line sync |
| PCLK | 22 | Pixel clock |

The driver probes OV5640 at SCCB address `0x3C` (`0x78 >> 1`), while the old
OV2640 uses `0x30`; the installed camera driver already knows both, so no manual
address override is needed.

**Power warning:** bare OV5640 modules are designed around AVDD ~2.8 V, DOVDD
~1.8 V and DVDD ~1.5 V. Many cheap modules rely on the carrier/regulator to
provide those rails. The AI Thinker board is a 3.3 V DVP host; some bare OV5640
modules run hot or draw excess current there. Use an OV5640 module sold as
ESP32-CAM compatible (onboard regulators / level tolerant IO), feed the board
from a stable **5 V / >=2 A** supply, and check module temperature after 30 s. If the
module gets too hot to touch or the image is unstable, power it down and use a
module with the correct onboard regulation rather than changing firmware pins.

Re-seat the ribbon cable with the gold contacts fully inside the socket and the
latch closed. Orientation is the same as the M21-45 ribbon, but do not assume the
old sensor alignment is still sharp; focus at the egg plane mechanically.

## 2. Image-quality decisions and why

- **Highest stable, not highest possible.** At init, each HW JPEG candidate is
  measured with `camFrameRateProbe()`. A mode that cannot sustain
  `CAM_MIN_PROBE_FPS` (6 FPS) is rejected and the next smaller frame size is used.
  All builds use `CAMERA_GRAB_LATEST` so no stale frame is streamed.
  High-res modes are init-time candidates only; frame buffers are allocated at
  the correct size instead of being resized after `esp_camera_init()`. A cheap
  QVGA RGB565 discovery init reads the PID first, so OV5640 boots directly at
  SVGA while only OV3660 attempts SXGA.
- **JPEG quality:** HW Q10 (0 = best, 63 = worst) preserves hairline cracks.
  Soft path Q20 on LAN, Q30 on the TLS tunnel; after three slow 2-second windows
  on LAN it degrades once to Q26 to keep MJPEG smooth. No artificial sharpening.
- **Sharpness:** mild in-sensor level 1 on OV sensors (including OV5640), 0 on GC2145.
  This is not a digital filter and cannot invent crack pixels.
- **Contrast / saturation:** contrast 1, saturation 0 (neutral) keeps brown dirt
  distinguishable and avoids halos around shell edges.
- **Brightness / AE:** OV2640/OV3660 keep brightness -2 plus AE level -2 and a 2X
  gain ceiling for LED-glare headroom. OV5640 uses **brightness 0 + AE level +2**:
  its driver maps AE -2 to a 35/255 AEC target, so the old negative bias made the
  Live feed black. AE +2 targets 75/255 and SDE stays neutral. GC2145 keeps its
  proven host AEC loop.
- **OV5640 low-light compensation:** `set_aec2(1)` is enabled for OV5640. In the
  installed esp32-camera driver this is explicitly the **night mode** control
  (`0x3A00` bit 2), allowing longer AEC integration in dim light. It was
  previously hard-disabled, which blocked low-light compensation. The previous
  firmware also explicitly disabled this for all sensors; other sensors keep the
  old behaviour. If fast-moving eggs show motion blur, build with
  `-DCAM_OV5640_AEC2=0` and improve lighting instead.
- **OV5640 gain ceiling (critical):** do **not** call `set_gainceiling()` on
  OV5640. The bundled esp32-camera `ov5640.c` writes the `gainceiling_t` enum
  ordinal (0..6) directly to 10-bit register 0x3A18/0x3A19, so `GAINCEILING_4X`
  (enum value 1) becomes a 0.06X ceiling and the sensor cannot apply gain — the
  image is black. The firmware writes the correct 6.4-bit value instead:
  0x3A18=0x01, 0x3A19=0x00 (**16.0X**). Stock is 0x0F8 (15.5X); the earlier 8X
  value was half as sensitive as stock. OV2640 maps the enum correctly and is
  unchanged.
- **OV5640 register ordering:** `set_framesize()` and `set_res_raw()` reload
  sensor tables, so the full exposure profile is applied **after** the final
  frame-size/crop selection and re-applied after the post-crop checks. This
  stops the crop path from silently resetting AEC2, AE level or gain ceiling.
- **OV5640 manual overrides:** Serial `aecNN` and `GET /aec?v=NN` set manual
  exposure but leave **AGC automatic** on OV5640. Forcing `agc_gain=0` here made
  the override darker than auto. `auto` restores sensor AEC/AGC. A heartbeat
  `"aec"` value is now ignored unless the sensor is a known GC2145 or an unknown
  sensor actually using the soft-JPEG path; PID discovery failure can no longer
  force an OV5640 into low manual exposure.
- **Noise / artefacts:** BPC, WPC, raw GMA and lens correction are on. OV2640
  denoise stays **off** (it can smear cracks); OV3660 uses gentle denoise 1.
  OV5640 also keeps denoise off so hairline cracks are not smeared.
- **White balance:** automatic (`set_whitebal=1`, `set_awb_gain=1`, `wb_mode=0`
  auto) on every sensor.
- **Frame buffers:** 2 PSRAM frame buffers only for HW JPEG, 1 elsewhere;
  `fb_location=PSRAM` whenever PSRAM is present. The JPEG ring and stream copy
  also prefer PSRAM so internal DMA/SSL memory is not exhausted.
- **AI compatibility:** the module still receives a plain JPEG (RGB content, no
  overlays) on the same `:82/jpg` endpoint and the same POST frame path. Size is
  fixed for a boot session; the laptop letterboxes it to the YOLO input size.
  Clean / Crack / Dirty label order and model files are untouched.

To override the safe defaults at build time, add defines in `build_opt.h`, e.g.:

```text
-DCAM_HW_FRAME_SIZE_OV2640=FRAMESIZE_VGA
-DCAM_HW_FRAME_SIZE_OV3660=FRAMESIZE_SVGA
-DCAM_MIN_PROBE_FPS=8
-DCAM_SOFT_JPEG_Q=24
```

## 3. Lighting and focus (physical, not firmware)

1. **Light source:** high-CRI (CRI > 90), 5000–6500 K white LED panel/bar,
   flicker-free (constant-current driver). Avoid cheap PWM-dimmed LEDs; they
   cause rolling bands in the rolling-shutter image.
2. **Geometry:** two diffused bars at 30–45 degrees off the camera axis, aimed at
   the egg, not at the lens. A white diffuser or tracing paper removes the small
   specular dot that hides cracks. Polarising film on the LEDs helps further.
3. **Light coverage vs camera distance:** the illuminated patch at the egg plane
   must cover the whole egg plus ~20% margin. A small/point lamp makes the centre
   bright and the sides of the frame black; no AE/gain setting can recover pixels
   that receive no light. If the egg looks too small, move the CAM closer and
   **refocus at the egg plane**, or widen/raise/diffuse the lamp so its footprint
   matches the camera FOV. The firmware now also applies an OV5640 sensor-level
   center crop (default 1.30x, see §5) which removes the dark edges before JPEG
   encoding. `LIVE_ZOOM_PCT > 100` is an additional laptop-side crop and is not
   needed for this; it re-encodes JPEG and can shift servo/detection FOV.
4. **Background:** matte dark grey/black conveyor behind the egg gives the
   egg-segmentation code strong contrast without increasing exposure.
5. **Consistency:** enclose the imaging station so room daylight cannot change
   the white balance. Let AWB settle for ~1 s after power-up before grading.
6. **Focus:** the ESP32-CAM module ships with a fixed-focus M12 lens. Focus once
   at the egg plane: loosen the lens holder, turn slowly until a fine crack or
   printed text at egg distance is sharp, then lock it with a small amount of
   nail polish/threadlocker. This Arduino ESP32 build does **not** define
   `CONFIG_CAMERA_AF_SUPPORT`, so even an OV5640 autofocus lens cannot be driven
   from firmware here - focus remains mechanical. OV5640 zoom is done with the
   sensor window (`set_res_raw`), not fake `set_reg` zoom; the reported heartbeat
   `zoom` lets the backend keep servo thresholds aligned with the cropped FOV.
7. **Exposure check:** capture a clean white egg. The shell should be light grey,
   not pure white. If the histogram is clipped, either increase LED diffusion /
   lower LED current, or use Serial `aec8`..`aec80` (lower = darker) on the CAM.
   Serial `auto` restores sensor AEC/AGC.
8. **Verification:** compare `GET :82/jpg` with a phone photo of the same egg;
   cracks must be visible in both, and dirty shell tones must match.

## 4. Serial / HTTP controls kept intact

- `auto` — sensor AEC/AGC automatic (with AE bias + gain ceiling).
- `aec8` .. `aec80` — manual fixed exposure.
- `GET /aec?v=12` — explicit override; works on every sensor.
- Heartbeat `{"aec":12}` — accepted for backward compatibility, but applied only
  on the GC2145 soft-JPEG path. OV5640/OV2640/OV3660 stay on sensor AEC/AGC so the
  laptop metering loop cannot silently force them into manual exposure. The
  heartbeat still carries sensorPid / sensorName / sensorFrame / hwJpeg unchanged.
- `GET :81/mjpeg`, `GET :82/jpg`, Wi-Fi setup, Firebase/Cloudflare heartbeat —
  unchanged.

## 5. OV5640 sensor crop / zoom

The OV5640 driver **does** support a real center crop through `set_res_raw()`.
Older firmware incorrectly treated this as a no-op and always streamed the full
4:3 sensor FOV, which made the egg look distant and left unlit frame edges black.

At init, after the FPS probe passes, `zoomCameraIn()` applies a centered OV5640
window and keeps the same 800x600 / 640x480 output size. Default:

```text
CAM_OV5640_ZOOM = 1.30     // keep ~77% of each dimension
```

Expected Serial:

```text
CAM profile OV5640 bright=0 contrast=1 sharp=1 denoise=0 AE=1 gainCap=3 AGCmanual=0 exposure=auto
CAM OV5640 gain ceiling 0x0F8=15.5X nightAEC2=0 (readback 0x3A18=0 0x3A19=248)
CAM OV5640 crop 1.30x out=800x600 win=(302,224)-(2319,1725) FOV=full->77% heartbeat zoom=1.30
CAM OV5640 exposure re-applied after sensor window
Camera OK JPEG-SVGA-PSRAM zoom=1.30 ...
```

The zoom factor is reported in the heartbeat and `GET :82/sensor` as `zoom`, so
`live_inspection_backend.py` scales its servo/position thresholds with
`_zoom_u()`. If the crop fails or drops below the FPS floor, the firmware restores
the full FOV and reports `zoom=1.00`.

Tune it in `build_opt.h`. The committed file is the **mixed sunlight + LED**
stabilisation profile:

```text
-DCAM_OV5640_AEC2=0             // night exposure OFF (stops AWB/exposure hunting)
-DCAM_OV5640_AE_LEVEL=1         // lower AEC target than the original +2
-DCAM_OV5640_WB_MODE=1          // fixed daylight WB; 0=auto, 3=office/LED
-DCAM_OV5640_GAIN_CEILING_RAW=0x0F8  // stock 15.5X
-DCAM_OV5640_ZOOM=1.30f         // keep ~77% FOV
```

Other useful values:

```text
-DCAM_OV5640_WB_MODE=3          // use if the lamp is cool-white LED, not sun
-DCAM_OV5640_ZOOM=1.15          // safer, wider FOV
-DCAM_OV5640_ZOOM=1.50          // closer egg, narrower FOV
-DCAM_OV5640_ZOOM=1.0           // disable sensor crop
-DCAM_OV5640_AEC2=1             // restore night exposure for very dark rooms
-DCAM_OV5640_GAIN_CEILING_RAW=0x100  // restore 16X low-light ceiling
```

Only OV5640 4:3 modes are cropped; OV2640/OV3660/GC2145 are unchanged.

## 6. Low-light validation checklist

After flashing, confirm in this order:

1. `Sensor PID=0x5640 ... name=OV5640 hwJpeg=true` — otherwise the wrong
   profile is active; check ribbon seating/power before changing exposure.
2. `CAM profile OV5640 ... AE=1 gainCap=3 ... exposure=auto` and the raw ceiling
   readback line. `gainCap=3` is only the driver enum label; the next line is
   authoritative because it shows the actual raw registers (currently 15.5X).
   If it reports `exposure=manual`, send Serial `auto`; a stale
   manual `aecNN` from an earlier session persists by design.
3. `GET http://<cam-ip>:82/sensor` should report `pidName:"OV5640"`,
   `frame:"800x600"`, `hwJpeg:true`, `exposure:"auto"`, `zoom:1.30`.
4. Compare `GET http://<cam-ip>:82/jpg` directly in a browser. If that JPEG is
   bright but the dashboard is dark, the problem is backend display/enhancement,
   not the camera firmware.
5. If both are dark, check that the external LED footprint covers the whole egg
   plus ~20% margin, the lamp is not aimed into the lens, the supply is a stable
   5 V / >=2 A, and the lens is focused at the egg plane. The AI Thinker GPIO 4
   on-board flash LED is deliberately held LOW; it is not an inspection lamp.
