# SMARTSORT — OV5640 Camera Optimization, Profiles & Hardware Safety

Firmware: `esp32_cam_egg_station.ino` (`FW 2026-11-24cam`, OV5640 5MP profile).  
Board target: **AI Thinker ESP32-CAM** (`esp32:esp32:esp32cam`, 4 MB Flash, 4 MB Quad PSRAM, ESP32 Arduino Core 3.3.12).

## 1. Sensor Verification (Expected PID: `0x5640`)

`camIdentifySensor()` reads `sensor_t.id.PID` directly over SCCB (`0x3C`) at boot and compares it against `CAM_EXPECTED_PID` (`0x5640`):

- **Match (`PID == 0x5640`)**: Applies the complete OV5640 hardware-JPEG configuration and logs readback verification for every control.
- **Mismatch (`PID != 0x5640`)**: Prints a prominent **WARNING: CAMERA SENSOR PID MISMATCH** banner on Serial and reports `"pidMatch":false` on `GET /sensor` instead of silently writing OV5640 registers. Legacy GC2145/M21-45 (`0x2145`) is retained solely as an explicit fallback if an older sensor is swapped in.

## 2. Active OV5640 Image Quality Settings

Configured in `esp32_cam_egg_station.ino` and `build_opt.h` for controlled diffused LED egg inspection (`Clean` / `Cracked` / `Dirty`):

| Parameter | Value | Driver Call / Register | Notes |
|---|---|---|---|
| Brightness | `+1` | `s->set_brightness(s, 1)` | Balanced eggshell mid-tones |
| Contrast | `+1` | `s->set_contrast(s, 1)` | Enhances hairline cracks & dirt edge separation |
| Saturation | `0` | `s->set_saturation(s, 0)` | Neutral shell colour for accurate Dirty detection |
| Sharpness | `+2` | `s->set_sharpness(s, 2)` | In-sensor OV5640 acuity (no digital crack fabrication) |
| Denoise | `0` | `s->set_denoise(s, 0)` | Off so hairline cracks are never smeared |
| JPEG Quality | `10` | `cfg.jpeg_quality = 10` & `s->set_quality(s, 10)` | Crisp detail, ~15–28 KB/frame @ SVGA |
| White Balance | Enabled (`1`) | `s->set_whitebal(s, 1)` | Automatic white balance |
| AWB Gain | Enabled (`1`) | `s->set_awb_gain(s, 1)` + `wb_mode = 0` | Consistent shell colour under LED lighting |
| Auto Exposure | Enabled (`1`) | `s->set_exposure_ctrl(s, 1)` | Sensor AEC active at boot |
| Auto Gain Control | Enabled (`1`) | `s->set_gain_ctrl(s, 1)` | Sensor AGC active at boot |
| Exposure Level | `+1` | `s->set_ae_level(s, 1)` | Balanced exposure without clipping white shells |
| Gain Ceiling | `4X` (`0x040`) | Raw `0x3A18=0x00`, `0x3A19=0x40` | **Bypasses `ov5640.c` `set_gainceiling()` enum bug** (where `GAINCEILING_4X=1` writes `0.06X` -> black feed) |
| Night Mode (AEC2) | Off (`0`) | `s->set_aec2(s, 0)` & `0x3A00` bit 2 = 0 | Prevents slow shutter motion blur under LED lighting |
| Antibanding | `60 Hz` | `0x3A00` = `0x22` (bit 5 + `0x02`) | Eliminates 120 Hz AC LED rolling horizontal bands (PH mains) |
| Lens Correction | Enabled (`1`) | `s->set_lenc(s, 1)` | Removes dark corner vignetting |
| Black Pixel Correction | Enabled (`1`) | `s->set_bpc(s, 1)` | Eliminates dead dark specks |
| White Pixel Correction | Enabled (`1`) | `s->set_wpc(s, 1)` | Eliminates hot white specks |
| Raw Gamma | Enabled (`1`) | `s->set_raw_gma(s, 1)` | Smooth highlight roll-off on bright shells |

## 3. Resolution Profiles & PSRAM Allocation

Switchable at runtime via `GET /res?v=vga|svga|xga|uxga|5mp` (on `:81` or `:82`) or Serial `res <name>`:

| Profile | Enum | Resolution | Frame Buffers | Location | Sensor Crop | Notes |
|---|---|---|---|---|---|---|
| `vga` | `FRAMESIZE_VGA` | `640 × 480` | 2 (1 DRAM fallback) | PSRAM | 2×2 binned (`1.30x`) | Fastest / tunnel fallback |
| **`svga`** *(default)* | `FRAMESIZE_SVGA` | **`800 × 600`** | **2** | **PSRAM** | 2×2 binned (`1.30x`) | **Initial default**: crisp cracks + smooth streaming + AI |
| `xga` | `FRAMESIZE_XGA` | `1024 × 768` | 2 | PSRAM | Full native (`1.00x`) | Higher detail on LAN |
| `uxga` | `FRAMESIZE_UXGA` | `1600 × 1200` | 1 | PSRAM | Full native (`1.00x`) | High-res inspection (PSRAM required) |
| `5mp` (`qsxga`) | `FRAMESIZE_5MP` | `2592 × 1944` | 1 | PSRAM | Full native (`1.00x`) | Max OV5640 5MP (guarded: OV5640 + >=3 MB PSRAM; auto-rolls back to SVGA if unstable) |

- OV5640 hardware JPEG skips allocating the legacy M21-45/GC2145 soft-JPEG work buffer (saving 16–48 KB RAM).
- `/jpg` snapshot copy and `/mjpeg` stream buffer allocate from PSRAM first so high-resolution frames never exhaust internal DRAM.

## 4. Endpoints & Serial Commands (Preserved + Extended)

- **Port 81**: `/` (index), `/mjpeg` (live MJPEG stream), `/stream`, `/aec`, `/sensor`, `/antibanding`, `/res`, `/servo`
- **Port 82**: `/jpg` (snapshot for AI backend), `/aec`, `/sensor`, `/antibanding`, `/res`
- **Serial (115200 baud)**: `diag` / `sensor`, `res [vga|svga|xga|uxga|5mp]`, `anti60` / `anti50` / `antiauto` / `antioff`, `auto`, `aec8`..`aec80`, `wifi SSID,PASS`

## 5. AI Thinker ESP32-CAM Pin Map & Power Safety

- Pins: `PWDN=32`, `RESET=-1`, `XCLK=0`, `SIOD=26`, `SIOC=27`, `D0..D7=5,18,19,21,36,39,34,35`, `VSYNC=25`, `HREF=23`, `PCLK=22`, `FLASH_LED=4` (held `LOW`).
- **CRITICAL HARDWARE SAFETY**: Do not power or flash through an overheating `ESP32-CAM-MB` USB-to-serial board. Inspect for shorts (`5V-GND`, `3V3-GND`) with a multimeter, verify the 24-pin OV5640 FPC ribbon orientation and onboard regulators, use a clean **regulated 5 V / >= 2 A** supply on the `5V` and `GND` pins, and use a healthy standalone 3.3 V-logic FTDI/CP2102 adapter for flashing if the MB board's CH340 chip overheats.
