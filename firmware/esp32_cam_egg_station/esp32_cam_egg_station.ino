/*
 * Egg station â€” ESP32 DevKit on the Goouuu expansion board.
 * The ESP32-CAM only takes the picture. Upload this sketch to the DevKit.
 *
 * POWER â€” two 12V adapters. No MB102. No L298N.
 *   Adapter 1 â†’ LM2596 IN. Set OUT to 5.0V. OUT+ = the five servo reds only.
 *   OUTâˆ’ = the five servo browns, and one wire from OUTâˆ’ to expansion black G.
 *   Adapter 2 â†’ expansion round jack. Jumper beside the jack on 5V.
 *   Expansion pin marked 5V â†’ ESP32-CAM 5V. Expansion black G â†’ ESP32-CAM GND.
 *   Expansion pin marked 3V â†’ HX711 VCC. Both GNDs â†’ expansion black G.
 *   Red V row stays empty. Do not use those red holes for servos, the HX711, or the camera.
 *
 * Yellow S holes on the expansion (one signal each) â€” your station flow:
 *   P13 ENTRANCE (positional horn ï¿½ no IR)
 *      RIGHT ~30ï¿½ then auto back to MIDDLE every stroke.
 *      Never hold continuous 500/2500 spin PWM on P13.
 *   P14 GATE (camera decision from laptop)
 *      Clean â†’ full LEFT; Crack/Dirty â†’ full RIGHT; no egg in camera â†’ MIDDLE.
 *   P32/P33 HX711 load cell â€” weigh only (never moves GATE).
 *   P26 SORT ï¿½ diverter after weigh. Physical bins TOP L?R: SMALL|MEDIUM|LARGE|JUMBO.
 *   Park all horns middle: Serial mid | home | park
 *   P25 PUSH ï¿½ moves ONLY after SORT has aimed the size lane; SORT returns HOME after.
 *   P27 QUALITY Y-diverter â€” Crack LEFT bin1 / Dirty RIGHT bin2 / Clean centers.
 *   S23 already used on your board. P34 stays empty. P17/P18 = old L298N only.
 *
 * Serial (optional cal only): t | c50 | egg | gate | push | sort | qtest | qcrack | qdirty | qmid
 * Servo bench: all | servos | horn  ? moves EVERY horn once (P13/P14/P25/P26/P27)
 * IoT: boot auto-tare ? keep auto-zero until egg on pad ? auto-weigh ? SORT ? PUSH.
 * Crack/Dirty: GATE right into Y; P27 steers Crack?bin1 / Dirty?bin2 (no scale).
 *
 * HX711 1 kg load cell (SMARTSORT egg weigh in grams) ï¿½ NO Serial typing in run:
 *   Module: VCC?expansion 3V | GND?expansion G | DT?GPIO32 | SCK?GPIO33
 *   Cell (this station ï¿½ WHITE/GREEN swapped from common diagrams):
 *           RED?E+ | BLACK?E- | WHITE?A+ | GREEN?A-
 *   Pad bolted only to the free end of the bar ï¿½ must not rub the frame.
 *   Bogde: grams = |raw - tare| / scale_factor
 *   Boot: auto-tare empty ? first egg AUTO-CAL (once) ? next eggs weigh + SORT ? PUSH
 *   Optional fine-tune: empty?t | known 50g?c50
 */

// 1 = station (ENTRANCE/servos/HX711). Upload ONLY to DevKit COM5.
// 0 = picture only. Upload ONLY to ESP32-CAM USB.
// NEVER flash EGG_DEVKIT=1 onto the CAM.
// Workflow: set 1 ? Upload COM5 ? set 0 ? Upload CAM.
// WEIGH FIRST: leave 1 while tuning HX711 / SORT / PUSH (CAM later).
#define EGG_DEVKIT 0
// 1 = 1 kg load cell (egg station). 20 = old 20 kg cell (not used).
#define LOAD_CELL_KG 1
// 1 = HX711 bench only (WiFi OFF). 0 = full online station (WiFi + servos).
// Accuracy test: leave 1, upload, prove the cell, then set back to 0.
#define SCALE_ONLY 0
// 1 = clean CELL FSM (EMPTY?DETECT?SETTLE?WEIGH?RESULT?LIFT). Replaces spaghetti.
#if EGG_DEVKIT && LOAD_CELL_KG == 1 && !SCALE_ONLY
#define USE_CELL_FSM 1
#else
#define USE_CELL_FSM 0
#endif
// Only these Serial lines: current weight ? set zero ? weighing is ready ? weight after increase.
#if USE_CELL_FSM
#define SIMPLE_CELL_UI 1
#else
#define SIMPLE_CELL_UI 0
#endif
// 1 = mute WiFi/GATE/station chatter. SCALE_ONLY = only "current weight" lines.
#if SIMPLE_CELL_UI || SCALE_ONLY
#define SERIAL_WEIGHT_ONLY 1
#else
#define SERIAL_WEIGHT_ONLY 0
#endif
// 1 = no typing: auto-tare empty, fixed factor, egg on pad ? auto-weigh.
// 0 = manual Serial t / c50 / egg (debug only).
#define WEIGH_PAD_FIRST 1
// Keep 1 so boot path stays automatic; SIMPLE UI never waits for typed c50.
#define AUTO_TARE_C50 1
// DevKit online: WiFi ON, farm GATE + /weight. (1 = offline local bench ï¿½ avoid.)
#if EGG_DEVKIT
#define ARDUINO_LOCAL 0
#if SCALE_ONLY
#define GATE_FROM_FARM 0
#else
#define GATE_FROM_FARM 1
#endif
#else
#define ARDUINO_LOCAL 0
#define GATE_FROM_FARM 0
#endif

#include "esp_camera.h"
#include "img_converters.h"
#include "soc/soc.h"
#include "soc/rtc_cntl_reg.h"
#include "driver/gpio.h"
#include "soc/gpio_struct.h"
#include "driver/rtc_io.h"
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <new>
#include "HX711.h"
#include "esp_http_server.h"
#include <sys/socket.h>
#include <sys/select.h>
#include <lwip/sockets.h>
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include <Preferences.h>
#include <stdarg.h>
#include "nvs_flash.h"
#include "mbedtls/platform.h"
#include "secrets.h"

// Serial.flush() blocks the encode loop until the UART drains (slow at 115200).
// Keep logs visible but non-blocking. Set -DEGG_SERIAL_FLUSH=1 in build_opt.h
// if you need synchronous serial output while debugging.
#ifndef EGG_SERIAL_FLUSH
#define EGG_SERIAL_FLUSH 0
#endif
#define EGG_FLUSH() do { if (EGG_SERIAL_FLUSH) { Serial.flush(); } } while (0)

// Cloudflare TLS needs ~2Ã—16KB SSL buffers. Internal DRAM is too fragmented after
// camera/Wiâ€‘Fi, so route mbedTLS calloc into PSRAM (ESP build has PLATFORM_MEMORY).
static void* eggMbedCaloc(size_t n, size_t sz) {
  if (!n || !sz) return nullptr;
  if (n > (SIZE_MAX / sz)) return nullptr;
  void* p = heap_caps_calloc(n, sz, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!p) p = heap_caps_calloc(n, sz, MALLOC_CAP_8BIT);
  return p;
}
static void eggMbedFree(void* p) {
  if (p) heap_caps_free(p);
}
static void eggEnableTlsPsram() {
  // Prefer PSRAM for malloc > 1KB (SSL I/O buffers are 16KB).
  heap_caps_malloc_extmem_enable(1024);
  mbedtls_platform_set_calloc_free(eggMbedCaloc, eggMbedFree);
}

// When the extender blocks CAMâ†”laptop LAN (AP isolation), POST via Cloudflare
// tunnel instead. Stay on the extender Wiâ€‘Fi â€” no hotspot / main-router needed.
#ifndef FARM_PUBLIC_URL
#define FARM_PUBLIC_URL "https://egg-farm.eggsorting.site"
#endif

// ---- SMARTSORT live camera profile (AI Thinker ESP32-CAM + OV5640 5MP) ----
// SENSOR-AWARE PROFILE (OV5640 OPTIMIZED)
// Expected sensor: OV5640 5MP (PID 0x5640, SCCB 0x3C) with hardware JPEG.
// Legacy fallback: GC2145 / M21-45 (PID 0x2145) is ONLY entered if physically
// detected, accompanied by an explicit PID mismatch warning on Serial & /sensor.
//
// Supported OV5640 resolution profiles (selectable via /res?v=... or Serial "res ..."):
//   VGA   :  640 x 480  (FRAMESIZE_VGA)   - fastest / tunnel-friendly
//   SVGA  :  800 x 600  (FRAMESIZE_SVGA)  - INITIAL DEFAULT (sharp + smooth live + AI)
//   XGA   : 1024 x 768  (FRAMESIZE_XGA)   - higher detail LAN inspection
//   UXGA  : 1600 x 1200 (FRAMESIZE_UXGA)  - high-res PSRAM mode (fb_count=1)
//   5MP   : 2592 x 1944 (FRAMESIZE_5MP)   - max OV5640 5MP (PSRAM >= 3MB guarded, fb_count=1)
//
// A short frame-rate probe at init rejects a streaming resolution that cannot sustain
// CAM_MIN_PROBE_FPS, then falls back cleanly to the next lower stable candidate.
#ifndef CAM_EXPECTED_PID
#define CAM_EXPECTED_PID 0x2145                  // M21-45 / GC2145 primary camera
#endif
#ifndef CAM_HW_FRAME_SIZE_OV2640
#define CAM_HW_FRAME_SIZE_OV2640 FRAMESIZE_SVGA  // 800x600 for OV2640 HW JPEG
#endif
#ifndef CAM_HW_FRAME_SIZE_OV5640
#define CAM_HW_FRAME_SIZE_OV5640 FRAMESIZE_SVGA  // 800x600 crisp 19 FPS SVGA default (XGA/HD/SXGA/UXGA via /res)
#endif
#ifndef CAM_HW_FRAME_SIZE_OV3660
#define CAM_HW_FRAME_SIZE_OV3660 FRAMESIZE_SXGA
#endif
#ifndef CAM_HW_FRAME_SIZE_TUNNEL
#define CAM_HW_FRAME_SIZE_TUNNEL FRAMESIZE_SVGA  // crisp SVGA 800x600 on tunnel too
#endif
#ifndef CAM_HW_FRAME_SIZE_NOPSRAM
#define CAM_HW_FRAME_SIZE_NOPSRAM FRAMESIZE_VGA  // DRAM-only safety cap
#endif
#ifndef CAM_MIN_PROBE_FPS
#define CAM_MIN_PROBE_FPS 2   // allow crisp XGA/HD/SXGA/UXGA modes without false rollback
#endif
#define CAM_FRAME_SIZE CAM_HW_FRAME_SIZE_OV5640  // boot default: SVGA 800x600 (OV5640)
#define CAM_SOFT_FRAME_SIZE FRAMESIZE_VGA        // M21-45 / GC2145 full-FOV 640x480 in PSRAM (unzoomed + 4x sharper than QVGA)
// Hardware JPEG quality (0=best/largest, 63=worst): 10 preserves hairline cracks & dirt
// while keeping SVGA frames ~18-30 KB so Wi-Fi TX airtime and ESP32 heat stay low.
#ifndef CAM_JPEG_QUALITY
#define CAM_JPEG_QUALITY 10
#endif
// Soft-JPEG quality for fmt2jpg_cb() (jpge 1..100 scale: HIGHER = BETTER!).
// 85 = sharp M21-45 cracks/dirt on VGA (fits 128 KB PSRAM buffer); 82 = tunnel, 76 = degrade.
#ifndef CAM_SOFT_JPEG_Q
#define CAM_SOFT_JPEG_Q 70
#endif
#ifndef CAM_SOFT_JPEG_Q_TUNNEL
#define CAM_SOFT_JPEG_Q_TUNNEL 68
#endif
#ifndef CAM_SOFT_JPEG_Q_DEGRADE
#define CAM_SOFT_JPEG_Q_DEGRADE 60
#endif
// 20 MHz XCLK: fastest frame capture for cool-running M21-45 (GC2145) VGA.
#ifndef CAM_XCLK_HZ
#define CAM_XCLK_HZ 20000000
#endif
// OV5640 sensor-level center crop: keep 1.00f (full native FOV, bypasses set_res_raw).
#ifndef CAM_OV5640_ZOOM
#define CAM_OV5640_ZOOM 1.00f
#endif
// OV5640 profile matching M21-45 clarity:
//   Brightness=0, Contrast=+2, Saturation=0, Sharpness=+2, Denoise=0,
//   Gain Ceiling=4.0X (0x040), Auto Exposure (AEC)=OFF (manual exposure=260, gain=2).
#ifndef CAM_OV5640_BRIGHTNESS
#define CAM_OV5640_BRIGHTNESS 0
#endif
#ifndef CAM_OV5640_CONTRAST
#define CAM_OV5640_CONTRAST 2
#endif
#ifndef CAM_OV5640_SATURATION
#define CAM_OV5640_SATURATION 0
#endif
#ifndef CAM_OV5640_SHARPNESS
#define CAM_OV5640_SHARPNESS 2
#endif
#ifndef CAM_OV5640_DENOISE
#define CAM_OV5640_DENOISE 0
#endif
#ifndef CAM_OV5640_AEC2
#define CAM_OV5640_AEC2 0
#endif
#ifndef CAM_OV5640_AEC_ENABLE
#define CAM_OV5640_AEC_ENABLE 1
#endif
#ifndef CAM_OV5640_MANUAL_AEC
#define CAM_OV5640_MANUAL_AEC 260
#endif
// OV5640 analog gain ceiling in 10-bit 6.4-bit fixed-point format (0x3A18/0x3A19):
//   0x040 = 4.0X (matches M21-45 4X ceiling).
#ifndef CAM_OV5640_GAIN_CEILING_RAW
#define CAM_OV5640_GAIN_CEILING_RAW 0x040
#endif
#ifndef CAM_OV5640_AE_LEVEL
#define CAM_OV5640_AE_LEVEL 0
#endif
// Hardware 4x4 AE center-spot metering (0x5688-0x568F): 1 = meter 94% on center egg zone, 0 = equal full frame.
#ifndef CAM_OV5640_CENTER_METER
#define CAM_OV5640_CENTER_METER 1
#endif
// White balance mode: 0 = Auto (default, measured neutral), 1 = Sunny, 2 = Cloudy, 3 = Office, 4 = Home.
// Fixed modes 3/4 tinted the white shell green on the LED rig, so Auto stays the boot default
// (still live-adjustable with /tune?wb=N).
#ifndef CAM_OV5640_WB_MODE
#define CAM_OV5640_WB_MODE 0
#endif
// OV5640 Antibanding / Flicker Elimination: 2 = Manual 60Hz lock (Philippines mains - stops moving horizontal bands).
#ifndef CAM_OV5640_ANTIBANDING
#define CAM_OV5640_ANTIBANDING 2
#endif
static int camAntibanding = CAM_OV5640_ANTIBANDING;
// Live-tunable OV5640 runtime overrides (adjustable via GET /tune?... without reflashing).
static int8_t camOvBrightness = CAM_OV5640_BRIGHTNESS;
static int8_t camOvContrast = CAM_OV5640_CONTRAST;
static int8_t camOvSaturation = CAM_OV5640_SATURATION;
static int8_t camOvSharpness = CAM_OV5640_SHARPNESS;
static int8_t camOvDenoise = CAM_OV5640_DENOISE;
static int8_t camOvAeLevel = CAM_OV5640_AE_LEVEL;
static uint8_t camOvAec2 = CAM_OV5640_AEC2 ? 1 : 0;
static uint16_t camOvGainCeilRaw = (uint16_t)CAM_OV5640_GAIN_CEILING_RAW;
static uint8_t camOvCenterMeter = CAM_OV5640_CENTER_METER ? 1 : 0;
static int8_t camHwQuality = CAM_JPEG_QUALITY;
static int8_t camOvWbMode = CAM_OV5640_WB_MODE;
static int16_t camOvManualAec = CAM_OV5640_MANUAL_AEC;
#define CAM_ZOOM_PCT 100  // legacy/unused; LIVE_ZOOM_PCT is the laptop crop
// Low-lag live cadence: minimal wait on soft-JPEG (GC2145), ~22 FPS cap on HW-JPEG (OV5640).
#define CAM_TARGET_FPS 20
#define CAM_PUBLISH_GAP_MS 2
#define CAM_PUBLISH_GAP_JPEG_MS 42
// Fast live POST cadence when pushing frames over LAN or tunnel.
#define CAM_LIVE_PUSH_MS 5
#define CAM_LIVE_PUSH_MAX_MS 30
#define CAM_PUSH_ENABLE 1
#define CAM_DIAG_MS 2000
// Tunnel TLS needs its own task - never block the encode loop (that freezes :81/:82).
#define CAM_PUSH_STACK_TRIES 5
// Soft-JPEG work buffer for M21-45 / GC2145 (128 KB in PSRAM fits 640x480 VGA Q15 cleanly).
#define CAM_SOFT_JPG_WORK_BYTES 16384
#define CAM_SOFT_JPG_WORK_PSRAM 131072
// AI Thinker white flash LED on GPIO 4 - OFF by default (0%).
#define CAM_FLASH_GPIO 4
#ifndef CAM_FLASH_PCT
#define CAM_FLASH_PCT 0
#endif
#define CAM_FLASH_LEDC_CH 2
#define CAM_FLASH_PWM_HZ 20000
static int camFlashPct = CAM_FLASH_PCT;
static bool camFlashPwmReady = false;
static framesize_t camLiveSize = CAM_FRAME_SIZE;
static framesize_t camRequestedSize = CAM_HW_FRAME_SIZE_OV5640;  // SVGA 800x600 default
// OV5640 resolution profile table (SVGA default; 5MP guarded by PSRAM + OV5640 check).
struct CamResProfile {
  const char* name;
  framesize_t size;
  uint16_t width;
  uint16_t height;
  uint8_t fbCount;
  uint8_t minProbeFps;
  bool requiresPsram;
  bool ov5640Only;
};
static const CamResProfile kOv5640Profiles[] = {
  { "VGA",  FRAMESIZE_VGA,   640,  480, 2, 4, true,  false },
  { "SVGA", FRAMESIZE_SVGA,  800,  600, 2, 4, true,  false },
  { "XGA",  FRAMESIZE_XGA,  1024,  768, 2, 2, true,  false },
  { "HD",   FRAMESIZE_HD,   1280,  720, 1, 2, true,  false },
  { "SXGA", FRAMESIZE_SXGA, 1280, 1024, 1, 2, true,  false },
  { "UXGA", FRAMESIZE_UXGA, 1600, 1200, 1, 1, true,  false },
  { "5MP",  FRAMESIZE_5MP,  2592, 1944, 1, 1, true,  true  },
};
static const size_t kOv5640ProfileCount = sizeof(kOv5640Profiles) / sizeof(kOv5640Profiles[0]);
static const char* camProfileName(framesize_t sz) {
  for (size_t i = 0; i < kOv5640ProfileCount; i++) {
    if (kOv5640Profiles[i].size == sz) return kOv5640Profiles[i].name;
  }
  switch (sz) {
    case FRAMESIZE_SXGA: return "SXGA";
    case FRAMESIZE_CIF:  return "CIF";
    case FRAMESIZE_QVGA: return "QVGA";
    case FRAMESIZE_QQVGA: return "QQVGA";
    default: return "CUSTOM";
  }
}
// Per-sensor image profile.
//  - OV5640: brightness +1, contrast +1, saturation 0, sharpness +2, AE level +1,
//            denoise 0 (never smear hairline cracks), 4X gain ceiling via raw 0x3A18/19.
//  - OV2640/OV3660: conservative LED headroom profiles if a spare module is swapped in.
//  - GC2145: legacy fallback only (flagged as PID mismatch vs expected 0x5640).
struct CamImageProfile {
  int8_t brightness;
  int8_t contrast;
  int8_t saturation;
  int8_t sharpness;
  int8_t aeLevel;
  int8_t denoise;
  gainceiling_t gainCeiling;
  uint8_t manualAgcGain;
};
// Runtime verification tracker: records whether each camera setter was actually
// supported by the driver (non-NULL pointer) and returned 0 (ESP_OK).
struct CamSettingReport {
  int8_t brightness;    // 1=applied, 0=unsupported(NULL), -1=driver error
  int8_t contrast;
  int8_t saturation;
  int8_t sharpness;
  int8_t quality;
  int8_t whitebal;
  int8_t awbGain;
  int8_t exposureCtrl;
  int8_t gainCtrl;
  int8_t aeLevel;
  int8_t gainCeiling;
  int8_t lenc;
  int8_t bpc;
  int8_t wpc;
  int8_t rawGma;
  int8_t antibanding;
  uint16_t gainCeilRawApplied;
  int reg3a00Readback;
  int afMcuStatus;  // OV5640 0x3029 readback (-1=N/A, 0x00/0x70=AF MCU active, else fixed-focus lens)
};
static CamSettingReport camSettings = {};
static uint8_t* camSoftJpgWork = nullptr;
static size_t camSoftJpgWorkCap = 0;
static size_t camSoftJpgWorkLen = 0;
static uint32_t camJpgOkAt = 0;              // last successful JPEG encode (stall watchdog)
static uint8_t camSoftQDegrade = 0;          // adaptive soft-JPEG quality safety valve
static volatile uint32_t camEncFpsX10 = 0;   // last measured encode rate x10
static volatile uint32_t camPushFpsX10 = 0;  // last measured push rate x10
static volatile uint32_t camMjpegFpsX10 = 0; // last measured /mjpeg stream FPS x10
static volatile uint32_t camLastLanServeAt = 0; // millis() when :81/mjpeg or :82/jpg served a LAN frame
static volatile uint32_t camLastEncMs = 0;   // last capture+encode duration
static volatile uint32_t camStreamErrs = 0;
static volatile uint32_t camCaptureOk = 0;   // total valid frames captured
static volatile uint32_t camCaptureErr = 0;  // total failed/corrupt captures
static volatile uint16_t camActualW = 0;     // actual captured fb->width
static volatile uint16_t camActualH = 0;     // actual captured fb->height
static uint8_t camFbCount = 0;               // active frame buffer count
static bool camFbInPsram = false;            // active frame buffer location
static bool camPidMatched = false;           // true only when PID == 0x5640
static char camLastError[64] = "none";
static void camSetLastError(const char* msg) {
  if (!msg || !msg[0]) msg = "none";
  strncpy(camLastError, msg, sizeof(camLastError) - 1);
  camLastError[sizeof(camLastError) - 1] = '\0';
}
// 0 = join the Wi-Fi in secrets.h (extender, router, or phone hotspot).
// 1 = the camera makes its own Wi-Fi named EggStation. Leave this at 0.
#define CAMERA_AP 0
#define CAMERA_AP_SSID "EggStation"
#define CAMERA_AP_PASS "egg12345"

#define PWDN_GPIO_NUM 32
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 0
#define SIOD_GPIO_NUM 26
#define SIOC_GPIO_NUM 27
#define Y9_GPIO_NUM 35
#define Y8_GPIO_NUM 34
#define Y7_GPIO_NUM 39
#define Y6_GPIO_NUM 36
#define Y5_GPIO_NUM 21
#define Y4_GPIO_NUM 19
#define Y3_GPIO_NUM 18
#define Y2_GPIO_NUM 5
#define VSYNC_GPIO_NUM 25
#define HREF_GPIO_NUM 23
#define PCLK_GPIO_NUM 22

// Station servo map (expansion yellow S holes) — names match the job:
//   P13 ENTRANCE (micro 9g) | P14 GATE (MG995/MG996) | P25 PUSH (micro 9g) | P26 SORT | P27 QUALITY (MG996R)
// Pins/functions unchanged — physical servos swapped: GATE=MG995/MG996, QUALITY=MG996R, ENTRANCE/PUSH=micro 9g.
const int ENTRANCE_PIN = 13;    // positional — RIGHT 30° then auto MIDDLE
const int SERVO_GATE_PIN = 14;  // GATE — MG995/MG996 — Clean LEFT / Crack·Dirty RIGHT / idle MIDDLE
const int SERVO_PUSH_PIN = 25;  // PUSH — micro 9g — only after SORT has set the size lane
const int SERVO_SORT_PIN = 26;  // SORT ï¿½ 1 SMALL / 2 MEDIUM / 3 LARGE / 4 JUMBO
#if EGG_DEVKIT
const int SERVO_QUALITY_PIN = 27;  // QUALITY Y ï¿½ Crack LEFT bin1 / Dirty RIGHT bin2
#endif
// Legacy aliases (same pins) ï¿½ keep old call sites compiling one-to-one.
const int SERVO_CAM_PIN = SERVO_GATE_PIN;
const int SERVO_SIZE_PIN = SERVO_PUSH_PIN;
const int SERVO_REJECT_PIN = SERVO_SORT_PIN;
const int MOTOR_ENA_PIN = 19;  // L298N ENA (PWM speed — remove ENA jumper cap)
const int MOTOR_PIN = 18;      // L298N IN1
const int MOTOR_IN2_PIN = 17;  // L298N IN2
const int BELT_NORMAL_SPEED_PCT = 75;  // Cruising conveyor speed (75%)
const int BELT_SCAN_SPEED_PCT = 40;    // Low speed while camera sees egg & scans (40%)
const int MOTOR_PWM_FREQ_HZ = 1000;
const int MOTOR_PWM_RES_BITS = 8;
const int MOTOR_LEDC_CH = 4;           // Separate LEDC timer from 50 Hz servos (ch 0/1)
const int HX711_DT = 32;
const int HX711_SCK = 33;
// Load-cell signal wires on THIS station (WHITE/GREEN swapped vs common charts):
//   RED?E+  BLACK?E-  WHITE?A+  GREEN?A-
// Grams use |raw - tare|, so weight stays positive with this polarity.
#define CELL_SIGNAL_SWAPPED 1

// SmartSort HX711 (Bogde): grams = (raw - tare) / calibrationFactor.
// 1 kg cell: boot auto-tare + first egg auto-cal (no typing). Optional: t / c50.
// Size bands (grams):
//   PEWEE 40.0-49.9 | SMALL 50.0-54.9 | MEDIUM 55.0-59.9 |
//   LARGE 60.0-64.9 | EXTRA LARGE 65.0-69.9 | JUMBO 70.0-90.0 | >90 not weight
const float DISPLAY_SCALE = 1.0f;  // lockG is already grams
const float EMPTY_THRESHOLD_G = 5.0f;
const float PEWEE_MIN_G = 40.0f;   // PEWEE [40.0, 50.0)
const float SMALL_MIN_G = 50.0f;   // SMALL [50.0, 55.0)
const float MEDIUM_MIN_G = 55.0f;  // MEDIUM [55.0, 60.0)
const float LARGE_MIN_G = 60.0f;   // LARGE [60.0, 65.0)
const float XL_MIN_G = 65.0f;      // EXTRA LARGE [65.0, 70.0)
const float LARGE_END_G = 70.0f;   // end of XL (= JUMBO start)
const float JUMBO_MIN_G = 70.0f;   // JUMBO [70.0, 90.0]
const float JUMBO_MAX_G = 90.0f;   // >90 = not weight
const float SMALL_MAX_G = MEDIUM_MIN_G;
const float MEDIUM_MAX_G = LARGE_MIN_G;
const float LARGE_MAX_G = XL_MIN_G;
const float XL_MAX_G = JUMBO_MIN_G;
// Accept weigh window (measure real pad grams; class uses 6-band scale).
const float WEIGH_ACCEPT_MIN_G = 30.0f;
const float WEIGH_ACCEPT_MAX_G = JUMBO_MAX_G;
const float DETECT_START_MIN_G = 30.0f;
const float MIN_EGG_G = PEWEE_MIN_G;
const float MAX_EGG_G = WEIGH_ACCEPT_MAX_G;
const float EGG_G = 2.0f;
const float TRIGGER_RISE_G = 1.0f;
const float LIVE_MAX_G = 90.0f;
const float DETECT_EGG_G = 12.0f;  // filtered grams ? egg present (after cal)
const float STABLE_SPAN_G = 1.5f;  // peak-peak window to lock STABLE
// scale_factor = raw_delta / grams. 1 kg: first egg auto-learns (no typing).
#if EGG_DEVKIT
#if LOAD_CELL_KG == 1
// 1kg HX711: grams = |raw - tare| / CELL_COUNTS_PER_GRAM (fully automatic).
// Tuned once from pad vs kitchen scale (~64.5g here / 70.4g digital ? 705.5).
// Normal use: boot empty ? put egg ? weight+class. No Serial t / c50 / c70.4.
const float CELL_COUNTS_PER_GRAM = 705.5f;
const float FACTOR_DEFAULT = CELL_COUNTS_PER_GRAM;  // legacy aliases only
#else
const float FACTOR_DEFAULT = 0.36f;
#endif
#else
const float FACTOR_DEFAULT = 1.0f;
#endif
const float FACTOR_MIN = 0.05f;
const float FACTOR_MAX = 50000.0f;
#if EGG_DEVKIT
#if LOAD_CELL_KG == 1
const float GPC_DEFAULT = 1.0f;
#else
const float GPC_DEFAULT = 2.78f;
#endif
#else
const float GPC_DEFAULT = 1.0f;
#endif
#if SCALE_ONLY
// Longer settle for accurate HX711 grams (no servo EMI).
const unsigned long WEIGHT_SETTLE_MS = 400;
const unsigned long PEAK_HOLD_MS = 2500;
const unsigned long WEIGHT_FORCE_LOCK_MS = 900;
const unsigned long WEIGHT_GIVE_UP_MS = 2500;
#else
#if EGG_DEVKIT
// Full station: short sample then lock RESULT (was 0.8ï¿½3.5s ï¿½ felt delayed).
const unsigned long WEIGHT_SETTLE_MS = 300;
const unsigned long PEAK_HOLD_MS = 2500;
const unsigned long WEIGHT_FORCE_LOCK_MS = 1200;
const unsigned long WEIGHT_GIVE_UP_MS = 3500;
#else
const unsigned long WEIGHT_SETTLE_MS = 80;
const unsigned long PEAK_HOLD_MS = 2000;
const unsigned long WEIGHT_FORCE_LOCK_MS = 400;
const unsigned long WEIGHT_GIVE_UP_MS = 1600;
#endif
#endif
// 1 kg cell: 50 g egg usually bends dozensï¿½hundreds of counts (much clearer than 20 kg).
#if EGG_DEVKIT
#if LOAD_CELL_KG == 1
const long REST_D_MIN = 40;
const long PLACE_RISE_COUNTS = 40;
const long AUTO_WEIGH_MIN_D = 40;
const long EGG_ADC_MIN = 35;
const long EGG_D_LO = 35;
const long EGG_SAMPLE_MIN_D = 30;
const long EGG_LOCK_MIN_D = 40;
#else
const long REST_D_MIN = 12;
const long PLACE_RISE_COUNTS = 12;
const long AUTO_WEIGH_MIN_D = 12;
const long EGG_ADC_MIN = 12;
const long EGG_D_LO = 12;
const long EGG_SAMPLE_MIN_D = 10;
const long EGG_LOCK_MIN_D = 12;
#endif
#if LOAD_CELL_KG == 1
const long EGG_CAL_MIN_D = 30;
const long EGG_RISE_ABOVE_IDLE = 25;
#else
const long EGG_CAL_MIN_D = 10;
const long EGG_RISE_ABOVE_IDLE = 8;
#endif
#else
const long REST_D_MIN = 35;  // never lock on empty residual
const long PLACE_RISE_COUNTS = 40;
const long AUTO_WEIGH_MIN_D = 40;
const long EGG_ADC_MIN = 35;
const long EGG_D_LO = 35;
const long EGG_SAMPLE_MIN_D = 35;
const long EGG_LOCK_MIN_D = 35;
const long EGG_CAL_MIN_D = 20;
const long EGG_RISE_ABOVE_IDLE = 20;
#endif
#if EGG_DEVKIT
#if LOAD_CELL_KG == 1
const long REST_D_MAX = 100000;  // soft 1kg wood pad ï¿½ eggs often 20kï¿½60k counts
#else
const long REST_D_MAX = 2800;
#endif
#else
const long REST_D_MAX = 400;
#endif
const unsigned long WEIGH_COOLDOWN_MS = 100;
const unsigned long CLEAR_BEFORE_NEXT_MS = 250;
const unsigned long IDLE_ARM_MS = 500;
const int EGG_SEEN_HITS_NEED = 3;
const int LIFT_CLEAR_HITS_NEED = 2;
#if SCALE_ONLY
const int REST_SAMPLES_NEED = 6;  // more samples = stabler grams
#else
const int REST_SAMPLES_NEED = 2;
#endif
const long EMPTY_BAND_COUNTS = 12;  // empty / soft residual below this = clear pad
const long EGG_D_HI = 400;
const long EGG_SAMPLE_MAX_D = 400;
const long BAD_TARE_D = 80;
// Soft cell empty flicker: |d| can be 1â€“25 with no egg. Never treat abs-noise as grams.
// Measured after each tare into emptyNoiseD; egg samples must sit above that floor.
long emptyNoiseD = 12;
long lastEggLockD = 0;    // resting delta of last committed weigh (size lanes)
float lastEggLockDf = 0;  // float-averaged delta (light-weight feel)
long lastTareSpan = 0;    // ADC flicker at last tare â€” high = bad zero = wrong grams
bool tareSuspect = false;
const unsigned long EGG_ARM_TIMEOUT_MS = 35000UL;
const int MOTOR_DUTY = 170;
// Micro 9g (SG90-class): ENTRANCE / PUSH — safe pulse 500–2400µs.
// MG995/MG996R (metal): GATE / QUALITY — wider 500–2500µs. Jobs/pins unchanged; only components swapped.
const int MICRO_MIN_US = 500;
const int MICRO_MAX_US = 2400;
const int MICRO_US_PER_DEG = 11;  // ~11µs/deg within 500–2400
const int MG995_MIN_US = 500;
const int MG995_MAX_US = 2500;
const int MG995_US_PER_DEG = 11;  // ~11µs/deg within 500–2500 ≈ 180°
// GATE P14 = MG995/MG996 degrees: Clean 0° | Middle 90° | Crack/Dirty 180°.
const int GATE_MID_DEG = 90;
const int GATE_CLEAN_DEG = 0;
const int GATE_REJECT_DEG = 180;
// µs = 500 + deg×11 (clamped to 500–2500 for MG995/MG996).
const int GATE_CENTER_US = MG995_MIN_US + (GATE_MID_DEG * MG995_US_PER_DEG);     // 90°  → 1490
const int GATE_LEFT_US = MG995_MIN_US + (GATE_CLEAN_DEG * MG995_US_PER_DEG);     // 0°   → 500 (Clean)
const int GATE_RIGHT_US =
  (MG995_MIN_US + (GATE_REJECT_DEG * MG995_US_PER_DEG) > MG995_MAX_US)
    ? MG995_MAX_US
    : (MG995_MIN_US + (GATE_REJECT_DEG * MG995_US_PER_DEG));                     // 180° → 2480
// Motion speed: 100 = as-fast-as-commanded, 70 = slower ramp each 20ms PWM frame.
const int GATE_SPEED_PCT = 80;
const int GATE_SLEW_FULL_US = 100;  // ï¿½s stepped per 20ms at 100% speed
const int GATE_SLEW_US = (GATE_SLEW_FULL_US * GATE_SPEED_PCT) / 100;  // 70
const unsigned long GATE_PULSE_MS = 500;   // legacy timed pulse (unused for live gate)
const unsigned long GATE_MAX_HOLD_MS = 12000;  // safety: middle if eggSeen never clears
#if EGG_DEVKIT
// QUALITY Y (MG996R): 0° MIDDLE, 25° each side — Crack RIGHT (+25°), Dirty LEFT (-25°), then AUTO MIDDLE.
const int QUALITY_CENTER_US = 1500;
const int QUALITY_SIDE_DEG = 25;
const int QUALITY_CRACK_US =
  QUALITY_CENTER_US + (QUALITY_SIDE_DEG * MG995_US_PER_DEG);  // +25° RIGHT (~1775)
const int QUALITY_DIRTY_US =
  QUALITY_CENTER_US - (QUALITY_SIDE_DEG * MG995_US_PER_DEG);  // -25° LEFT  (~1225)
const unsigned long QUALITY_SIDE_MS = 5000UL;  // hold 25° side 5s, then AUTO MIDDLE
#endif
// SORT P26 ï¿½ mechanical diverter at ramp?bin junction (matches uploaded prototype).
// Physical TOP bins LEFT ? RIGHT:  1 SMALL | 2 MEDIUM | 3 LARGE | 4 JUMBO
// Bottom incline feeds UP into the center; horn HOME = center (clear for next egg).
// Polarity matches GATE: lower ï¿½s = LEFT, higher ï¿½s = RIGHT. Tune degrees below.
const int SORT_US_PER_DEG = 11;        // ~11.1 ï¿½s/deg on 500ï¿½2500 ï¿½ 180ï¿½
const int SORT_HOME_US = 1500;         // center ï¿½ boot/park only (stays on lane after weigh)
const int SORT_MID_US = SORT_HOME_US;  // alias used by park / boot
const int SORT_SMALL_DEG = 40;         // hard LEFT  ? SMALL bin (adjustable)
const int SORT_MEDIUM_DEG = 16;        // soft LEFT  ? MEDIUM bin
const int SORT_LARGE_DEG = 11;         // soft RIGHT ? LARGE bin (was 12)
const int SORT_JUMBO_DEG = 40;         // hard RIGHT → JUMBO bin
const int SORT_SMALL_US =
  SORT_HOME_US - (SORT_SMALL_DEG * SORT_US_PER_DEG);  // ~950
const int SORT_MEDIUM_US =
  SORT_HOME_US - (SORT_MEDIUM_DEG * SORT_US_PER_DEG);  // ~1302
const int SORT_LARGE_US =
  SORT_HOME_US + (SORT_LARGE_DEG * SORT_US_PER_DEG);  // ~1698
const int SORT_JUMBO_US =
  SORT_HOME_US + (SORT_JUMBO_DEG * SORT_US_PER_DEG);  // ~2050
const unsigned long SORT_AIM_HOLD_MS = 700;           // blocking aim pulse (one settle, not double)
const unsigned long SORT_SETTLE_MS = 500;             // aim wait after hold, then PUSH
const unsigned long SORT_PASS_MS = 350;               // dwell after PUSH so egg clears diverter
const unsigned long SORT_CYCLE_MAX_MS = 8000UL;       // watchdog: force SORT/PUSH home
// PUSH P25 = micro 9g (SG90): rest/start 45° → swing to 180° → return to 45°.
// µs = 500 + deg×11 (clamped 500–2400 for micro 9g). Instant command (no step ramp).
const int PUSH_HOME_DEG = 45;               // rest / start angle
const int PUSH_END_DEG = 180;               // full throw end
const int PUSH_HOME_US = MICRO_MIN_US + (PUSH_HOME_DEG * MICRO_US_PER_DEG);  // 45° → 995
const int PUSH_STROKE_US =
  (MICRO_MIN_US + (PUSH_END_DEG * MICRO_US_PER_DEG) > MICRO_MAX_US)
    ? MICRO_MAX_US
    : (MICRO_MIN_US + (PUSH_END_DEG * MICRO_US_PER_DEG));                    // 180° → 2400
const int PUSH_DEG = (PUSH_END_DEG - PUSH_HOME_DEG);  // swing span (~135ï¿½)
const int PUSH_OUT_FRAMES = 28;             // drive to 180° until full throw finishes
const int PUSH_HOME_FRAMES = 24;            // drive firmly back to 45° rest
// Entrance P13 = micro 9g: full-swing style, then MIDDLE.
// OPEN = MICRO_MIN (low side). If horn swings wrong way, set ENTRANCE_OPEN_HIGH 1.
#ifndef ENTRANCE_OPEN_HIGH
#define ENTRANCE_OPEN_HIGH 0
#endif
const int ENTRANCE_STOP_US = 1500;
const int ENTRANCE_HOLD_US = 1500;
const int ENTRANCE_OPEN_US =
  ENTRANCE_OPEN_HIGH ? MICRO_MAX_US : MICRO_MIN_US;  // full visible 9g stroke
const unsigned long ENTRANCE_MOVE_MS = 260;         // fast 9g snap OPEN (~260ms)
const unsigned long ENTRANCE_DOWN_MS = 280;         // fast 9g snap back to MIDDLE (~280ms)
const unsigned long ENTRANCE_BRAKE_MS = 100;        // short firm MIDDLE settle (~100ms)
const unsigned long ENTRANCE_HOLD_PWM_MS = 1800UL;  // keep soft PWM so 9g holds middle
static int entranceUpFramesDone = 0;
static volatile bool entranceStrokeActive = false;
static volatile bool pushStrokeActive = false;
const int SERVO_MID_US = GATE_CENTER_US;
const int SERVO_UP_MS = 650;    // PUSH out ï¿½ medium (was 1000 fully slow)
const int SERVO_DOWN_MS = 700;  // PUSH return to MIDDLE
const unsigned long PUSH_OUT_HOLD_MS = 80UL;  // brief hold at full end (CAM/legacy path)
const int PUSH_BRAKE_MS = 300;  // extra MIDDLE park
// Idle repeat ï¿½ must stay long enough for HX711 (~10 SPS) to print weight/class.
// 2.5s + 3s blocking park starved the cell ? endless "HX711 no reading".
const unsigned long ENTRANCE_EVERY_MS = 8000UL;       // next RIGHT stroke when pad idle
const unsigned long ENTRANCE_OPEN_MAX_MS = 800;       // safety: force MIDDLE if still open
const unsigned long ENTRANCE_BOOT_DELAY_MS = 2500UL;  // let CELL print first after READY
const unsigned long ENTRANCE_AFTER_MS = 2500UL;       // quiet after park before next HX711-critical work

// GPIO 50 Hz pulses (esp_timer). Pulse only ~700 ms after a move, then stop ï¿½
// continuous 50 Hz on PUSH/SORT shakes them; GATE uses soft-PWM hold.
volatile int servoTargetUs[4] = { SORT_MID_US, PUSH_HOME_US, GATE_CENTER_US, ENTRANCE_STOP_US };
bool servoDriverOk = false;
const int servoPins[4] = { SERVO_REJECT_PIN, SERVO_SIZE_PIN, SERVO_CAM_PIN, ENTRANCE_PIN };
esp_timer_handle_t servoTimer = nullptr;
volatile bool servoFrameBusy = false;
bool servoTimerRunning = false;
volatile unsigned long servoDriveUntil = 0;
const unsigned long SERVO_DRIVE_MS = 1800;  // longer so SORT/PUSH finish travel
// ENTRANCE: quiet after each stroke. GATE: soft 50 Hz (pause in HB).
#if EGG_DEVKIT
static int entrancePwmUs = ENTRANCE_STOP_US;
static bool entrancePwmActive = false;  // true only during brief STOP brake
static unsigned long entrancePwmUntil = 0;
static int gatePwmUs = GATE_CENTER_US;
static int gateTargetUs = GATE_CENTER_US;  // slew gatePwmUs ? here at GATE_SPEED_PCT
static bool gatePwmPaused = false;  // HB only ï¿½ never blocks ENTRANCE
static unsigned long hornPwmPhaseAt = 0;
static int qualityPwmUs = QUALITY_CENTER_US;  // used by serviceHornPwm + qualityServoWrite
static bool qualityPwmActive = false;
static unsigned long qualityPwmUntil = 0;
static unsigned long qualityReturnAt = 0;  // side divert ? middle
#endif
unsigned long entranceAt = 0;
unsigned long entranceOpenedAt = 0;
volatile bool entranceOpen = false;
volatile bool entranceDownReq = false;      // sticky: force return MIDDLE
volatile bool entranceMovingUp = false;     // true during RIGHT stroke
volatile bool entranceDownBusy = false;     // true during MIDDLE stroke (shakes cell)
unsigned long sortCycleStartedAt = 0;       // SORT/PUSH watchdog clock
unsigned long entranceScaleQuietUntil = 0;  // after horn move ï¿½ ignore cell (shake ? egg)
bool forceResetDEma = false;                // clear EMA after entrance shock

HX711 scale;
Preferences prefs;
float factor = FACTOR_DEFAULT;
float gPerCount = GPC_DEFAULT;  // 1/factor helper (Bogde: grams = d / factor)
uint8_t hxGain = 128;
int hxDtPin = HX711_DT;
int hxSckPin = HX711_SCK;
long idleAdc = 0;
long emptyAdc = 0;     // locked empty-bar reading; a press must not move this
long bootTareAdc = 0;  // boot quiet tare ï¿½ NEVER re-tare onto ENTRANCE EMI garbage
#if USE_CELL_FSM
bool cellFsmBusy = false;             // true while CELL not idle ï¿½ pause ENTRANCE EMI
int cellFsmState = 0;                 // 0 EMPTY 1 DETECT 2 SETTLE 3 SAMPLE 4 RESULT
unsigned long cellEmiQuietUntil = 0;  // pause WiFi HB after HX711 EMI spike
#endif
long clearEmptyAdc = 0;
bool haveClearEmpty = false;
long hxLastRaw = 0;
long peakDelta = 0;  // largest |raw-empty| since tare â€” proves a press was seen
long eggPeakD = 0;   // peak bend while egg on pad (wood force is jumpy)
bool haveIdle = false;
float liveG = 0;
float smoothG = 0;
float scaleG = 0;
bool wasEmpty = true;
bool postedEgg = false;
bool inspectedEgg = false;
bool rejectedEgg = false;
bool sizeDone = false;
bool sortCycleBusy = false;  // SORT aimed ? PUSH ? SORT HOME (blocks next entrance)
bool camRejectDone = false;
bool scanNoted = false;
bool camGateDown = false;
int gateAngle = 0;
int gateLatchedSide = 0;
bool laneOpen = false;
bool camPwmLive = false;
bool rejectArmDown = false;
String pendingSize = "";
float lastStableG = 0;
float lastGoodG = 0;
unsigned long stableAt = 0;
unsigned long lastGoodAt = 0;
int lowStreak = 0;
int eggHits = 0;
unsigned long weightSince = 0;
bool weightShown = false;
bool eggResultPrinted = false;    // one Weight/Class banner per egg
int eggCount = 0;                 // 1st egg â†’ result 1, 2nd â†’ result 2, â€¦
bool needIdlePrint = true;        // show empty scale weight once after boot / after remove
bool idleShownOk = false;         // SCALE IDLE shown this cycle
bool announceEggRemoved = false;  // after a result, say "egg removed" when back to empty
bool eggSession = false;          // sticky: egg seen until sustained empty
unsigned long eggSessionAt = 0;   // first contact time
int eggGoneHits = 0;
int eggSeenHits = 0;  // samples before starting a session
float lastEmptyG = 0;
long emptyAdcAtEgg = 0;     // tare snapshot at session start â€” restore on lift
bool awaitNextEgg = true;   // armed for one new egg
bool mustSeeEmpty = false;  // after abandon â€” wait empty before Ready
bool sessionDone = false;   // this place finished (result or abandon)
unsigned long clearSinceAt = 0;
unsigned long weighCooldownUntil = 0;
unsigned long lastAutoZeroAt = 0;
float sessionBestRestG = 0;
long sessionPeakD = 0;  // highest resting bend this egg (commit uses peak)
long settleBuf[12];
int settleN = 0;

bool stationOn = false;
#if SCALE_ONLY
bool scaleBenchReady = false;  // true after: show weight ? set ZERO ? ready message
long scaleBenchLastD = 0;      // settled raw_d for Serial c70.4 (kitchen-scale cal)
#endif
// Last camera decision from laptop heartbeat â€” used when posting /weight.
static char farmCamResult[16] = "Pending";
static char farmSortResult[12] = "Good";
#if EGG_DEVKIT
// Camera Clean clears as soon as egg leaves FOV â€” latch so pad can still auto-weigh.
bool weighArmedClean = false;
// GATE cycle (Clean/Dirty/Crack): set when GATE opens; blocks *next* GATE until done.
// Clean clears after SORT+PUSH; Dirty/Crack clear when GATE (+QUALITY) back at rest.
bool gateCycleBusy = false;
bool gateCycleNeedsPush = false;  // true = Clean path (weigh ? SORT ? PUSH)
// Camera clear (scan/pending/no egg) arms the next pass.
bool gateCamClearSince = true;
unsigned long gateCycleStartedMs = 0;
int lastSwungWantSide = 0;        // 0=idle arm, -1=Clean, +1=Dirty/Crack
bool pendingAfterReject = false;  // after Dirty/Crack 3s rest ï¿½ next grade without SORT wait
int rejectRestSide = 0;           // +1 after Dirty/Crack; other side (Clean) allowed immediately
bool gateEggSeenPrev = false;     // rising eggSeen = new pass (second Dirty/Crack)
unsigned long weighArmedUntil = 0;
unsigned long weighArmedAt = 0;  // when Clean arm first latched (belt travel clock)
bool padEmptyLatched = false;    // saw empty wood after Clean arm
bool padArrivalSeen = false;     // rising-edge = egg landed on load cell
unsigned long padArrivalAt = 0;  // when arrival sensed (screw-impact settle clock)
long padEmptyBaseD = 0;          // empty bend baseline for arrival sense
int padArrivalHits = 0;
int padEmptyHits = 0;
long keepEggD = 0;  // last good egg-band bend (survives HX711 hops)
// Real ~40ï¿½85g egg on 1kg @ factor~4: dï¿½140ï¿½380. Above ~420 = spike/hop ï¿½ never lock.
const long EGG_GOOD_D_MIN = 140;
const long EGG_GOOD_D_MAX = 380;
const long EGG_HOP_D_MIN = 420;
unsigned long settleQuietAt = 0;  // when d first quiet in egg band after land
bool needPostGateTare = false;    // GATE/PUSH shake leaves dï¿½24 on empty wood
bool needForceRezero = false;     // after weigh: snap zero (empty pad was d=600+)
bool sawEmptySinceWeigh = true;   // must see empty after result before next egg
unsigned long forceRezeroAfter = 0;
unsigned long nextEggArmAfter = 0;  // block detect until pad really empty after PUSH
// Belt travel + settle; keep pad armed while farm awaits weight.
const unsigned long WEIGH_ARMED_MS = 120000UL;
// Camera Clean â†’ egg reaches pad (belt travel ~4â€“5s; use 5s so early locks never fire).
const unsigned long PAD_TRAVEL_MS = 5000UL;
// Rising bend above empty baseline = egg arrived (soft cell).
const long PAD_ARRIVAL_RISE_D = 8L;  // soft empty~6 ? egg~20; large-bend cells also OK
// Settle then weigh. Detect must see real EMPTY first or empty hops fake-weigh.
const unsigned long PAD_IMPACT_SETTLE_MS = 1500UL;
const unsigned long EGG_HOLD_DETECT_MS = 2000UL;  // sustained egg ï¿½ not 1s noise
const unsigned long SETTLE_QUIET_MS = 500UL;
unsigned long eggDetectArmAfter = 0;  // block detect after hop/entrance/remove
unsigned long gateHoldUntil = 0;
unsigned long gateReturnAt = 0;     // when >0, return GATE to middle at this time
int gateDecisionPulsed = 0;         // -1 clean pulsed, +1 crack pulsed, 0 none
unsigned long lastGateSeqDone = 0;  // last UI gateSeq we already swung for
unsigned long hxRecoverUntil = 0;
static void IRAM_ATTR hxWake();  // wake HX711 after servo EMI (defined with shifter)
long calRestD = 0;               // resting d from last good c50 (50g anchor)
float calKnownG = 50.0f;         // reference mass used in last c50
bool calIsSoftAuto = false;      // true = pending AUTO-CAL (first egg learns factor)
bool calLivePending = false;     // after tare, first stable ~50g bend upgrades soft cal
#if LOAD_CELL_KG == 1
// 1 kg: placeholder until first egg AUTO-CAL (factor = d / 55).
const float SOFT_GPC = 1.0f;
const float SOFT_FACTOR = 1.0f;
const long AUTO_CAL_MIN_D = 28;  // your pad egg can sit ~d30ï¿½200
#if SCALE_ONLY
const float AUTO_CAL_KNOWN_G = 50.0f;  // known reference only (prefer typed c50)
#else
const float AUTO_CAL_KNOWN_G = 55.0f;  // mid egg ï¿½ first lock learns factor
#endif
#else
const float SOFT_GPC = 2.78f;
const float SOFT_FACTOR = 1.0f / SOFT_GPC;  // 0.36
const long AUTO_CAL_MIN_D = 400;
const float AUTO_CAL_KNOWN_G = 55.0f;
#endif
const float SOFT_SPAN_GAIN = 1.0f;
const long SOFT_OUTLIER_ABOVE_MED = 18;
const long SOFT_CLUSTER_RADIUS = 8;
const long SCALE_STABLE_SPAN = 90;
#endif
// Shared by DevKit + CAM ï¿½ loop()/c50 use these with EGG_DEVKIT 0 or 1.
float dEmaAbs = 0;          // sustained |d| ï¿½ empty spikes vs real egg
long serialLastD = 0;       // last good |d| for Serial (ADC-independent prints)
long serialLastNeed = 140;  // last detect threshold shown on Serial
// Shared by DevKit + CAM c50 sampling (must exist when EGG_DEVKIT is 0).
const int SCALE_READS = 64;
bool cameraAp = false;
char activeBackend[64] = "";
int findOctet = 0;  // 2..254 while searching the Wi-Fi for the laptop
unsigned long findPauseUntil = 0;
bool triedMainWifi = false;
bool wifiSwitching = false;
bool laptopSweepDone = false;
bool hbEverOk = false;  // once true, never abandon a working extender for main Wiâ€‘Fi
char prefSsid[33] = "";
char prefPass[65] = "";
bool havePrefWifi = false;
int wifiTry = 0;
bool cameraOn = false;
unsigned long wifiLostAt = 0;      // when STA dropped (0 = connected)
unsigned long camReinitAt = 0;     // next camera re-init attempt
unsigned long lastWifiKickAt = 0;  // rate-limit reconnect storms
static uint32_t wifiDisconnectCount = 0;
static uint32_t wifiReconnectCount = 0;
static volatile bool camPushRunning = false;
// Pause YUV encode while mbedTLS runs â€” GC2145 + soft JPEG leaves <50KB DRAM.
static volatile bool camTlsBusy = false;
static WiFiClientSecure* gTunnelCli = nullptr;
static bool camInitStarted = false;         // set inside initCamera
static volatile bool camReiniting = false;  // publish task must not fb_get during deinit
static volatile bool camInitBusy = false;   // block keep-alive from nested force re-init
static uint8_t camProbeFailStreak = 0;      // consecutive sensor-probe failures
static bool camSensorUnsupported = false;   // last fail was ESP_ERR_NOT_SUPPORTED
static bool camSkipHwJpeg = false;          // this module rejected JPEG (GC2145 / clone)
static uint32_t camXclkHz = CAM_XCLK_HZ;
// Reported by GET /sensor so the module can be identified without Serial Monitor.
static uint16_t camSensorPid = 0;
static uint8_t camSensorVer = 0;
static const char* camSensorTag = "not-probed";
// Real silicon detected at boot. 0x26=OV2640 (0x2642 = PID+VER), 0x3660=OV3660,
// 0x5640=OV5640, 0x2145/0x2155=GC2145 clone (no HW JPEG).
// Unknown stays generic/conservative.
enum CamSensorKind : uint8_t {
  CAM_SENSOR_UNKNOWN = 0,
  CAM_SENSOR_OV2640,
  CAM_SENSOR_OV3660,
  CAM_SENSOR_OV5640,
  CAM_SENSOR_GC2145
};
static CamSensorKind camSensorKind = CAM_SENSOR_UNKNOWN;
static bool camExposureUserLocked = false;  // Serial "auto"/"aecNN" wins over defaults
static bool camManualExposure = true;       // profile sets boot mode; see camIdentifySensor()
static const char* camSensorName() {
  switch (camSensorKind) {
    case CAM_SENSOR_OV2640: return "OV2640";
    case CAM_SENSOR_OV3660: return "OV3660";
    case CAM_SENSOR_OV5640: return "OV5640";
    case CAM_SENSOR_GC2145: return "GC2145";
    default: return "unknown";
  }
}
static bool camIsOmniVision() {
  return camSensorKind == CAM_SENSOR_OV2640 ||
         camSensorKind == CAM_SENSOR_OV3660 ||
         camSensorKind == CAM_SENSOR_OV5640;
}
// Classify the sensor from the driver's reported PID and verify against expected OV5640 (0x5640).
// If another sensor is connected, explicitly report the mismatch instead of silently applying OV5640 settings.
static void camIdentifySensor(sensor_t* s) {
  if (!s) return;
  uint16_t pid = (uint16_t)s->id.PID;
  bool first = (camSensorPid == 0);
  camSensorPid = pid;
  camSensorVer = (uint8_t)s->id.VER;
  if (pid == 0x26 || pid == 0x2642) camSensorKind = CAM_SENSOR_OV2640;  // driver PID=0x26
  else if (pid == 0x3660) camSensorKind = CAM_SENSOR_OV3660;
  else if (pid == OV5640_PID) camSensorKind = CAM_SENSOR_OV5640;
  else if (pid == 0x2145 || pid == 0x2155) camSensorKind = CAM_SENSOR_GC2145;
  else camSensorKind = CAM_SENSOR_UNKNOWN;
  camPidMatched = (pid == CAM_EXPECTED_PID || pid == 0x2145 || pid == 0x2155);
  if (camSensorKind == CAM_SENSOR_GC2145) camSkipHwJpeg = true;
  // OV sensors use sensor AEC/AGC under controlled LEDs.
  // Legacy GC2145 uses manual closed-loop exposure.
  if (first && !camExposureUserLocked) {
    camManualExposure = (camSensorKind == CAM_SENSOR_GC2145) ||
                        (camSensorKind == CAM_SENSOR_OV5640 && !CAM_OV5640_AEC_ENABLE);
  }
  Serial.printf("Sensor PID=0x%04x VER=0x%02x name=%s expected=0x%04x match=%s hwJpeg=%s\n",
                (unsigned)pid, (unsigned)camSensorVer, camSensorName(),
                (unsigned)CAM_EXPECTED_PID, camPidMatched ? "YES" : "MISMATCH",
                camSkipHwJpeg ? "false" : "true");
  if (!camPidMatched) {
    char errBuf[64];
    snprintf(errBuf, sizeof(errBuf), "PID mismatch: got 0x%04X expected 0x%04X",
             (unsigned)pid, (unsigned)CAM_EXPECTED_PID);
    camSetLastError(errBuf);
    Serial.println("========================================================");
    Serial.println("  WARNING: CAMERA SENSOR PID MISMATCH");
    Serial.printf("  Expected: OV5640 (PID=0x%04X)\n", (unsigned)CAM_EXPECTED_PID);
    Serial.printf("  Detected: %s (PID=0x%04X, VER=0x%02X)\n",
                  camSensorName(), (unsigned)pid, (unsigned)camSensorVer);
    Serial.println("  OV5640-specific registers/settings will NOT be applied.");
    Serial.println("========================================================");
  }
}
bool beltOn = true;
bool motorRun = false;
bool motorForward = true;
bool beltLedcReady = false;
int beltNormalPct = BELT_NORMAL_SPEED_PCT;
int beltScanPct = BELT_SCAN_SPEED_PCT;
int beltCurrentPct = 0;
bool beltSlowForScan = false;
unsigned long beltSlowSinceAt = 0;
const unsigned long BELT_SLOW_MAX_MS = 12000UL;  // Safety: restore 100% if scan stalls
void applyBeltSpeedPct(int pct);
void setBeltScanSlow(bool slow, const char* reason);
void serviceBeltSpeed();
bool irEgg = false;       // legacy flag ï¿½ always false (IR removed)
bool eggLatched = false;  // legacy flag ï¿½ always false (IR removed)
unsigned long eggLatchAt = 0;
bool pushArmed = false;
bool pushReturn = false;
unsigned long pushDueAt = 0;
String streamUrl = "";
float camZoom = 1.0f;  // set by applyCameraZoom(), reported in the heartbeat
// Built once in goOnline(). Rebuilding String URLs every call fragments the heap.
String urlStatus, urlFrame, urlFrameAlt, urlInspect, urlWeight;
volatile uint32_t jpgServed = 0;
volatile uint32_t lastJpgBytes = 0;
unsigned long lastMem = 0;
unsigned long lastAskAt = 0;
httpd_handle_t httpd = NULL;

enum Inspect : uint8_t { I_IDLE = 0,
                         I_ASK = 1,
                         I_WAIT = 2,
                         I_DONE = 3 };
Inspect inspect = I_IDLE;
unsigned long inspectAt = 0;
bool inspectPosted = false;

unsigned long lastHb = 0;
unsigned long lastWt = 0;
unsigned long lastLive = 0;
unsigned long wifiAt = 0;
unsigned long wifiDot = 0;
unsigned long emptyIdleAt = 0;
unsigned long emptySince = 0;
unsigned long ignoreEmptyUntil = 0;
unsigned long lastFrame = 0;
unsigned long lastDecide = 0;
String serialBuf = "";
unsigned long serialAt = 0;

void servoSweep(int pin, int pushUs, int homeUs);
bool servoDriverInit();
void beginInspect();
bool gramsStable();
bool readAdc(long* out);
bool hxRawOk(long adc);
bool hxStuck(long v);
void sizeSweep(const String& cls, bool force);
bool applyEmptyZero(long adc, const char* why);
void servoStop();
void servoPass();
void servoReject();
void camServoWrite(int us);
#if EGG_DEVKIT
void qualityServoWrite(int us);
static void gateAndQualityTogether(int gateUs, int qualityUs);
#endif
void servoHold(int pin, int us, int holdMs);
void claimServoGpio(int pin);
void servoReattach();
#if ARDUINO_LOCAL
void localGateAfterWeight();
#endif
#if EGG_DEVKIT
void testAllServos();        // Serial: all | servos | horn ï¿½ every station horn once
void parkAllServosMiddle();  // Serial: mid | home | park ï¿½ all horns to middle
bool bootComponentCheck(bool hxOk);
int hxStabilityCheck(const char* tag);  // 0=FAIL 1=WARN 2=PASS
#endif
bool commitEggResult(float lockG);
float displayGrams(float rawG);
float serialGramsFromD(long d);
float cellGramsFromD(long d);
float actualGrams(long d);
long softCalD(long* buf, int n);
long softSpanD(long* buf, int n);
long softTrimSpanD(long* buf, int n);
#if EGG_DEVKIT
bool tareMedianNow(const char* why);
void autoSoftC50IfNeeded();
void serviceAutoC50(long dNow, float dEma);
bool autoLearnFactorFromBend(long d);  // true = first cal only, skip RESULT
long medianLong(long* a, int n);
void servoPausePulses();
void servoResumePulses();
void serviceHornPwm();
#endif
void postWeight(float g);
void postWeightEx(float g, const char* sizeCls, const char* measStatus, bool commitEgg);

#if EGG_DEVKIT
float softGramsFromD(long d);
// Fallback size from delta if grams unavailable (uses c50 or soft 18?=50g).
String sizeClassFromD(long d) {
  if (d < 0) d = -d;
  if (d < 10) return "";
  float g = softGramsFromD(d);
  if (g < EMPTY_THRESHOLD_G) return "";
  if (g < SMALL_MIN_G) return "pewee";
  if (g < MEDIUM_MIN_G) return "small";
  if (g < LARGE_MIN_G) return "medium";
  if (g < XL_MIN_G) return "large";
  if (g < JUMBO_MIN_G) return "extraLarge";
  return "jumbo";
}
#endif

// Bands (g): PW 40-49.9 | S 50-54.9 | M 55-59.9 | L 60-64.9 | XL 65-69.9 | J 70-90.0
String sizeClassOf(float g) {
  float w = g;
  if (w < 0) w = 0;
  if (w < PEWEE_MIN_G) return "";             // < 40.0 — no class
  if (w < SMALL_MIN_G) return "pewee";        // [40.0, 50.0)
  if (w < MEDIUM_MIN_G) return "small";       // [50.0, 55.0)
  if (w < LARGE_MIN_G) return "medium";       // [55.0, 60.0)
  if (w < XL_MIN_G) return "large";           // [60.0, 65.0)
  if (w < JUMBO_MIN_G) return "extraLarge";   // [65.0, 70.0)
  if (w <= JUMBO_MAX_G) return "jumbo";       // [70.0, 90.0]
  return "";                                  // > 90.0 — overload / not weight
}

String gradeOf(const String& s) {
  if (s == "pewee" || s == "peewee") return "PEWEE";
  if (s == "small") return "SMALL";
  if (s == "medium") return "MEDIUM";
  if (s == "large") return "LARGE";
  if (s == "extraLarge" || s == "extralarge" || s == "xl") return "EXTRA LARGE";
  if (s == "jumbo") return "JUMBO";
  return "JUMBO";
}

// Soft wood cell: raw counts are NOT grams. factor~1.0 made every egg ~18g = SMALL.
float scaleFactorNow() {
  float f = factor;
#if EGG_DEVKIT
#if LOAD_CELL_KG == 1 && SIMPLE_CELL_UI
  // Automated station ï¿½ always the built-in factor (no typed c50).
  return CELL_COUNTS_PER_GRAM;
#elif LOAD_CELL_KG == 1
  // Prefer typed/learned c50. 1kg eggs are ~400ï¿½2000 counts/g ï¿½ reject bogus ~1.0 factors.
  if (!calIsSoftAuto && calRestD >= 200 && calKnownG >= 40.0f) {
    float fCal = (float)calRestD / calKnownG;
    if (fCal >= 200.0f && fCal <= 2500.0f) f = fCal;
  } else if (f < 200.0f || f > 5000.0f) {
    f = CELL_COUNTS_PER_GRAM;
  }
#else
  if (calRestD >= 12 && calKnownG >= 40.0f) {
    float fCal = (float)calRestD / calKnownG;
    if (fCal >= FACTOR_MIN && fCal <= FACTOR_MAX) f = fCal;
  } else if (f >= 0.80f && f <= 1.25f) {
    f = SOFT_FACTOR;
  }
#endif
#endif
  if (f < FACTOR_MIN || f > FACTOR_MAX || f < 0.0001f) f = FACTOR_DEFAULT;
#if EGG_DEVKIT && LOAD_CELL_KG == 1
  if (f < 200.0f || f > 5000.0f) f = CELL_COUNTS_PER_GRAM;
#endif
  return f;
}

// IoT grams from raw delta ï¿½ one path for FSM, Serial UI, and /weight.
float cellGramsFromD(long d) {
  if (d < 0) d = -d;
  float f = scaleFactorNow();
#if EGG_DEVKIT && LOAD_CELL_KG == 1
  if (f < 0.5f) f = CELL_COUNTS_PER_GRAM;
#else
  if (f < 0.5f) f = FACTOR_DEFAULT;
#endif
  float g = (float)d / f;
  if (g < 0) g = 0;
  return g;
}

#if EGG_DEVKIT
// Map resting delta ? size grams. Soft pad compresses M/L/J ï¿½ stretch above 48g
// so a jumbo that only moves a few counts past 50g still reaches JUMBO lane.
float softGramsFromD(long d) {
  if (d < 0) d = -d;
#if LOAD_CELL_KG == 1
  // Same Bogde path as live weigh ï¿½ never invent grams from refD=18.
  return cellGramsFromD(d);
#else
  float refD = (calRestD >= 12) ? (float)calRestD : 18.0f;
  if (refD < 12.0f) refD = 18.0f;
  float g = 50.0f * ((float)d / refD);
  if (g < 0) g = 0;
  if (g > LIVE_MAX_G) g = LIVE_MAX_G;
  return g;
#endif
}
#endif

float serialGramsFromD(long d) {
  if (d < 0) d = -d;
  // True Bogde grams = delta / factor (c50 or soft 0.36). Accurate mass.
  float g = (float)d / scaleFactorNow();
  if (g < 0) g = 0;
  if (g > LIVE_MAX_G) g = LIVE_MAX_G;
  return g;
}
float actualGrams(long d) {
  return serialGramsFromD(d) / DISPLAY_SCALE;
}

#if EGG_DEVKIT
// High-resolution soft-cell lock: settle ? many samples ? trimmed cluster mean.
float lastSampleRestDf = 0;  // filled by sampleRestDelta

long sampleRestDelta(int reads, unsigned long settleMs, long* peakOut) {
  if (peakOut) *peakOut = 0;
  lastSampleRestDf = 0;
  servoPausePulses();
#if EGG_DEVKIT
  latchSckLow();
#endif
  // Discard ring-down after servo EMI (soft cell needs this or grams jump).
  unsigned long settle = settleMs ? settleMs : 1200UL;
  if (settle < 800UL) settle = 800UL;
  delay(settle);
  // Throw away first few after wake.
  for (int i = 0; i < 6; i++) {
    long junk = 0;
    hxReadOnce(&junk);
    delay(40);
  }

  long buf[64];
  int n = 0;
  long peak = 0;
  long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
  if (!hxRawOk(zero)) {
    servoResumePulses();
    return -1;
  }
  int want = reads;
  if (want < 40) want = 40;
  if (want > 64) want = 64;
  for (int i = 0; i < want && n < 64; i++) {
    long adc = 0;
    // Prefer averaged readAdc; fall back to single if batch fails.
    bool ok = readAdc(&adc);
    if (!ok) {
      ok = hxReadOnce(&adc) && hxRawOk(adc) && !hxStuck(adc);
    }
    if (ok && hxRawOk(adc) && !hxStuck(adc)) {
      long d = adc - zero;
      if (d < 0) d = -d;
      if (d > 2800L) {  // HX_MAX_DELTA (declared later)
        delay(40);
        continue;
      }
      if (d > peak) peak = d;
      buf[n++] = d;
    }
    delay(45);
  }
  servoResumePulses();
  if (peakOut) *peakOut = peak;
  if (n < 14) return -1;

  // Use settled second half only.
  int start = n / 3;  // drop first third (still settling)
  long* use = buf + start;
  int un = n - start;
  if (un < 12) {
    use = buf;
    un = n;
  }

  long med = softCalD(use, un);
  // Cluster around median ï¿½ radius scales with bend size (soft cell d~1800).
  long radius = 14;
  if (emptyNoiseD > 8) radius = emptyNoiseD + 6;
  if (med > 80) radius = med / 8;
  if (radius < 10) radius = 10;
  if (radius > 200) radius = 200;
  float csum = 0;
  int cn = 0;
  for (int i = 0; i < un; i++) {
    long dd = use[i] - med;
    if (dd < 0) dd = -dd;
    if (dd <= radius) {
      csum += (float)use[i];
      cn++;
    }
  }
  float dFloat;
  long out;
  if (cn >= 6) {
    dFloat = csum / (float)cn;
    out = (long)(dFloat + 0.5f);
  } else {
    out = med;
    dFloat = (float)med;
  }
  lastSampleRestDf = dFloat;
  lastEggLockDf = dFloat;
  // Hand slam only when small bends ï¿½ large soft-cell d always flickers.
  if (out < 80 && peak >= out + 60 && peak >= 90) return -2;
  if (out >= 80 && peak > out * 2 && peak >= out + 200) return -2;
  return out;
}

// Grams from float delta ï¿½ light eggs differ by ~1ï¿½3 counts; float mean recovers that.
float serialGramsFromDf(float d) {
  if (d < 0) d = -d;
  float g = d / scaleFactorNow();
  if (g < 0) g = 0;
  if (g > LIVE_MAX_G) g = LIVE_MAX_G;
  return g;
}

#endif

float displayGrams(float rawG) {
  float g = rawG * DISPLAY_SCALE;
  if (g < 0) g = 0;
  if (g > LIVE_MAX_G) g = LIVE_MAX_G;
  return g;
}

#if EGG_DEVKIT
long medianLong(long* a, int n) {
  if (n <= 0) return 0;
  for (int i = 0; i < n; i++) {
    for (int j = i + 1; j < n; j++) {
      if (a[j] < a[i]) {
        long t = a[i];
        a[i] = a[j];
        a[j] = t;
      }
    }
  }
  return a[n / 2];
}
#endif

#if SIMPLE_CELL_UI
// Digital-scale style Serial UI:
//   boot ? zero ? ready ? weighing egg ? live current weightï¿½ ? locked current weight
// 0=boot 1=ready 2=live weighing 3=locked result
static uint8_t scaleUiPhase = 0;
static float scaleUiLastLiveG = -999.0f;
static unsigned long scaleUiLiveAt = 0;

static void scaleUiBoot(float preG) {
  (void)preG;
  if (scaleUiPhase != 0) return;
  // The number before zero is empty-pad drift. After zero the pad is 0.00 g.
  Serial.println("current weight: 0.00 g");
  Serial.println("setting current weight as zero");
  Serial.println("weighing is ready");
  EGG_FLUSH();
  scaleUiPhase = 1;
  scaleUiLastLiveG = 0;
  scaleUiLiveAt = 0;
}
static void scaleUiWeighingEgg() {
  if (scaleUiPhase == 2 || scaleUiPhase == 3) return;
  Serial.println("weighing egg");
  EGG_FLUSH();
  scaleUiPhase = 2;
  // Keep lastLiveG / liveAt ï¿½ resetting them caused instant 0.00 UART floods.
  scaleUiLastLiveG = -1.0f;  // force first real grams to count as a jump
}
static void scaleUiLive(float g) {
  // True load-cell grams only (?raw / factor). Median of recent samples kills
  // 0?egg flicker ï¿½ does NOT invent or stretch mass.
  if (scaleUiPhase == 0 || scaleUiPhase == 3) return;
  if (g < 0) g = 0;
  if (g > LIVE_MAX_G) g = LIVE_MAX_G;
  if (g < 0.4f) g = 0;
  // Ready/idle: boot + backToReady already printed 0.00 ï¿½ never stream empty.
  if (scaleUiPhase == 1 && g < 0.4f) return;
  unsigned long t = millis();
  static float ring[5];
  static uint8_t ri = 0, rn = 0;
  ring[ri] = g;
  ri = (uint8_t)((ri + 1) % 5);
  if (rn < 5) rn++;
  float tmp[5];
  for (uint8_t i = 0; i < rn; i++) tmp[i] = ring[i];
  for (uint8_t i = 0; i < rn; i++) {
    for (uint8_t j = (uint8_t)(i + 1); j < rn; j++) {
      if (tmp[j] < tmp[i]) {
        float x = tmp[i];
        tmp[i] = tmp[j];
        tmp[j] = x;
      }
    }
  }
  // If majority of samples are egg-weight, ignore empty dips in the median.
  uint8_t heavy = 0;
  for (uint8_t i = 0; i < rn; i++) {
    if (ring[i] >= 15.0f) heavy++;
  }
  if (heavy * 2 >= rn && rn >= 3) {
    float hi[5];
    uint8_t hn = 0;
    for (uint8_t i = 0; i < rn; i++) {
      if (ring[i] >= 15.0f) hi[hn++] = ring[i];
    }
    for (uint8_t i = 0; i < hn; i++) {
      for (uint8_t j = (uint8_t)(i + 1); j < hn; j++) {
        if (hi[j] < hi[i]) {
          float x = hi[i];
          hi[i] = hi[j];
          hi[j] = x;
        }
      }
    }
    g = hi[hn / 2];
  } else {
    g = tmp[rn / 2];
  }
  if (g < 0.4f) g = 0;
  // Still empty while "weighing" ï¿½ wait for backToReady; do not spam 0.00.
  if (g < 0.4f) return;
  float dg = g - scaleUiLastLiveG;
  if (dg < 0) dg = -dg;
  // Hard floor so HX711 loop (~every 2ï¿½5 ms) can never flood UART / starve WiFi.
  if (scaleUiLiveAt != 0 && (t - scaleUiLiveAt) < 400UL) return;
  bool same = (dg < 0.25f) && (scaleUiLiveAt != 0);
  bool due = (scaleUiLiveAt == 0) || ((t - scaleUiLiveAt) >= 1000UL);
  bool jumped = (dg >= 5.0f) && (scaleUiLiveAt != 0);
  if (same && !due) return;
  if (!due && !jumped) return;
  scaleUiLiveAt = t;
  scaleUiLastLiveG = g;
  Serial.printf("current weight: %.2f g\n", g);
}
static void scaleUiResult(float g) {
  if (scaleUiPhase == 3) return;  // one locked reading
  if (g < 0) g = 0;
  Serial.printf("current weight: %.2f g\n", g);  // resting grams, egg sitting on the pad
  EGG_FLUSH();
  scaleUiPhase = 3;
}
static void scaleUiBackToReady() {
  if (scaleUiPhase == 1) return;
  Serial.println("setting current weight as zero");
  Serial.printf("current weight: %.2f g\n", 0.0f);
  Serial.println("weighing is ready");
  EGG_FLUSH();
  scaleUiPhase = 1;
}
static void scaleUiCurrent(float g) {
  if (scaleUiPhase == 0) scaleUiBoot(g);
  else if (g >= WEIGH_ACCEPT_MIN_G) scaleUiResult(g);
  else if (scaleUiPhase != 1) scaleUiBackToReady();
}
static void scaleUiZeroing() { /* folded into boot / backToReady */
}
static void scaleUiReady() {
  if (scaleUiPhase == 0) scaleUiBoot(0);
  else if (scaleUiPhase != 1 && scaleUiPhase != 2) scaleUiBackToReady();
}
static bool weighInAcceptBand(float g) {
  return (g >= WEIGH_ACCEPT_MIN_G && g <= WEIGH_ACCEPT_MAX_G);
}
#endif

// Print EMPTY / Ready. Only snap tare when wood looks empty (never tare with egg residual).
void printIdleScale(long delta) {
  (void)delta;
  long z = emptyAdc != 0 ? emptyAdc : idleAdc;
  long dSnap = 0;
  if (hxRawOk(hxLastRaw) && hxRawOk(z)) {
    dSnap = hxLastRaw - z;
    if (dSnap < 0) dSnap = -dSnap;
  }
  // Snap zero only when truly empty â€” never while 50g/egg still on pad after c50.
  if (hxRawOk(hxLastRaw) && (z == 0 || dSnap < 8)) {
    emptyAdc = hxLastRaw;
    idleAdc = hxLastRaw;
    clearEmptyAdc = hxLastRaw;
    haveClearEmpty = true;
    haveIdle = true;
  }
  lastEmptyG = 0;
#if SIMPLE_CELL_UI
  scaleUiBackToReady();  // once only
#elif !SCALE_ONLY
  Serial.println();
  Serial.println("Egg Detected: NO");
  Serial.println("Weight: 0.00 g");
  Serial.println("Status: WAITING");
  Serial.printf("Ready egg %d\n", eggCount + 1);
#endif
#if EGG_DEVKIT
  eggSession = false;
#if !SIMPLE_CELL_UI && !SCALE_ONLY
#if GATE_FROM_FARM
  Serial.println("Ready ï¿½ put egg on pad (no typing)");
#else
  Serial.println("Put egg on pad, then type: egg");
#endif
  EGG_FLUSH();
#endif
#endif
  needIdlePrint = false;
  idleShownOk = true;
#if EGG_DEVKIT && (GATE_FROM_FARM || SCALE_ONLY)
  awaitNextEgg = true;  // SCALE_ONLY must auto-weigh (no typed egg)
#else
  awaitNextEgg = false;
#endif
  mustSeeEmpty = false;
  sessionDone = false;
  eggSeenHits = 0;
  // Do NOT clear eggResultPrinted / force empty latch here ï¿½ that caused
  // ghost weighs (empty=1 while d=235) and RESULT after egg already gone.
  weightShown = false;
  announceEggRemoved = false;
  eggSession = false;
  clearSinceAt = 0;
  sessionBestRestG = 0;
  sessionPeakD = 0;
  weighCooldownUntil = millis() + 800UL;
#if EGG_DEVKIT
  padArrivalSeen = false;
  padArrivalAt = 0;
  padArrivalHits = 0;
  padEmptyHits = 0;
#if SCALE_ONLY
  // Only arm empty when pad is truly quiet ï¿½ never with residual d=100+.
  {
    long z = emptyAdc != 0 ? emptyAdc : idleAdc;
    long dChk = 0;
    if (hxRawOk(hxLastRaw) && hxRawOk(z)) {
      dChk = hxLastRaw - z;
      if (dChk < 0) dChk = -dChk;
    }
    if (dChk < 40) {
      applyEmptyZero(hxLastRaw, "scale-only idle");
      forceResetDEma = true;
      dEmaAbs = 0;
      padEmptyLatched = true;
      padEmptyBaseD = 0;
      sawEmptySinceWeigh = true;
      eggResultPrinted = false;
      mustSeeEmpty = false;
      needForceRezero = false;
      nextEggArmAfter = 0;
    } else {
      // Do NOT set needForceRezero / eggResultPrinted ï¿½ that froze Serial
      // on "Lift egg for tare" and blocked EMPTY forever.
      padEmptyLatched = false;
      sawEmptySinceWeigh = false;
      eggResultPrinted = false;
      mustSeeEmpty = true;
      needForceRezero = false;
      nextEggArmAfter = 0;
    }
  }
#else
#if !SIMPLE_CELL_UI
  Serial.println("Status: WAITING ï¿½ confirm EMPTY, then put egg on CELL");
#endif
#endif
#endif
}

// Read the cell now and print empty/static grams (Serial: static).
void printCurrentStaticWeight() {
  long adc = 0;
  if (readAdc(&adc) && hxRawOk(adc) && !hxStuck(adc)) {
    hxLastRaw = adc;
  }
  // Force tare + EMPTY banner even if residual looked like grams.
  printIdleScale(0);
}

void printEggRemoved(long delta) {
  (void)delta;
  emptyAdcAtEgg = 0;
  lastEmptyG = 0;
#if !SIMPLE_CELL_UI && !SCALE_ONLY
  Serial.println();
  Serial.println("========== EGG REMOVED ==========");
  Serial.println("================================");
#endif
  announceEggRemoved = false;
  // MUST clear result lock or next egg never arms (your 2nd egg stuck).
  eggResultPrinted = false;
  eggSeenHits = 0;
  eggGoneHits = 0;
  eggSession = false;
  eggSessionAt = 0;
  weightShown = false;
  postedEgg = false;
  sizeDone = false;
  sessionBestRestG = 0;
  sessionPeakD = 0;
  liveG = 0;
  scaleG = 0;
  lastStableG = 0;
  sessionDone = false;
#if EGG_DEVKIT
  padArrivalSeen = false;
  padArrivalAt = 0;
  settleQuietAt = 0;
  keepEggD = 0;
  // Must re-confirm real EMPTY before next detect (stops empty-pad auto-weigh).
  needForceRezero = true;
  forceRezeroAfter = millis() + 800UL;
  sawEmptySinceWeigh = false;
  padEmptyLatched = false;
  padEmptyHits = 0;
  padEmptyBaseD = 0;
  mustSeeEmpty = true;
  nextEggArmAfter = millis() + 2500UL;
  eggDetectArmAfter = millis() + 3000UL;
#endif
  printIdleScale(0);
#if EGG_DEVKIT && !SIMPLE_CELL_UI
  Serial.println("Ready ï¿½ confirm EMPTY, then put next egg");
#endif
}

void clearEggToEmpty(long dNow);  // defined after smoothD / holdPeakD

#if EGG_DEVKIT
// Slow Serial lines so weigh steps are readable in Serial Monitor.
static void weighPrint(const char* line) {
  Serial.println(line);  // no flush/delay ï¿½ those froze Serial on egg place
}
static void weighPrintf(const char* fmt, ...) {
  char buf[160];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(buf, sizeof(buf), fmt, ap);
  va_end(ap);
  Serial.println(buf);
}
#endif

// SMARTSORT Serial lock print (egg on cell ? stable grams + size + SORT).
void printEggResult(float g) {
  if (eggResultPrinted) return;
  float w = displayGrams(g);
  if (w < 0) w = 0;
  // Always class from measured grams ï¿½ NEVER softGramsFromD (that made 36g ? JUMBO).
  String cls = sizeClassOf(g);
#if EGG_DEVKIT && LOAD_CELL_KG == 1 && !SCALE_ONLY
  if (!cls.length() && w >= WEIGH_ACCEPT_MIN_G && w <= WEIGH_ACCEPT_MAX_G) {
    if (w < MEDIUM_MIN_G) cls = "small";
    else if (w < LARGE_MIN_G) cls = "medium";
    else if (w < JUMBO_MIN_G) cls = "large";
    else cls = "jumbo";
  }
#endif
  // Outside 50ï¿½85 g: report weight, do not invent SMALL/JUMBO.
  if (!cls.length()) {
    eggResultPrinted = true;
    sessionDone = true;
    announceEggRemoved = true;
    awaitNextEgg = false;
    needIdlePrint = false;
    pendingSize = "";
#if SIMPLE_CELL_UI
    scaleUiResult(w);
#elif !SCALE_ONLY
    Serial.println();
    Serial.println("========== EGG RESULT ==========");
    Serial.println("Egg Detected: YES");
    Serial.printf("Weight: %.2f g\n", w);
    if (w < SMALL_MIN_G)
      Serial.println("Egg Size: OUTSIDE (<50 g)");
    else
      Serial.println("Egg Size: OUTSIDE (>85 g)");
    Serial.println("Status: STABLE");
    Serial.println("================================");
#endif
    return;
  }
  eggResultPrinted = true;
  sessionDone = true;
  announceEggRemoved = true;
  awaitNextEgg = false;
  needIdlePrint = false;
  pendingSize = cls;
  eggCount++;
  int lane = 4;
  if (pendingSize.equalsIgnoreCase("small")) lane = 1;
  else if (pendingSize.equalsIgnoreCase("medium")) lane = 2;
  else if (pendingSize.equalsIgnoreCase("large")) lane = 3;
#if SIMPLE_CELL_UI
  scaleUiResult(w);  // prints locked current weight once
  Serial.printf("========== WEIGHT RESULT ==========\n");
  Serial.printf("Weight: %.2f g\n", w);
  Serial.printf("Egg Size: %s\n", gradeOf(pendingSize).c_str());
  Serial.printf("? SORT lane %d\n", lane);
  Serial.println("==================================");
  EGG_FLUSH();
#elif SCALE_ONLY
  (void)lane;
#elif EGG_DEVKIT
  long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
  Serial.println();
  Serial.println("========== EGG RESULT ==========");
  Serial.println("Egg Detected: YES");
  Serial.printf("Weight: %.2f g\n", w);
  Serial.printf("Egg Size: %s\n", gradeOf(pendingSize).c_str());
  Serial.println("Status: STABLE");
  Serial.printf("baseline_raw=%ld  lock_d=%ld  factor=%.6f\n",
                zero, lastEggLockD, scaleFactorNow());
  Serial.printf("? SORT lane %d then PUSH\n", lane);
  Serial.println("================================");
#else
  Serial.println();
  Serial.println("Egg Detected: YES");
  Serial.printf("Weight: %.2f g\n", w);
  Serial.printf("Egg Size: %s\n", gradeOf(pendingSize).c_str());
  Serial.println("Status: STABLE");
  Serial.printf("? SORT lane %d then PUSH\n", lane);
#endif
}

// Soft cal helpers ï¿½ used by DevKit egg lock AND CAM c50 (#else) path.
long softCalD(long* buf, int n) {
  if (n <= 0) return 0;
  if (n == 1) return buf[0];
  long tmp[64];
  int m = n;
  if (m > 64) m = 64;
  for (int i = 0; i < m; i++) tmp[i] = buf[i];
  for (int i = 0; i < m; i++) {
    for (int j = i + 1; j < m; j++) {
      if (tmp[j] < tmp[i]) {
        long t = tmp[i];
        tmp[i] = tmp[j];
        tmp[j] = t;
      }
    }
  }
  int lo = (m >= 8) ? (m / 5) : 0;
  int hi = (m >= 8) ? (m - m / 5) : m;
  if (hi <= lo) {
    lo = 0;
    hi = m;
  }
  int use = hi - lo;
  return tmp[lo + use / 2];
}

long softSpanD(long* buf, int n) {
  if (n <= 0) return 0;
  long lo = buf[0], hi = buf[0];
  for (int i = 1; i < n; i++) {
    if (buf[i] < lo) lo = buf[i];
    if (buf[i] > hi) hi = buf[i];
  }
  return hi - lo;
}

// Span after dropping outer 25% ï¿½ soft flicker min/max must not fail c50.
long softTrimSpanD(long* buf, int n) {
  if (n <= 0) return 0;
  if (n < 8) return softSpanD(buf, n);
  long tmp[64];
  int m = n;
  if (m > 64) m = 64;
  for (int i = 0; i < m; i++) tmp[i] = buf[i];
  for (int i = 0; i < m; i++) {
    for (int j = i + 1; j < m; j++) {
      if (tmp[j] < tmp[i]) {
        long t = tmp[i];
        tmp[i] = tmp[j];
        tmp[j] = t;
      }
    }
  }
  int a = m / 4;
  int b = m - 1 - (m / 4);
  if (b <= a) return softSpanD(buf, n);
  return tmp[b] - tmp[a];
}

#if EGG_DEVKIT
// Best accuracy on soft cell: mean of samples within ï¿½radius of median (kills dips+slams).
long softClusterD(long* buf, int n) {
  if (n <= 0) return 0;
  if (n == 1) return buf[0];
  long med = softCalD(buf, n);
  long sum = 0;
  int cnt = 0;
  for (int i = 0; i < n; i++) {
    long d = buf[i] - med;
    if (d < 0) d = -d;
    if (d <= SOFT_CLUSTER_RADIUS) {
      sum += buf[i];
      cnt++;
    }
  }
  if (cnt < 3) return med;
  return (sum + cnt / 2) / cnt;
}

// Alias kept for c50/v50 call sites ï¿½ cluster is more accurate than upper-half.
long softRestD(long* buf, int n) {
  return softClusterD(buf, n);
}

// After ENTRANCE moves: pad shakes ï¿½ clear egg latch and block CELL until quiet.
void noteEntranceScaleShock() {
  // ENTRANCE shakes the 1 kg cell hard ï¿½ clear latch, then re-arm empty after quiet.
  entranceScaleQuietUntil = millis() + 2500UL;
  eggDetectArmAfter = millis() + 3000UL;  // no fake egg from servo shake
  forceResetDEma = true;
  padEmptyLatched = false;
  padEmptyHits = 0;
  padEmptyBaseD = 0;
  padArrivalSeen = false;
  padArrivalAt = 0;
  padArrivalHits = 0;
  keepEggD = 0;
  settleQuietAt = 0;
  if (!eggSession && !weightShown && !eggResultPrinted) {
    weighArmedClean = false;
  }
}

// True while SORT/PUSH/entrance motion would shake the load cell.
bool scaleMotionBusy() {
  if (sortCycleBusy || pushArmed || pushReturn) return true;
  if (millis() < gateHoldUntil) return true;
  // ENTRANCE EMI spikes HX711 (log: empty d=2000ï¿½20000 while TOP). Always quiet then.
  if (entranceDownBusy || entranceMovingUp) return true;
  if (millis() < entranceScaleQuietUntil) return true;
  return false;
}

float pctErrorG(float measured, float reference) {
  if (reference < 0.5f) return 0;
  float e = measured - reference;
  if (e < 0) e = -e;
  return (e / reference) * 100.0f;
}
#endif

// Print only if already in real egg gram range â€” never invent JUMBO from noise.
bool commitEggResult(float lockG) {
  // One egg â†’ one result. Never print twice for the same session.
  if (eggResultPrinted || weightShown) return true;
#if EGG_DEVKIT && GATE_FROM_FARM
  // Crack/Dirty never weigh ï¿½ only Clean goes to HX711 ? SORT ? PUSH.
  if (rejectedEgg || farmSortResult[0] == 'R' || !strncmp(farmCamResult, "Crack", 5) || !strncmp(farmCamResult, "Dirty", 5)) {
#if !SERIAL_WEIGHT_ONLY
    Serial.println("Skip weigh ï¿½ camera Crack/Dirty (no scale)");
#endif
    weighArmedClean = false;
    weighArmedUntil = 0;
    weighArmedAt = 0;
    return false;
  }
#endif
  // Classify from measured grams (not display-clamped) for accuracy.
  float w = lockG;
  if (w < 0) w = 0;
#if SIMPLE_CELL_UI
  // Station UI: still require real egg band for SORT accuracy (was =5g ? mis-class).
  if (w < WEIGH_ACCEPT_MIN_G || w > WEIGH_ACCEPT_MAX_G) return false;
  float minCommitG = WEIGH_ACCEPT_MIN_G;
#else
  // Accept only near S/M/L/J. Ignore lighter noise / heavier overload.
  if (w < WEIGH_ACCEPT_MIN_G || w > WEIGH_ACCEPT_MAX_G) return false;
  float minCommitG = WEIGH_ACCEPT_MIN_G;
#endif
#if EGG_DEVKIT && LOAD_CELL_KG == 1
  {
    long presentD = serialLastD;
    if ((long)(dEmaAbs + 0.5f) > presentD) presentD = (long)(dEmaAbs + 0.5f);
#if SCALE_ONLY
    // After c50 (dï¿½200 for 50g): residual d=40ï¿½90 must not commit.
    long needPresent = 100;
    if (calRestD >= 50) {
      long fromCal = (calRestD * 50L) / 100L;
      if (fromCal > needPresent) needPresent = fromCal;
    }
    if (presentD < needPresent && lastEggLockD < needPresent) {
      static unsigned long lastGoneMsg = 0;
      if (millis() - lastGoneMsg >= 3000UL) {
        lastGoneMsg = millis();
        Serial.printf("Wait ï¿½ egg must stay on pad (d=%ld need=%ld)\n",
                      presentD, needPresent);
      }
      return false;
    }
#else
#if !SIMPLE_CELL_UI
    long needPresent = 70;
    if (calRestD >= 70) needPresent = (calRestD * 50L) / 100L;
    if (needPresent < 70) needPresent = 70;
    // Hops drop instant d ï¿½ keepEggD / last lock prove egg still on pad.
    if (keepEggD > presentD) presentD = keepEggD;
    if (lastEggLockD > presentD) presentD = lastEggLockD;
    if (presentD < needPresent) {
      static unsigned long lastGoneMsg = 0;
      if (millis() - lastGoneMsg >= 3000UL) {
        lastGoneMsg = millis();
        Serial.printf("Wait ï¿½ egg must stay on pad (d=%ld need=%ld)\n",
                      presentD, needPresent);
      }
      return false;
    }
#endif
#endif
  }
#if SCALE_ONLY
  // Prefer cal-ratio grams; never invent a class from residual noise.
  if (lastEggLockD >= 25) {
    float scaled = w;
    if (calRestD >= 28 && calKnownG >= 40.0f) {
      scaled = calKnownG * ((float)lastEggLockD / (float)calRestD);
    } else if (factor >= FACTOR_MIN) {
      scaled = (float)lastEggLockD / factor;
    }
    if (scaled < 0) scaled = 0;
    lockG = scaled;
    w = displayGrams(lockG);
  }
  // After known-weight cal: reject residual ï¿½eggsï¿½ under ~45 g.
  minCommitG = (!calIsSoftAuto && calRestD >= 28) ? 45.0f : 8.0f;
#elif !SIMPLE_CELL_UI
  if (w < minCommitG && lastEggLockD > 0 && calRestD >= 70 && calKnownG >= 40.0f) {
    float scaled = calKnownG * ((float)lastEggLockD / (float)calRestD);
    if (scaled >= minCommitG && scaled <= MAX_EGG_G) {
      lockG = scaled;
      w = displayGrams(lockG);
    }
  }
#endif
  // SIMPLE_CELL_UI: lockG stays HX711 grams (?raw / factor) ï¿½ no invent/rescale.
#endif
  if (w < minCommitG) {
#if !SIMPLE_CELL_UI
    static unsigned long lastLowMsgAt = 0;
    if (millis() - lastLowMsgAt >= 4000UL) {
      lastLowMsgAt = millis();
      Serial.printf("Still weighingï¿½ %.0fg d=%ld (need =%.0fg)\n",
                    w, lastEggLockD, minCommitG);
    }
#endif
    return false;
  }
  String cls = sizeClassOf(lockG);
#if SCALE_ONLY
  // Outside 50ï¿½85 g still commits Weight once; class = OUTSIDE (do not clamp into Jumbo).
#elif SIMPLE_CELL_UI
  // Report real grams; class from bands only (no clamp into Jumbo).
  if (!cls.length() && w >= SMALL_MIN_G && w < MEDIUM_MIN_G) cls = "small";
  if (!cls.length() && w >= JUMBO_MIN_G && w <= WEIGH_ACCEPT_MAX_G) cls = "jumbo";
  if (!cls.length() && w >= WEIGH_ACCEPT_MIN_G && w < SMALL_MIN_G) cls = "small";
  if (!cls.length()) return false;
#else
  // 30ï¿½50g ? SMALL; 50ï¿½55 M, 55ï¿½60 L path via sizeClassOf; up to 70 ok.
  if (!cls.length() && w >= WEIGH_ACCEPT_MIN_G && w < SMALL_MIN_G) {
    cls = "small";
#if !SIMPLE_CELL_UI
    Serial.printf("Light egg %.1fg ? SMALL lane (under 50g band)\n", w);
#endif
  }
  if (!cls.length() && w >= JUMBO_MIN_G && w <= WEIGH_ACCEPT_MAX_G) {
    cls = "jumbo";
  }
  if (!cls.length()) {
#if !SIMPLE_CELL_UI
    Serial.printf("Weight %.1f g ï¿½ not in S/M/L/J band, not committed\n", w);
#endif
    return false;
  }
  if (w > MAX_EGG_G) {
    lockG = MAX_EGG_G;
    w = MAX_EGG_G;
  }
#endif
  weightShown = true;
  sessionDone = true;
  eggSession = false;  // stop lock loop immediately after one result
#if EGG_DEVKIT
  eggSeenHits = 0;
  weighArmedClean = false;  // Clean latch consumed by a committed weigh
  weighArmedUntil = 0;
  weighArmedAt = 0;
  padEmptyLatched = false;
  padArrivalSeen = false;
  padArrivalAt = 0;
  padArrivalHits = 0;
  needForceRezero = true;
  forceRezeroAfter = millis() + 1500UL;  // wait PUSH + wood settle before tare
  sawEmptySinceWeigh = false;
  needPostGateTare = true;
  nextEggArmAfter = millis() + 3500UL;  // no next detect until empty confirmed
  padEmptyLatched = false;
#endif
  liveG = lockG;
  scaleG = lockG;
  lastStableG = lockG;
  pendingSize = cls;
  printEggResult(lockG);
#if SCALE_ONLY
  postedEgg = true;
  sizeDone = true;  // no SORT/PUSH ï¿½ lift egg by hand for next
#elif EGG_DEVKIT
  // Station always SORT?PUSH after RESULT (ARDUINO_LOCAL=0 was skipping sizeSweep).
  postedEgg = true;
  inspectedEgg = true;
  camRejectDone = true;
  rejectedEgg = (farmSortResult[0] == 'R');
  sizeDone = false;
  pushArmed = false;
  pushReturn = false;
  sortCycleBusy = false;
  sizeSweep(pendingSize, true);
  // Stable FSM lock ? measured (not uncalibrated placeholder).
  postWeightEx(displayGrams(lockG), pendingSize.c_str(), "measured", true);
#else
  postWeightEx(displayGrams(lockG), pendingSize.c_str(), "measured", true);
#endif
  return eggResultPrinted;
}

#if EGG_DEVKIT
void servoPausePulses() {
  // Quiet PUSH/SORT for HX711. Keep GATE soft-PWM if Clean/Crack is open ï¿½
  // killing P14 here made "Clean" look like the gateway never opened.
  if (servoTimer && servoTimerRunning) {
    esp_timer_stop(servoTimer);
    servoTimerRunning = false;
  }
  for (int i = 0; i < 4; i++) {
    if (servoPins[i] == ENTRANCE_PIN) continue;
    if (servoPins[i] == SERVO_CAM_PIN && gateAngle != 0) continue;
    digitalWrite(servoPins[i], LOW);
  }
}
void servoKickDrive();  // defined with servo driver below
void servoResumePulses() {
  servoKickDrive();
}
bool tareMedianNow(const char* why) {
  // Boot = auto-start: short settle, 2 tries max, always accept median + soft c50.
  const bool isBoot = (why && why[0] == 'b');
  servoPausePulses();
#if EGG_DEVKIT
  latchSckLow();
#endif
#if SIMPLE_CELL_UI
  // Instant tare ï¿½ a few reads only (was hundreds of ms of delay).
  for (int i = 0; i < (isBoot ? 2 : 3); i++) {
    long junk = 0;
    hxReadOnce(&junk);
  }
#elif SCALE_ONLY
  delay(isBoot ? 250 : 400);
  for (int i = 0; i < (isBoot ? 2 : 4); i++) {
    long junk = 0;
    hxReadOnce(&junk);
    delay(15);
  }
#else
  delay(isBoot ? 900 : 1600);
  for (int i = 0; i < (isBoot ? 4 : 8); i++) {
    long junk = 0;
    hxReadOnce(&junk);
    delay(30);
  }
#endif

  const long TARE_IQR_OK = 120;
  const long TARE_IQR_SOFT = isBoot ? 2500 : 800;
  long bestSpan = 999999;
  long bestMid = 0;
  bool gotStable = false;
#if SIMPLE_CELL_UI
  const int tareAttempts = 1;
#elif SCALE_ONLY
  const int tareAttempts = isBoot ? 1 : 3;
#else
  const int tareAttempts = isBoot ? 2 : 6;
#endif

  for (int attempt = 0; attempt < tareAttempts; attempt++) {
    long buf[40];
    int n = 0;
#if SIMPLE_CELL_UI
    int wantN = isBoot ? 5 : 8;
    int wantI = isBoot ? 7 : 12;
#elif SCALE_ONLY
    int wantN = isBoot ? 10 : 20;
    int wantI = isBoot ? 14 : 28;
#else
    int wantN = isBoot ? 20 : 40;
    int wantI = isBoot ? 28 : 56;
#endif
    for (int i = 0; i < wantI && n < wantN; i++) {
      long v = 0;
      if (readAdc(&v) && hxRawOk(v) && !hxStuck(v)) {
        buf[n++] = v;
      } else if (hxReadOnce(&v) && !hxStuck(v) && hxRawOk(v)) {
        hxLastRaw = v;
        buf[n++] = v;
      }
#if SIMPLE_CELL_UI
      // no delay ï¿½ HX711 rate-limits itself
#elif SCALE_ONLY
      delay(isBoot ? 12 : 20);
#else
      delay(isBoot ? 30 : 40);
#endif
    }
#if SIMPLE_CELL_UI
    if (n < 3) continue;
#else
    if (n < (isBoot ? 6 : 12)) {
      Serial.printf("Tare retry (%s) ï¿½ few samples n=%d lastRaw=%ld\n",
                    why, n, hxLastRaw);
      delay(200);
      continue;
    }
#endif

    for (int i = 0; i < n; i++) {
      for (int j = i + 1; j < n; j++) {
        if (buf[j] < buf[i]) {
          long x = buf[i];
          buf[i] = buf[j];
          buf[j] = x;
        }
      }
    }
    int a = n / 4;
    int b = n - n / 4;
    if (b <= a + 2) {
      a = 0;
      b = n;
    }
    long mid = buf[(a + b) / 2];
    long q1 = buf[a + (b - a) / 4];
    long q3 = buf[a + (3 * (b - a)) / 4];
    long iqr = q3 - q1;
    if (iqr < 0) iqr = -iqr;

    long sum = 0;
    int cnt = 0;
    long radius = (iqr > 200) ? (iqr / 2) : 80;
    if (radius < 40) radius = 40;
    if (radius > 600) radius = 600;
    for (int i = a; i < b; i++) {
      long d = buf[i] - mid;
      if (d < 0) d = -d;
      if (d <= radius) {
        sum += buf[i];
        cnt++;
      }
    }
    if (cnt >= 4) mid = (sum + cnt / 2) / cnt;

    if (iqr < bestSpan) {
      bestSpan = iqr;
      bestMid = mid;
    }
    if (iqr <= TARE_IQR_OK) {
      gotStable = true;
      bestMid = mid;
      bestSpan = iqr;
      tareSuspect = false;
      break;
    }
    if (iqr <= TARE_IQR_SOFT) {
      gotStable = true;
      bestMid = mid;
      bestSpan = iqr;
      tareSuspect = true;
      Serial.printf("Tare soft-OK (%s) iqr=%ld ï¿½ AUTO zero locked\n", why, iqr);
      break;
    }
    // Boot: first usable median ? start station immediately (no more retries).
    if (isBoot && mid != 0) {
      gotStable = true;
      bestMid = mid;
      bestSpan = iqr;
      tareSuspect = true;
      Serial.printf("Tare BOOT-ACCEPT iqr=%ld idle=%ld ï¿½ AUTO START\n", iqr, mid);
      break;
    }
    Serial.printf("Tare retry (%s) iqr=%ld ï¿½ empty wood, hands off\n", why, iqr);
    delay(200);
  }

  // Always auto-start if we saw any median (boot never blocks on noise).
  if (!gotStable && bestMid != 0) {
    gotStable = true;
    tareSuspect = true;
    Serial.printf("Tare WEAK (%s) iqr=%ld ï¿½ AUTO START anyway\n", why, bestSpan);
  }
  if (!gotStable && hxRawOk(hxLastRaw) && !hxStuck(hxLastRaw)) {
    gotStable = true;
    bestMid = hxLastRaw;
    bestSpan = 9999;
    tareSuspect = true;
    Serial.printf("Tare SNAP raw=%ld ï¿½ AUTO START\n", bestMid);
  }
  if (!gotStable) {
    lastTareSpan = bestSpan;
    tareSuspect = true;
    Serial.printf("TARE fail (%s) ï¿½ station still starts; auto-zero will retry\n", why);
    servoResumePulses();
    return false;
  }

  applyEmptyZero(bestMid, why);
  lastTareSpan = bestSpan;
  lastAutoZeroAt = millis();
  needIdlePrint = false;
  haveIdle = true;

  {
    long absBuf[20];
    int an = 0;
    for (int i = 0; i < 24 && an < 20; i++) {
      long a = 0;
      if (!readAdc(&a) || !hxRawOk(a)) {
        delay(25);
        continue;
      }
      long d = a - bestMid;
      if (d < 0) d = -d;
      absBuf[an++] = d;
      delay(30);
    }
    if (an >= 6) {
      for (int i = 0; i < an; i++) {
        for (int j = i + 1; j < an; j++) {
          if (absBuf[j] < absBuf[i]) {
            long t = absBuf[i];
            absBuf[i] = absBuf[j];
            absBuf[j] = t;
          }
        }
      }
      emptyNoiseD = absBuf[(an * 3) / 4];
      if (emptyNoiseD < 6) emptyNoiseD = 6;
#if LOAD_CELL_KG == 1
      // Use tare IQR ï¿½ do not inflate noiseD to 120 (that forced need>=200, egg d~169 missed).
      emptyNoiseD = bestSpan / 2;
      if (emptyNoiseD < 16) emptyNoiseD = 16;
      if (emptyNoiseD > 60) emptyNoiseD = 60;
#else
      if (emptyNoiseD > 14) emptyNoiseD = 14;
#endif
    }
  }

#if !SCALE_ONLY && !SIMPLE_CELL_UI
  Serial.printf("TARE OK idle=%ld iqr=%ld noiseD=%ld factor=%.4f%s\n",
                bestMid, bestSpan, emptyNoiseD, scaleFactorNow(),
                tareSuspect ? " [WEAK]" : "");
#if AUTO_TARE_C50
  autoSoftC50IfNeeded();
  calLivePending = calIsSoftAuto;
  Serial.println("AUTO ï¿½ leave empty or put egg on pad (no typing)");
#else
  if (calRestD >= 12) {
    Serial.printf("Cal locked: %ldg -> %.0fg\n", calRestD, calKnownG);
  } else {
    Serial.println("Put 50g ? c50, or enable AUTO_TARE_C50");
  }
  Serial.println("NEXT: egg on pad ? type egg");
#endif
#else
#if SIMPLE_CELL_UI && AUTO_TARE_C50
  autoSoftC50IfNeeded();
  calLivePending = calIsSoftAuto;
#endif
  // SCALE_ONLY / SIMPLE UI: quiet tare ï¿½ ready message printed by goOnline.
  (void)bestMid;
  autoSoftC50IfNeeded();
  calLivePending = calIsSoftAuto;
#endif
  servoResumePulses();
  return true;
}

void autoSoftC50IfNeeded() {
#if SIMPLE_CELL_UI && LOAD_CELL_KG == 1
  // Station mode: always automatic ï¿½ fixed factory factor, never wait for typed c50.
  calRestD = 0;
  calKnownG = 0;
  factor = CELL_COUNTS_PER_GRAM;
  gPerCount = 1.0f / factor;
  calIsSoftAuto = false;
  calLivePending = false;
  scale.set_scale(factor);
  saveFactor();
  return;
#endif
  // Keep a REAL cal (typed c50 or first-egg AUTO-CAL) forever.
  if (calRestD >= 12 && !calIsSoftAuto && factor >= FACTOR_MIN && factor <= FACTOR_MAX) {
    return;
  }
  // Already pending AUTO-CAL ï¿½ quiet.
  if (calIsSoftAuto) return;

  // 1kg station: fixed factor, measure every egg (no CAL-only first egg).
  calRestD = 0;
  calKnownG = 50.0f;
  factor = FACTOR_DEFAULT;
  if (factor < FACTOR_MIN) factor = SOFT_FACTOR;
  gPerCount = (factor > 0.0001f) ? (1.0f / factor) : GPC_DEFAULT;
#if LOAD_CELL_KG == 1 && !SCALE_ONLY
  calIsSoftAuto = false;  // every egg ? measured RESULT (no fake 55g / no CAL wait)
#else
  calIsSoftAuto = true;
#endif
  scale.set_scale(factor);
  saveFactor();
#if !SCALE_ONLY && !SIMPLE_CELL_UI
  static bool softBannerOnce = false;
  if (!softBannerOnce) {
    softBannerOnce = true;
    Serial.println("----------------------------------------");
#if LOAD_CELL_KG == 1
    Serial.println("1 kg HX711 CELL FSM (no typing):");
    Serial.println("  1) EMPTY ok ? put egg on CELL");
    Serial.println("  2) settle ? measured Weight ? SORT ? PUSH");
    Serial.println("  3) lift ? EMPTY ? next egg");
#else
    Serial.println("Put known 50 g ? type c50 (optional fine-tune)");
#endif
    Serial.println("----------------------------------------");
  }
#endif
}

void serviceAutoC50(long dNow, float dEma) {
  (void)dNow;
  (void)dEma;
}

// 1 kg: first egg learns factor = d/55 (CAL ONLY). Wood always wobbles ï¿½ do not
// require motionSpanï¿½0 or CAL never finishes (your "wait stillï¿½ / no result").
bool autoLearnFactorFromBend(long d) {
  if (d < 0) d = -d;
  if (!calIsSoftAuto) return false;
  if (d < AUTO_CAL_MIN_D) return false;
#if LOAD_CELL_KG == 1
  static int calSkipHits = 0;
  static int calBandHits = 0;
  static long bestBandD = 0;
  static long calSumD = 0;
  static int calSumN = 0;
  static unsigned long calStartAt = 0;
  const long CAL_D_MAX = 280;
  if (calStartAt == 0) calStartAt = millis();

  long emaD = (long)(dEmaAbs + 0.5f);
  long use = d;
  if (emaD >= EGG_GOOD_D_MIN && emaD <= CAL_D_MAX) use = emaD;
  if (keepEggD >= EGG_GOOD_D_MIN && keepEggD <= CAL_D_MAX) {
    // Blend toward saved quiet bend when instant flickers.
    if (use < EGG_GOOD_D_MIN || use > CAL_D_MAX) use = keepEggD;
  }

  if (use >= EGG_GOOD_D_MIN && use <= CAL_D_MAX) {
    bestBandD = use;
    calSkipHits = 0;
    calBandHits++;
    calSumD += use;
    calSumN++;
    // Wood wobble OK ï¿½ finish after a few in-band samples or ~2.5s.
    long span = motionSpan();
    bool mildOk = (span <= 220) && (calBandHits >= 3);
    bool timeOk = (millis() - calStartAt >= 2500UL) && (calSumN >= 2);
    if (mildOk || timeOk) {
      d = (calSumN > 0) ? (calSumD / calSumN) : bestBandD;
      if (d < EGG_GOOD_D_MIN || d > CAL_D_MAX) d = bestBandD;
      calSkipHits = 0;
      calBandHits = 0;
      calSumD = 0;
      calSumN = 0;
      calStartAt = 0;
      bestBandD = 0;
      // fall through ? learn
    } else {
      if (calBandHits == 1 || (calBandHits % 4) == 0) {
        Serial.printf("AUTO-CAL samplingï¿½ d=%ld span=%ld\n", use, span);
      }
      return true;
    }
  } else {
    calSkipHits++;
    calBandHits = 0;
    Serial.printf("AUTO-CAL wait bandï¿½ d=%ld (need %ldï¿½%ld)\n", use,
                  EGG_GOOD_D_MIN, CAL_D_MAX);
    if (calSkipHits >= 10 && bestBandD >= EGG_GOOD_D_MIN) {
      d = bestBandD;
      calSkipHits = 0;
      calBandHits = 0;
      calSumD = 0;
      calSumN = 0;
      calStartAt = 0;
      bestBandD = 0;
      // fall through
    } else if (millis() - calStartAt > 8000UL && keepEggD >= EGG_GOOD_D_MIN && keepEggD <= CAL_D_MAX) {
      d = keepEggD;
      calSkipHits = 0;
      calBandHits = 0;
      calSumD = 0;
      calSumN = 0;
      calStartAt = 0;
      bestBandD = 0;
    } else {
      return true;
    }
  }
#else
  (void)0;
#endif
  const float known = AUTO_CAL_KNOWN_G;
  float f = (float)d / known;
  if (f < 2.0f || f > 6.0f) {
    Serial.printf("AUTO-CAL reject factor=%.2f from d=%ld ï¿½ keep waiting\n", f, d);
    return true;
  }
  if (f < FACTOR_MIN) f = FACTOR_MIN;
  if (f > FACTOR_MAX) f = FACTOR_MAX;
  factor = f;
  gPerCount = 1.0f / factor;
  calRestD = d;
  calKnownG = known;
  calIsSoftAuto = false;
  calLivePending = false;
#if LOAD_CELL_KG == 1
  calSkipHits = 0;
  calBandHits = 0;
  calSumD = 0;
  calSumN = 0;
  calStartAt = 0;
  bestBandD = 0;
#endif
  scale.set_scale(factor);
  Serial.println();
  Serial.println("========== AUTO-CAL OK (no RESULT) ==========");
  Serial.printf("1kg factor=%.6f  (d=%ld ? ref %.0fg)\n", factor, d, known);
  Serial.println("Lift egg ? EMPTY ? put NEXT egg for real Weight + SORT");
  Serial.println("=============================================");
  eggSession = false;
  eggSessionAt = 0;
  eggSeenHits = 0;
  weightShown = false;
  eggResultPrinted = false;
  padArrivalSeen = false;
  padArrivalAt = 0;
  settleQuietAt = 0;
  keepEggD = 0;
  padEmptyLatched = false;
  sawEmptySinceWeigh = false;
  mustSeeEmpty = true;
  needForceRezero = true;
  forceRezeroAfter = millis() + 800UL;
  nextEggArmAfter = millis() + 1500UL;
  liveG = 0;
  scaleG = 0;
  return true;  // CAL only ï¿½ no EGG RESULT
}
#endif

void farmHeaders(HTTPClient& http) {
  http.addHeader("Content-Type", "application/json");
  if (strlen(FARM_DEVICE_TOKEN) > 0) {
    http.addHeader("X-Farm-Device-Token", FARM_DEVICE_TOKEN);
  }
}

// IoT integration: post weight even on DevKit when GATE_FROM_FARM WiFi is up.
// measurementStatus: "uncalibrated" (HX711) | "simulated" (integration test) | "calibrated"
void postWeight(float g) {
  postWeightEx(g, "", "uncalibrated", true);
}

void postWeightEx(float g, const char* sizeCls, const char* measStatus, bool commitEgg) {
#if !(GATE_FROM_FARM || !ARDUINO_LOCAL)
  (void)g;
  (void)sizeCls;
  (void)measStatus;
  (void)commitEgg;
  return;
#else
#if EGG_DEVKIT && SCALE_ONLY
  (void)sizeCls;
  (void)measStatus;
  (void)commitEgg;
  Serial.printf("IoT /weight %.1fg skipped ï¿½ SCALE_ONLY\n", g);
  return;
#endif
  if (WiFi.status() != WL_CONNECTED || strlen(FARM_BACKEND_URL) == 0) {
#if !SIMPLE_CELL_UI
    Serial.println("IoT weight skip ï¿½ WiFi offline (SORT/PUSH still run)");
#endif
    return;
  }
  // Always refresh from live backend (LAN first, tunnel backup).
  if (activeBackend[0]) {
    urlWeight = String(activeBackend) + "/weight";
  } else {
    urlWeight = String(FARM_BACKEND_URL) + "/weight";
  }
  // Must share the one HTTP lock with heartbeat — races assert in lwIP pbuf_free.
  // Committed egg weights wait longer so an in-flight heartbeat never drops a real weigh.
  if (!takeHttpOut(commitEgg ? 1500 : 30)) {
    Serial.println("IoT weight skip — HTTP busy");
    return;
  }
  HTTPClient http;
  http.setReuse(false);
  // Short timeouts ï¿½ never freeze Serial after weigh.
  http.setConnectTimeout(400);
  http.setTimeout(600);
  char eventId[40];
  snprintf(eventId, sizeof(eventId), "esp%08lx%04x", (unsigned long)millis(), (unsigned)(esp_random() & 0xFFFF));
  const char* status = (measStatus && measStatus[0]) ? measStatus : "uncalibrated";
  const char* size = (sizeCls && sizeCls[0]) ? sizeCls : "medium";
  const char* cam = farmCamResult[0] ? farmCamResult : "Pending";
  const char* sort = farmSortResult[0] ? farmSortResult : "Good";
  char body[384];
  if (commitEgg) {
    snprintf(body, sizeof(body),
             "{\"weightGrams\":%.1f,\"measurementStatus\":\"%s\",\"sizeClass\":\"%s\","
             "\"deviceId\":\"egg-devkit\",\"eventId\":\"%s\",\"commitEgg\":true,"
             "\"cameraResult\":\"%s\",\"sortingResult\":\"%s\"}",
             g, status, size, eventId, cam, sort);
  } else {
    snprintf(body, sizeof(body),
             "{\"weightGrams\":%.1f,\"measurementStatus\":\"%s\",\"sizeClass\":\"%s\","
             "\"deviceId\":\"egg-devkit\"}",
             g, status, size);
  }
  int code = -1;
  if (http.begin(urlWeight)) {
    farmHeaders(http);
    code = http.POST((uint8_t*)body, strlen(body));
    http.end();
  }
#if EGG_DEVKIT
  // DevKit has little heap ï¿½ HTTPS tunnel /weight asserts tlsf and reboots.
  // LAN only. Keep laptop backend on same Wi-Fi (:8000).
#if !SIMPLE_CELL_UI
  Serial.printf("IoT POST /weight %.1fg [%s] ? HTTP %d%s  %s\n",
                g, status, code,
                (code != 200) ? " (LAN only, no tunnel)" : "",
                urlWeight.c_str());
#endif
#else
  // CAM / bigger heap: LAN fail ? try named tunnel.
  if (code != 200 && FARM_PUBLIC_URL[0] && (!farmBackendIsHttps() || urlWeight.indexOf("eggsorting") < 0)) {
    String tun = String(FARM_PUBLIC_URL) + "/weight";
    Serial.printf("IoT /weight LAN HTTP %d ï¿½ retry tunnel\n", code);
    if (ESP.getFreeHeap() > 80000 && http.begin(tun)) {
      farmHeaders(http);
      code = http.POST((uint8_t*)body, strlen(body));
      http.end();
      if (code == 200) urlWeight = tun;
    } else {
      Serial.println("IoT tunnel skip ï¿½ low heap");
    }
  }
  Serial.printf("IoT POST /weight %.1fg [%s] ? HTTP %d  %s\n",
                g, status, code, urlWeight.c_str());
#endif
  giveHttpOut();
#endif
}

int readInspectBody(const String& b) {
  if (b.length() < 8) return -1;
  bool ready = b.indexOf("\"ready\":true") >= 0 || b.indexOf("\"ready\": true") >= 0;
  if (!ready) return -1;
  bool eggSeen = b.indexOf("\"eggSeen\":true") >= 0 || b.indexOf("\"eggSeen\": true") >= 0;
  if (!eggSeen) return -1;
  bool noCrack = b.indexOf("No Crack") >= 0 || b.indexOf("no crack") >= 0;
  bool crack = !noCrack && (b.indexOf("Crack") >= 0 || b.indexOf("crack") >= 0);
  bool empty = b.indexOf("Empty") >= 0 || b.indexOf("empty") >= 0;
  bool rej = b.indexOf("\"reject\":true") >= 0 || b.indexOf("\"reject\": true") >= 0;
  // Dirty/dust is not a system grade â€” only Clean + Crack.
  if (empty && !noCrack && !crack && !rej) return -1;
  if (crack || rej) {
#if !SERIAL_WEIGHT_ONLY
    Serial.println("QUALITY CRACK");
#endif
    return 1;
  }
  if (noCrack) {
#if !SERIAL_WEIGHT_ONLY
    Serial.println("QUALITY CLEAN");
#endif
    return 0;
  }
  return -1;
}

// Shared JPEG ring for :82 /jpg and CAMâ†’laptop POST (must be above postFrame).
static uint8_t* camJpg = NULL;
static size_t camJpgLen = 0;
static volatile uint32_t camJpgSeq = 0;
static volatile uint32_t camJpgTaken = 0;
static volatile uint32_t camJpgPushed = 0;  // last seq POSTed to laptop (skip stale)
static SemaphoreHandle_t camJpgLock = NULL;
static SemaphoreHandle_t httpOutLock = NULL;  // one outbound TCP/HTTP at a time
static uint32_t lastLivePushAt = 0;

static bool takeHttpOut(uint32_t waitMs) {
  if (!httpOutLock) httpOutLock = xSemaphoreCreateMutex();
  if (!httpOutLock) return true;
  return xSemaphoreTake(httpOutLock, pdMS_TO_TICKS(waitMs)) == pdTRUE;
}

static void giveHttpOut() {
  if (httpOutLock) xSemaphoreGive(httpOutLock);
}

int hbFails = 0;  // laptop HB fails â€” also used by postFrame() timeouts
static int lanPushFailStreak = 0;
void applyBackend(const char* base);  // defined later
// Used by heartbeat() ï¿½ full definition is with the CAM AEC helpers below.
static void camApplyAecFromJson(const char* body);

static bool farmBackendIsHttps() {
  return strncmp(activeBackend, "https://", 8) == 0;
}

static bool farmPreferLan() {
  // secrets.h starts with http://ï¿½ ï¿½ prefer LAN for near-zero live lag.
  return strncmp(FARM_BACKEND_URL, "http://", 7) == 0;
}

static void farmUseTunnel(const char* why) {
  if (farmBackendIsHttps()) return;
  if (!FARM_PUBLIC_URL[0]) return;
  // LAN-first for low lag — allow 4 consecutive misses before falling back to tunnel
  // so a brief Wi-Fi retry does not drop from 20 FPS LAN to slower tunnel.
  if (farmPreferLan() && lanPushFailStreak < 4) {
    static unsigned long lastStayLog = 0;
    if (millis() - lastStayLog > 8000UL) {
      lastStayLog = millis();
      Serial.printf("LAN keep (%s) fail=%u ï¿½ retry %s\n",
                    why ? why : "", (unsigned)lanPushFailStreak, FARM_BACKEND_URL);
    }
    applyBackend(FARM_BACKEND_URL);
    return;
  }
  Serial.printf("LAN blocked (%s) - temporary tunnel (will retry LAN)\n",
                why ? why : "");
  Serial.printf("Tunnel %s (cloudflared stays on laptop)\n", FARM_PUBLIC_URL);
  applyBackend(FARM_PUBLIC_URL);
  // Keep fail streak so lan-retry timer knows we are in backup mode.
}

static void tunnelTlsPrepareEarly() {
  eggEnableTlsPsram();  // SSL buffers in PSRAM â€” required for internet tunnel
  if (!gTunnelCli) {
    gTunnelCli = new (std::nothrow) WiFiClientSecure();
  }
  if (gTunnelCli) {
    gTunnelCli->setInsecure();  // no CA bundle â€” saves RAM; host is our tunnel
    gTunnelCli->setTimeout(12);
    gTunnelCli->setHandshakeTimeout(18);
    Serial.printf(
      "TUNNEL internet TLS ready heap=%u psram=%u largest_int=%u\n",
      (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getFreePsram(),
      (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL));
  }
}

// Cloudflare HTTPS POST. keepAlive=true only for back-to-back /api/frame.
// Status/HB always closes â€” a half-open socket after HB made frame TLS fail.
static int httpsPostRawOnce(const char* path, const uint8_t* body, size_t bodyLen,
                            const char* contentType, bool keepAlive, bool forceFresh,
                            bool fastAck = false) {
  const char* hostStart = strstr(activeBackend, "://");
  hostStart = hostStart ? hostStart + 3 : activeBackend;
  char host[96];
  size_t hi = 0;
  while (hostStart[hi] && hostStart[hi] != '/' && hostStart[hi] != ':' && hi + 1 < sizeof(host)) {
    host[hi] = hostStart[hi];
    hi++;
  }
  host[hi] = 0;
  if (!host[0]) return -1;

  if (!gTunnelCli) tunnelTlsPrepareEarly();
  if (!gTunnelCli) return -1;

  IPAddress ip;
  if (!WiFi.hostByName(host, ip)) {
    static unsigned long lastDnsLog = 0;
    if (millis() - lastDnsLog > 4000UL) {
      lastDnsLog = millis();
      Serial.printf("TUNNEL DNS fail host=%s heap=%u\n", host, (unsigned)ESP.getFreeHeap());
    }
    return -1;
  }

  bool needConnect = forceFresh || !gTunnelCli->connected();
  if (needConnect) {
    camTlsBusy = true;
    vTaskDelay(pdMS_TO_TICKS(5));
    gTunnelCli->stop();
    if (heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL) < 12000) {
      vTaskDelay(pdMS_TO_TICKS(40));
    }
    bool okConn = gTunnelCli->connect(host, 443, 8000);
    if (!okConn) {
      okConn = gTunnelCli->connect(ip, 443, host, (const char*)nullptr,
                                   (const char*)nullptr, (const char*)nullptr);
    }
    if (!okConn) {
      static unsigned long lastTlsLog = 0;
      if (millis() - lastTlsLog > 4000UL) {
        lastTlsLog = millis();
        char err[96] = { 0 };
        gTunnelCli->lastError(err, sizeof(err));
        Serial.printf(
          "TUNNEL TLS fail %s (%s) heap=%u psram=%u largest=%u err=%s\n",
          host, ip.toString().c_str(), (unsigned)ESP.getFreeHeap(),
          (unsigned)ESP.getFreePsram(),
          (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL),
          err[0] ? err : "?");
      }
      camTlsBusy = false;
      return -1;
    }
    // Connect done ï¿½ free encode path; socket write does not need camTlsBusy.
    camTlsBusy = false;
  }

  // Fire-and-forget leaves prior HTTP responses in the socket ï¿½ drain before write
  // or the TCP window fills and the next POST hangs for seconds.
  {
    unsigned long tDrain = millis();
    while (gTunnelCli->connected() && gTunnelCli->available() && millis() - tDrain < 25UL) {
      while (gTunnelCli->available()) (void)gTunnelCli->read();
    }
  }

  char hdr[384];
  int hn = snprintf(hdr, sizeof(hdr),
                    "POST %s HTTP/1.1\r\n"
                    "Host: %s\r\n"
                    "Content-Type: %s\r\n"
                    "Content-Length: %u\r\n"
                    "Connection: %s\r\n",
                    path, host, contentType, (unsigned)bodyLen,
                    keepAlive ? "keep-alive" : "close");
  if (strlen(FARM_DEVICE_TOKEN) > 0) {
    hn += snprintf(hdr + hn, sizeof(hdr) - hn,
                   "X-Farm-Device-Token: %s\r\n", FARM_DEVICE_TOKEN);
  }
  hn += snprintf(hdr + hn, sizeof(hdr) - hn, "\r\n");
  int code = -1;
  int contentLen = -1;
  bool peerClose = !keepAlive;
  bool wroteOk = false;
  if (hn > 0 && (size_t)hn < sizeof(hdr) && gTunnelCli->write((const uint8_t*)hdr, (size_t)hn) == (size_t)hn) {
    size_t sent = 0;
    wroteOk = true;
    while (sent < bodyLen) {
      size_t chunk = bodyLen - sent;
      // Bigger chunks = fewer TLS round-trips (was 1KB ? multi-second frame lag).
      if (chunk > 4096) chunk = 4096;
      int w = gTunnelCli->write(body + sent, chunk);
      if (w <= 0) {
        wroteOk = false;
        break;
      }
      sent += (size_t)w;
      delay(0);
    }
    if (wroteOk && fastAck && keepAlive) {
      // FIRE-AND-FORGET live JPEG ï¿½ waiting for Cloudflare headers hung the CAM
      // for 2ï¿½4s between frames. Assume 200; soft-drain only what is already here.
      code = 200;
      unsigned long t1 = millis();
      while (millis() - t1 < 12UL) {
        if (!gTunnelCli->available()) break;
        while (gTunnelCli->available()) (void)gTunnelCli->read();
      }
    } else if (wroteOk) {
      char line[160];
      size_t li = 0;
      bool gotStatus = false;
      bool hdrDone = false;
      unsigned long t0 = millis();
      const unsigned long hdrBudget = 1500UL;
      while (!hdrDone && millis() - t0 < hdrBudget) {
        while (gTunnelCli->available()) {
          char ch = (char)gTunnelCli->read();
          if (ch == '\n') {
            line[li] = 0;
            if (li > 0 && line[li - 1] == '\r') line[li - 1] = 0;
            if (!gotStatus && strncmp(line, "HTTP/", 5) == 0) {
              const char* sp = strchr(line, ' ');
              if (sp) code = atoi(sp + 1);
              gotStatus = true;
            } else if (li <= 0) {
              hdrDone = true;
              break;
            } else if (strncasecmp(line, "Content-Length:", 15) == 0) {
              contentLen = atoi(line + 15);
            } else if (strncasecmp(line, "Connection:", 11) == 0 && strcasestr(line, "close")) {
              peerClose = true;
            }
            li = 0;
            continue;
          }
          if (li + 1 < sizeof(line)) line[li++] = ch;
        }
        if (hdrDone) break;
        if (!gTunnelCli->connected() && !gTunnelCli->available()) break;
        delay(0);
      }
      if (contentLen > 0) {
        int left = contentLen;
        unsigned long t1 = millis();
        while (left > 0 && millis() - t1 < 800UL) {
          while (left > 0 && gTunnelCli->available()) {
            gTunnelCli->read();
            left--;
          }
          if (left > 0) delay(0);
        }
      }
    }
  }
  if (!wroteOk || code < 200 || code >= 400 || peerClose || !gTunnelCli->connected()) {
    gTunnelCli->stop();
  }
  camTlsBusy = false;
  return wroteOk ? code : -3;  // -3 = write/reuse fail (caller may retry fresh)
}

static int httpsPostRaw(const char* path, const uint8_t* body, size_t bodyLen,
                        const char* contentType, bool keepAlive = true,
                        bool fastAck = false) {
  int code = httpsPostRawOnce(path, body, bodyLen, contentType, keepAlive, false, fastAck);
  // Stale keep-alive socket after HB / Cloudflare close ? one fresh retry.
  if ((code == -1 || code == -3) && keepAlive) {
    code = httpsPostRawOnce(path, body, bodyLen, contentType, keepAlive, true, fastAck);
  }
  return code;
}

// HTTPS GET/POST that keeps the JSON body (DevKit GATE needs cleanEgg/eggSeen).
// Cloudflare often replies Transfer-Encoding: chunked with no Content-Length ï¿½
// the old reader left hbBody empty ? GATE never saw cleanEgg.
static int httpsTlsReadByte(unsigned long deadlineMs) {
  while (millis() < deadlineMs) {
    if (gTunnelCli && gTunnelCli->available()) return gTunnelCli->read();
    if (gTunnelCli && !gTunnelCli->connected() && !gTunnelCli->available()) return -1;
    delay(1);
  }
  return -1;
}

static int httpsExchangeCapture(const char* method, const char* path,
                                const uint8_t* body, size_t bodyLen,
                                const char* contentType,
                                char* outBody, size_t outCap) {
  if (outBody && outCap) outBody[0] = 0;
  const char* hostStart = strstr(activeBackend, "://");
  hostStart = hostStart ? hostStart + 3 : activeBackend;
  char host[96];
  size_t hi = 0;
  while (hostStart[hi] && hostStart[hi] != '/' && hostStart[hi] != ':' && hi + 1 < sizeof(host)) {
    host[hi] = hostStart[hi];
    hi++;
  }
  host[hi] = 0;
  if (!host[0]) return -1;

  if (!gTunnelCli) tunnelTlsPrepareEarly();
  if (!gTunnelCli) return -1;

  IPAddress ip;
  if (!WiFi.hostByName(host, ip)) {
    Serial.printf("DevKit TUNNEL DNS fail host=%s\n", host);
    return -1;
  }

  camTlsBusy = true;
  vTaskDelay(pdMS_TO_TICKS(30));
  gTunnelCli->stop();
  bool okConn = gTunnelCli->connect(host, 443, 10000);
  if (!okConn) {
    okConn = gTunnelCli->connect(ip, 443, host, (const char*)nullptr,
                                 (const char*)nullptr, (const char*)nullptr);
  }
  if (!okConn) {
    char err[96] = { 0 };
    gTunnelCli->lastError(err, sizeof(err));
    Serial.printf("DevKit TUNNEL TLS fail %s (%s) err=%s heap=%u\n",
                  host, ip.toString().c_str(), err[0] ? err : "?",
                  (unsigned)ESP.getFreeHeap());
    camTlsBusy = false;
    return -1;
  }

  char hdr[420];
  int hn = 0;
  if (body && bodyLen > 0) {
    hn = snprintf(hdr, sizeof(hdr),
                  "%s %s HTTP/1.0\r\n"
                  "Host: %s\r\n"
                  "Content-Type: %s\r\n"
                  "Content-Length: %u\r\n"
                  "Accept: application/json\r\n"
                  "Accept-Encoding: identity\r\n"
                  "Connection: close\r\n",
                  method, path, host,
                  contentType ? contentType : "application/json",
                  (unsigned)bodyLen);
  } else {
    hn = snprintf(hdr, sizeof(hdr),
                  "%s %s HTTP/1.0\r\n"
                  "Host: %s\r\n"
                  "Accept: application/json\r\n"
                  "Accept-Encoding: identity\r\n"
                  "Connection: close\r\n",
                  method, path, host);
  }
  if (strlen(FARM_DEVICE_TOKEN) > 0) {
    hn += snprintf(hdr + hn, sizeof(hdr) - hn,
                   "X-Farm-Device-Token: %s\r\n", FARM_DEVICE_TOKEN);
  }
  hn += snprintf(hdr + hn, sizeof(hdr) - hn, "\r\n");

  int code = -1;
  int contentLen = -1;
  bool chunked = false;
  bool wroteOk = false;
  if (hn > 0 && (size_t)hn < sizeof(hdr) && gTunnelCli->write((const uint8_t*)hdr, (size_t)hn) == (size_t)hn) {
    wroteOk = true;
    if (body && bodyLen > 0) {
      size_t sent = 0;
      while (sent < bodyLen) {
        size_t chunk = bodyLen - sent;
        if (chunk > 512) chunk = 512;
        int w = gTunnelCli->write(body + sent, chunk);
        if (w <= 0) {
          wroteOk = false;
          break;
        }
        sent += (size_t)w;
        delay(0);
      }
    }
  }

  if (wroteOk) {
    char line[160];
    size_t li = 0;
    bool gotStatus = false;
    bool hdrDone = false;
    unsigned long t0 = millis();
    while (!hdrDone && millis() - t0 < 12000UL) {
      while (gTunnelCli->available()) {
        char ch = (char)gTunnelCli->read();
        if (ch == '\n') {
          line[li] = 0;
          if (li > 0 && line[li - 1] == '\r') line[li - 1] = 0;
          if (!gotStatus && strncmp(line, "HTTP/", 5) == 0) {
            const char* sp = strchr(line, ' ');
            if (sp) code = atoi(sp + 1);
            gotStatus = true;
          } else if (li <= 0) {
            hdrDone = true;
            break;
          } else if (strncasecmp(line, "Content-Length:", 15) == 0) {
            contentLen = atoi(line + 15);
          } else if (strncasecmp(line, "Transfer-Encoding:", 18) == 0 && strcasestr(line, "chunked")) {
            chunked = true;
          }
          li = 0;
          continue;
        }
        if (li + 1 < sizeof(line)) line[li++] = ch;
      }
      if (hdrDone) break;
      if (!gTunnelCli->connected() && !gTunnelCli->available()) break;
      delay(1);
    }

    if (outBody && outCap > 1) {
      size_t got = 0;
      unsigned long deadline = millis() + 6000UL;
      if (chunked) {
        while (millis() < deadline && got + 1 < outCap) {
          char szLine[24];
          size_t si = 0;
          bool gotSz = false;
          while (millis() < deadline && !gotSz) {
            int b = httpsTlsReadByte(deadline);
            if (b < 0) break;
            if (b == '\n') {
              szLine[si] = 0;
              if (si > 0 && szLine[si - 1] == '\r') szLine[si - 1] = 0;
              gotSz = true;
              break;
            }
            if (b != '\r' && si + 1 < sizeof(szLine)) szLine[si++] = (char)b;
          }
          if (!gotSz) break;
          int n = (int)strtol(szLine, nullptr, 16);
          if (n <= 0) break;
          for (int i = 0; i < n && got + 1 < outCap; i++) {
            int b = httpsTlsReadByte(deadline);
            if (b < 0) break;
            outBody[got++] = (char)b;
          }
          (void)httpsTlsReadByte(deadline);
          (void)httpsTlsReadByte(deadline);
        }
      } else {
        int left = contentLen;
        while (got == 0 && millis() < deadline) {
          if (gTunnelCli->available()) break;
          if (!gTunnelCli->connected()) break;
          delay(2);
        }
        while (millis() < deadline) {
          while (gTunnelCli->available()) {
            int b = gTunnelCli->read();
            if (b < 0) break;
            if (got + 1 < outCap) outBody[got++] = (char)b;
            if (left > 0) {
              left--;
              if (left <= 0) goto body_done2;
            }
          }
          if (!gTunnelCli->connected() && !gTunnelCli->available()) break;
          if (contentLen < 0 && got > 0 && !gTunnelCli->available()) {
            delay(30);
            if (!gTunnelCli->available()) break;
          }
          delay(1);
        }
      }
body_done2:
      outBody[got] = 0;
    }
  }

  gTunnelCli->stop();
  camTlsBusy = false;
  return wroteOk ? code : -3;
}


static WiFiClient gLanPushCli;
static char gLanPushHost[24] = "";

static int lanPostFrameKeepAlive(const char* host, const uint8_t* jpg, size_t jlen) {
  if (!host || !host[0] || !jpg || jlen < 200) return -1;
  for (int attempt = 0; attempt < 2; attempt++) {
    if (!gLanPushCli.connected() || strcmp(gLanPushHost, host) != 0) {
      gLanPushCli.stop();
      if (!gLanPushCli.connect(host, 8000, 1500)) {
        gLanPushHost[0] = 0;
        continue;
      }
      gLanPushCli.setNoDelay(true);
      strncpy(gLanPushHost, host, sizeof(gLanPushHost) - 1);
      gLanPushHost[sizeof(gLanPushHost) - 1] = 0;
    }
    // Drain any unread bytes from prior keep-alive response before writing next frame.
    while (gLanPushCli.available()) (void)gLanPushCli.read();

    char hdr[320];
    int hn = snprintf(hdr, sizeof(hdr),
                      "POST /api/frame HTTP/1.1\r\n"
                      "Host: %s:8000\r\n"
                      "Content-Type: image/jpeg\r\n"
                      "Content-Length: %u\r\n"
                      "Connection: keep-alive\r\n",
                      host, (unsigned)jlen);
    if (strlen(FARM_DEVICE_TOKEN) > 0) {
      hn += snprintf(hdr + hn, sizeof(hdr) - hn,
                     "X-Farm-Device-Token: %s\r\n", FARM_DEVICE_TOKEN);
    }
    hn += snprintf(hdr + hn, sizeof(hdr) - hn, "\r\n");
    if (hn <= 0 || (size_t)hn >= sizeof(hdr) ||
        gLanPushCli.write((const uint8_t*)hdr, (size_t)hn) != (size_t)hn) {
      gLanPushCli.stop();
      continue;
    }
    size_t sent = 0;
    bool okWrite = true;
    while (sent < jlen) {
      size_t chunk = jlen - sent;
      if (chunk > 2920) chunk = 2920;  // 2x TCP MSS for minimal syscalls
      int w = gLanPushCli.write(jpg + sent, chunk);
      if (w <= 0) {
        okWrite = false;
        break;
      }
      sent += (size_t)w;
      delay(0);
    }
    if (!okWrite) {
      gLanPushCli.stop();
      continue;
    }
    // Read HTTP status line quickly (~2-8ms on LAN) and drain headers/body so socket stays reusable.
    int code = -1;
    int contentLen = 0;
    bool peerClose = false;
    bool hdrDone = false;
    char line[128];
    size_t li = 0;
    unsigned long t0 = millis();
    while (!hdrDone && millis() - t0 < 800UL) {
      while (gLanPushCli.available()) {
        char ch = (char)gLanPushCli.read();
        if (ch == '\n') {
          line[li] = 0;
          if (li > 0 && line[li - 1] == '\r') line[li - 1] = 0;
          if (code < 0 && strncmp(line, "HTTP/", 5) == 0) {
            const char* sp = strchr(line, ' ');
            if (sp) code = atoi(sp + 1);
          } else if (li == 0) {
            hdrDone = true;
            break;
          } else if (strncasecmp(line, "Content-Length:", 15) == 0) {
            contentLen = atoi(line + 15);
          } else if (strncasecmp(line, "Connection:", 11) == 0 && strcasestr(line, "close")) {
            peerClose = true;
          }
          li = 0;
          continue;
        }
        if (li + 1 < sizeof(line)) line[li++] = ch;
      }
      if (hdrDone) break;
      if (!gLanPushCli.connected() && !gLanPushCli.available()) break;
      delay(0);
    }
    unsigned long tBody = millis();
    while (contentLen > 0 && millis() - tBody < 200UL) {
      while (contentLen > 0 && gLanPushCli.available()) {
        (void)gLanPushCli.read();
        contentLen--;
      }
      if (contentLen > 0) delay(0);
    }
    if (peerClose || code < 200 || code >= 400 || !gLanPushCli.connected()) {
      gLanPushCli.stop();
    }
    if (code > 0) return code;
  }
  return -1;
}

int postFrame() {
#if ARDUINO_LOCAL
  return -1;
#else
  if (!cameraOn || WiFi.status() != WL_CONNECTED || strlen(activeBackend) == 0) return -1;
  // ONLY the JPEG ring â€” never esp_camera_fb_get here (publish task owns the sensor).
  uint8_t* jpg = NULL;
  size_t jlen = 0;
  uint32_t seq = 0;
  if (camJpgLock && xSemaphoreTake(camJpgLock, pdMS_TO_TICKS(15)) == pdTRUE) {
    seq = camJpgSeq;
    // Skip re-POSTing the same frame â€” that is what made moving eggs look lagged.
    if (seq != 0 && seq == camJpgPushed) {
      xSemaphoreGive(camJpgLock);
      return 0;
    }
    if (camJpg && camJpgLen >= 200 && camJpg[0] == 0xFF && camJpg[1] == 0xD8) {
      // PSRAM copy â€” leave internal RAM for mbedTLS handshake.
      jpg = (uint8_t*)heap_caps_malloc(camJpgLen, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
      if (!jpg) jpg = (uint8_t*)malloc(camJpgLen);
      if (jpg) {
        memcpy(jpg, camJpg, camJpgLen);
        jlen = camJpgLen;
      }
    }
    xSemaphoreGive(camJpgLock);
  }
  if (!jpg || jlen < 200) {
    if (jpg) free(jpg);
    return -1;
  }
  if (!takeHttpOut(200)) {
    free(jpg);
    return -2;  // busy, not a link failure
  }

  int c = -1;
  if (farmBackendIsHttps()) {
    static unsigned long lastTryLog = 0;
    if (millis() - lastTryLog > 3000UL) {
      lastTryLog = millis();
      Serial.printf("TUNNEL push try jpg=%u heap=%u\n",
                    (unsigned)jlen, (unsigned)ESP.getFreeHeap());
    }
    // Raw TLS ï¿½ fastAck: do not wait seconds for Cloudflare headers (live lag).
    c = httpsPostRaw("/api/frame", jpg, jlen, "image/jpeg", true, true);
    if (c == 404) c = httpsPostRaw("/frame", jpg, jlen, "image/jpeg", true, true);
  } else {
    int ip0 = 0, ip1 = 0, ip2 = 0, ip3 = 0;
    const char* pUrl = strstr(activeBackend, "://");
    pUrl = pUrl ? pUrl + 3 : activeBackend;
    if (sscanf(pUrl, "%d.%d.%d.%d", &ip0, &ip1, &ip2, &ip3) == 4) {
      char host[20];
      snprintf(host, sizeof(host), "%d.%d.%d.%d", ip0, ip1, ip2, ip3);
      // Persistent keep-alive + TCP_NODELAY eliminates per-frame TCP handshakes (~20-25+ FPS).
      c = lanPostFrameKeepAlive(host, jpg, jlen);
    } else {
      HTTPClient http;
      WiFiClient cli;
      http.setReuse(false);
      http.setConnectTimeout(2500);
      http.setTimeout(3000);
      if (!http.begin(cli, urlFrame)) {
        giveHttpOut();
        free(jpg);
        lanPushFailStreak++;
        if (lanPushFailStreak >= 4) farmUseTunnel("http begin fail");
        return -1;
      }
      if (strlen(FARM_DEVICE_TOKEN) > 0) {
        http.addHeader("X-Farm-Device-Token", FARM_DEVICE_TOKEN);
      }
      http.addHeader("Content-Type", "image/jpeg");
      http.addHeader("Connection", "close");
      c = http.POST(jpg, jlen);
      if (c == 404) {
        http.end();
        if (http.begin(cli, urlFrameAlt)) {
          if (strlen(FARM_DEVICE_TOKEN) > 0) {
            http.addHeader("X-Farm-Device-Token", FARM_DEVICE_TOKEN);
          }
          http.addHeader("Content-Type", "image/jpeg");
          http.addHeader("Connection", "close");
          c = http.POST(jpg, jlen);
        }
      }
      http.end();
    }
  }
  giveHttpOut();
  free(jpg);

  int d = -1;
  if (c == 200 || c == 201 || c == 204) {
    d = 0;
    camJpgPushed = seq;
    lanPushFailStreak = 0;
    if (hbFails > 0) hbFails = 0;
  } else {
    if (!farmBackendIsHttps()) {
      lanPushFailStreak++;
      if (lanPushFailStreak >= 4) {
        farmUseTunnel("LAN POST fail");
      } else {
        static unsigned long lastConnLog = 0;
        if (millis() - lastConnLog > 4000UL) {
          lastConnLog = millis();
          Serial.printf("LIVE LAN fail http=%d â€” will switch to tunnel\n", c);
        }
      }
    } else {
      static unsigned long lastHttpLog = 0;
      if (millis() - lastHttpLog > 4000UL) {
        lastHttpLog = millis();
        Serial.printf("LIVE tunnel push http=%d jpg=%u\n", c, (unsigned)jlen);
      }
    }
  }
  return d;
#endif
}

static volatile int camState = 0;
static volatile uint32_t camHeap = 0;
static volatile uint32_t camPsram = 0;

// Read HTTP reply even after server closes ï¿½ used by DevKit GATE HB and CAM LAN HB.
static int readFarmHttpReply(WiFiClient& cli, char* body, size_t bodyCap, unsigned long maxMs) {
  if (!body || bodyCap < 2) return -1;
  char line[128];
  size_t li = 0;
  unsigned long t0 = millis();
  bool inBody = false;
  int status = 0;
  size_t bi = 0;
  body[0] = 0;
  while ((millis() - t0) < 800UL && !cli.available() && cli.connected()) {
    delay(5);
    yield();
  }
  while ((millis() - t0) < maxMs) {
    int ch = cli.read();
    if (ch < 0) {
      if (!cli.connected() && !cli.available()) break;
      delay(2);
      yield();
      continue;
    }
    if (!inBody) {
      if (ch == '\n') {
        line[li < sizeof(line) - 1 ? li : sizeof(line) - 1] = 0;
        if (li == 0 || (li == 1 && line[0] == '\r')) {
          inBody = true;
          li = 0;
          continue;
        }
        if (status == 0 && strncmp(line, "HTTP/", 5) == 0) {
          const char* sp = strchr(line, ' ');
          if (sp) status = atoi(sp + 1);
        }
        li = 0;
      } else if (li < sizeof(line) - 1) {
        line[li++] = (char)ch;
      }
    } else {
      if (bi < bodyCap - 1) body[bi++] = (char)ch;
      else break;
    }
  }
  body[bi] = 0;
  if (status > 0) return status;
  if (body[0]) return 200;
  return -1;
}

#if EGG_DEVKIT
// Apply farm Clean/Crack/Dirty to GATE â€” called AFTER Wiâ€‘Fi is fully released.
static void applyFarmGateFromBody(const char* hbBody) {
  if (!hbBody || !hbBody[0]) return;
  if (strstr(hbBody, "\"servoTest\":true") || strstr(hbBody, "\"servoTest\": true")) {
#if !SERIAL_WEIGHT_ONLY
    Serial.println("Heartbeat servoTest â€” GATE P14 now");
#endif
    rejectSweep(true);
  }
  bool scanning = strstr(hbBody, "\"scanning\":true") || strstr(hbBody, "\"scanning\": true");
  if (scanning && !scanNoted) {
    scanNoted = true;
    Serial.println("CAMERA scanning â€” GATE middle");
  }
  if (!scanning) scanNoted = false;
  bool eggSeen = strstr(hbBody, "\"eggSeen\":true") || strstr(hbBody, "\"eggSeen\": true");
  bool cleanEgg = strstr(hbBody, "\"cleanEgg\":true") || strstr(hbBody, "\"cleanEgg\": true");
  bool rejectEggHb = strstr(hbBody, "\"rejectEgg\":true") || strstr(hbBody, "\"rejectEgg\": true");
  // Farm keeps weighArm/awaitingWeight after the egg leaves the camera FOV.
  bool weighArmHb =
    strstr(hbBody, "\"weighArm\":true") || strstr(hbBody, "\"weighArm\": true") || strstr(hbBody, "\"awaitingWeight\":true") || strstr(hbBody, "\"awaitingWeight\": true");
  bool camCrack =
    strstr(hbBody, "\"cameraResult\":\"Crack\"") || strstr(hbBody, "\"cameraResult\": \"Crack\"") || strstr(hbBody, "\"lastLabel\":\"Crack Egg\"") || strstr(hbBody, "\"lastLabel\": \"Crack Egg\"");
  bool camDirty =
    strstr(hbBody, "\"cameraResult\":\"Dirty\"") || strstr(hbBody, "\"cameraResult\": \"Dirty\"") || strstr(hbBody, "\"lastLabel\":\"Dirty Egg\"") || strstr(hbBody, "\"lastLabel\": \"Dirty Egg\"") || strstr(hbBody, "\"dirtyEgg\":true") || strstr(hbBody, "\"dirtyEgg\": true");
  bool camClean =
    strstr(hbBody, "\"cameraResult\":\"Clean\"") || strstr(hbBody, "\"cameraResult\": \"Clean\"") || strstr(hbBody, "\"lastLabel\":\"Clean Egg\"") || strstr(hbBody, "\"lastLabel\": \"Clean Egg\"") || strstr(hbBody, "\"lastLabel\":\"No Crack Egg\"") || strstr(hbBody, "\"lastLabel\": \"No Crack Egg\"");
  // Clean left; Crack/Dirty right. Prefer explicit Dirty over generic reject.
  bool dirty = camDirty;
  bool crack = camCrack || (rejectEggHb && !dirty && !camClean && !cleanEgg);
  // Do NOT treat weighArm alone as Clean ï¿½ that stole Crack/Dirty GATE swings.
  bool noCrack = cleanEgg || camClean;
  // New pass: gateSeq bump, FOV clear?grade, or Dirty/Crack rest re-arm (lastSwung=0).
  unsigned long gateSeq = parseGateSeq(hbBody);
  bool freshGateSeq = (gateSeq > 0 && gateSeq != lastGateSeqDone);
  bool uiGradeEarly = crack || dirty || cleanEgg || camClean;
  if (scanning || !eggSeen || !uiGradeEarly) {
    gateCamClearSince = true;
    lastSwungWantSide = 0;
    // FOV idle after Dirty/Crack ï¿½ same grade may run again on next egg.
    pendingAfterReject = false;
    rejectRestSide = 0;
  }
  if (gateCycleBusy && gateCycleStartedMs != 0 && millis() - gateCycleStartedMs > 45000UL) {
    gateCycleBusy = false;
    gateCycleNeedsPush = false;
    gateCamClearSince = true;
    lastSwungWantSide = 0;
    pendingAfterReject = false;
    rejectRestSide = 0;
    Serial.println("GATE cycle watchdog ï¿½ freed for next pass");
  }
  // Second Dirty/Crack: farm clears rejectEgg then sets it again (or new gateSeq).
  bool eggSeenRise = eggSeen && !gateEggSeenPrev;
  gateEggSeenPrev = eggSeen;
  bool rejectNow = crack || dirty || rejectEggHb;
  static bool rejectEggPrev = false;
  bool rejectRise = rejectNow && !rejectEggPrev;
  rejectEggPrev = rejectNow;
  int earlyWant = 0;
  if (crack || dirty) earlyWant = 1;
  else if (cleanEgg || camClean) earlyWant = -1;
  bool afterRejectOtherGrade =
    pendingAfterReject && earlyWant != 0 && earlyWant != rejectRestSide;
  // Same class again (Dirty?Dirty / Crack?Crack) after GATE rest + new reject cue.
  bool afterRejectSameClass =
    pendingAfterReject && earlyWant == rejectRestSide && earlyWant != 0 && (freshGateSeq || rejectRise || eggSeenRise);
  bool freshDetect =
    freshGateSeq || eggSeenRise || rejectRise || afterRejectOtherGrade || afterRejectSameClass || (gateCamClearSince && uiGradeEarly && lastSwungWantSide == 0 && !pendingAfterReject);
  // ONLY Clean eggs weigh. Crack/Dirty ? GATE+QUALITY bins, never the scale.
  if ((crack || dirty || rejectEggHb) && !noCrack) {
    if (weighArmedClean) {
      Serial.println("Crack/Dirty ï¿½ cancel pad weigh (reject path, no scale)");
    }
    weighArmedClean = false;
    // Do not clear gateCycleBusy here ï¿½ reject GATE may still be in its open?rest cycle.
    if (!gateCycleBusy) {
      gateCycleNeedsPush = false;
    } else if (gateCycleNeedsPush) {
      // Switching from Clean to reject: drop weigh wait; GATE cycle continues as reject.
      gateCycleNeedsPush = false;
    }
    weighArmedUntil = 0;
    weighArmedAt = 0;
    padEmptyLatched = false;
    padArrivalSeen = false;
    padArrivalAt = 0;
    padArrivalHits = 0;
    padEmptyHits = 0;
  } else if (noCrack && (weighArmHb || cleanEgg || camClean) && !weightShown && !gateCycleBusy && !sortCycleBusy && !pushArmed && !pushReturn && !eggSession && !sizeDone && (freshDetect || weighArmedClean)) {
    // Arm on new pass (seq or cam clear?grade); keep window if already armed.
    if (!weighArmedClean || (long)(millis() - weighArmedUntil) >= 0) {
      if (!freshDetect && !weighArmedClean) {
        // sticky leftover ï¿½ do nothing
      } else {
        Serial.println("Farm Clean ï¿½ auto-zero pad, wait egg, then auto-weigh");
        mustSeeEmpty = false;
        awaitNextEgg = true;
        idleShownOk = true;
        eggSeenHits = 0;
        clearSinceAt = 0;
        weighArmedAt = millis();
        padEmptyLatched = false;
        padArrivalSeen = false;
        padArrivalAt = 0;
        padArrivalHits = 0;
        padEmptyHits = 0;
        padEmptyBaseD = 0;
        settleN = 0;
        lastAutoZeroAt = 0;
        weighArmedClean = true;
        weighArmedUntil = millis() + WEIGH_ARMED_MS;
      }
    } else {
      weighArmedClean = true;
      weighArmedUntil = millis() + WEIGH_ARMED_MS;
    }
  }
  if (scanning) {
    strncpy(farmCamResult, "Scanning", sizeof(farmCamResult) - 1);
    strncpy(farmSortResult, "Good", sizeof(farmSortResult) - 1);
  } else if (crack) {
    strncpy(farmCamResult, "Crack", sizeof(farmCamResult) - 1);
    strncpy(farmSortResult, "Reject", sizeof(farmSortResult) - 1);
  } else if (dirty) {
    strncpy(farmCamResult, "Dirty", sizeof(farmCamResult) - 1);
    strncpy(farmSortResult, "Reject", sizeof(farmSortResult) - 1);
  } else if (noCrack) {
    strncpy(farmCamResult, "Clean", sizeof(farmCamResult) - 1);
    strncpy(farmSortResult, "Good", sizeof(farmSortResult) - 1);
  } else {
    if (!(weighArmedClean && awaitNextEgg && (long)(millis() - weighArmedUntil) < 0)) {
      strncpy(farmCamResult, "Pending", sizeof(farmCamResult) - 1);
    }
    strncpy(farmSortResult, "Good", sizeof(farmSortResult) - 1);
  }
  farmCamResult[sizeof(farmCamResult) - 1] = 0;
  farmSortResult[sizeof(farmSortResult) - 1] = 0;
  // GATE/QUALITY only from a NEW UI camera result (gateSeq bumps each commit).
  int wantSide = 0;
  bool uiGrade = false;
  if (crack || dirty) {
    wantSide = 1;
    uiGrade = true;
  } else if (cleanEgg || camClean) {
    wantSide = -1;
    uiGrade = true;
  }

  // Conveyor speed control:
  //   - Camera sees egg / automatic scanning (no result yet) -> slow speed (40%)
  //   - Result ready (Clean/Dirty/Crack) or no egg -> back to 75%
  bool labelScanning =
    strstr(hbBody, "\"lastLabel\":\"Scanning\"") || strstr(hbBody, "\"lastLabel\": \"Scanning\"");
  if (scanning || labelScanning || (eggSeen && !uiGrade)) {
    setBeltScanSlow(true, (scanning || labelScanning) ? "camera scanning egg -> 40%" : "camera sees egg -> 40%");
  } else if (uiGrade) {
    setBeltScanSlow(false, dirty ? "result Dirty -> 75%" : (crack ? "result Crack -> 75%" : "result Clean -> 75%"));
  } else {
    setBeltScanSlow(false, "no egg -> 75%");
  }

  // Scanning ? middle. Pending must NOT yank GATE mid-travel (HB blip / hold gap).
  if (scanning || !uiGrade) {
    const bool travelOpen =
      (gateReturnAt != 0 && (long)(millis() - gateReturnAt) < 0) || (gateHoldUntil != 0 && (long)(millis() - gateHoldUntil) < 0);
    // FOV idle / scanning ï¿½ next egg may open GATE again.
    gateCamClearSince = true;
    if (scanning) {
      if (gateAngle != 0 || gateLatchedSide != 0) {
        camServoWrite(GATE_CENTER_US);
        gateAngle = 0;
        gateLatchedSide = 0;
        gateReturnAt = 0;
        gateHoldUntil = 0;
        camGateDown = true;
      }
      // Only center QUALITY on scanning if a 5s Crack/Dirty divert hold is not still active.
      if (qualityReturnAt == 0 || (long)(millis() - qualityReturnAt) >= 0) {
        qualityServoWrite(QUALITY_CENTER_US);
      }
      gateDecisionPulsed = 0;
      // Scanning cancels an open Dirty/Crack cycle; Clean still needs SORT+PUSH clear.
      if (gateCycleBusy && !gateCycleNeedsPush) {
        gateCycleBusy = false;
      }
      Serial.println("GATE middle ï¿½ scanning (wait UI result)");
    } else if (!travelOpen && (gateAngle != 0 || gateLatchedSide != 0)) {
      camServoWrite(GATE_CENTER_US);
      gateAngle = 0;
      gateLatchedSide = 0;
      gateReturnAt = 0;
      gateHoldUntil = 0;
      camGateDown = true;
      gateDecisionPulsed = 0;
      if (gateCycleBusy && !gateCycleNeedsPush) {
        gateCycleBusy = false;
      }
    } else if (!cleanEgg && !rejectEggHb && !camClean && !camCrack && !camDirty) {
      if (gateAngle == 0 && !weighArmHb) {
        // idle
      }
    }
    if (!uiGrade && !weighArmHb && weighArmedClean && !padArrivalSeen && !travelOpen) {
      weighArmedClean = false;
      weighArmedUntil = 0;
      if (!eggSession && !sortCycleBusy && !pushArmed && !pushReturn && !weightShown && gateCycleBusy && gateCycleNeedsPush) {
        // Clean arm dropped before weigh ï¿½ free GATE for next grade.
        gateCycleBusy = false;
        gateCycleNeedsPush = false;
      }
      padEmptyLatched = false;
      padEmptyHits = 0;
    }
  } else if (wantSide != 0) {
    // Clean holds 5s for belt; Dirty/Crack holds full QUALITY_SIDE_MS (5s) before returning to middle.
    const unsigned long GATE_TRAVEL_MS = (wantSide < 0) ? 5000UL : QUALITY_SIDE_MS;
    // Only block if GATE is still mid-swing or SORT+PUSH is actively moving.
    // Never let an unweighed previous Clean lock out a brand-new gateSeq for 45s.
    bool newCommit = freshDetect;
    bool wrongSide = (gateAngle != wantSide);
    if (gateCycleBusy && freshGateSeq && gateAngle == 0 && !sortCycleBusy) {
      gateCycleBusy = false;
      gateCycleNeedsPush = false;
      gateCycleStartedMs = 0;
    }
    bool gradeBlocked = gateCycleBusy;
    bool needSwing = uiGrade && wrongSide && !gradeBlocked && newCommit;
    if (uiGrade && wrongSide && !newCommit && !gradeBlocked) {
      static unsigned long lastStickyLog = 0;
      if (millis() - lastStickyLog > 4000UL) {
        lastStickyLog = millis();
        Serial.println("GATE idle ï¿½ sticky grade ignored (wait scan/clear, then next egg)");
      }
    } else if (gradeBlocked && (newCommit || wrongSide)) {
      static unsigned long lastGateWaitLog = 0;
      if (millis() - lastGateWaitLog > 2500UL) {
        lastGateWaitLog = millis();
        if (gateCycleNeedsPush) {
          Serial.println("GATE held ï¿½ wait Clean weigh SORT+PUSH before next grade");
        } else {
          Serial.println("GATE held ï¿½ wait current Dirty/Crack rest before next grade");
        }
      }
    }
    if (needSwing) {
      if (!servoDriverOk) servoDriverInit();
      inspectedEgg = true;
      camRejectDone = true;
      rejectedEgg = (wantSide > 0);
      if (gateSeq > 0) lastGateSeqDone = gateSeq;
      gateCamClearSince = false;
      lastSwungWantSide = wantSide;
      pendingAfterReject = false;
      rejectRestSide = 0;
      gatePwmPaused = false;
      if (wantSide < 0) {
        Serial.printf("UI Clean seq=%lu ï¿½ GATE LEFT ? rest ? wait SORT+PUSH before next\n",
                      gateSeq);
        gateAndQualityTogether(GATE_LEFT_US, QUALITY_CENTER_US);
        gateAngle = -1;
        awaitNextEgg = true;
        idleShownOk = true;
        mustSeeEmpty = false;
        weighArmedClean = true;
        gateCycleBusy = true;
        gateCycleNeedsPush = true;
        gateCycleStartedMs = millis();
        eggResultPrinted = false;
        weighArmedUntil = millis() + WEIGH_ARMED_MS;
        weighCooldownUntil = millis() + 400UL;
        weighArmedAt = millis();
      } else {
        // QUALITY opposite: Dirty ? RIGHT bin2, Crack ? LEFT bin1.
        int qUs = dirty ? QUALITY_DIRTY_US : QUALITY_CRACK_US;
        Serial.printf(
          "UI %s seq=%lu ï¿½ GATE RIGHT + QUALITY 50ï¿½ ? AUTO MIDDLE after %lums\n",
          dirty ? "Dirty" : "Crack", gateSeq, (unsigned long)QUALITY_SIDE_MS);
        // Do NOT claimServoGpio here — gpio_reset kills LEDC on 9g QUALITY.
        // Drive GATE RIGHT + QUALITY (Dirty RIGHT 50° / Crack LEFT 50°) together in sync.
        gateAndQualityTogether(GATE_RIGHT_US, qUs);
        gateAngle = 1;
        awaitNextEgg = false;
        weighArmedClean = false;
        weighArmedUntil = 0;
        weighArmedAt = 0;
        padEmptyLatched = false;
        padArrivalSeen = false;
        padArrivalAt = 0;
        padArrivalHits = 0;
        gateCycleBusy = true;
        gateCycleNeedsPush = false;  // no weigh wait ï¿½ ready after 3s rest
        gateCycleStartedMs = millis();
      }
      gateLatchedSide = wantSide;
      gateDecisionPulsed = wantSide;
      camGateDown = false;
      gateReturnAt = millis() + GATE_TRAVEL_MS;
      gateHoldUntil = gateReturnAt;
    } else if (gateDecisionPulsed == wantSide && gateAngle != 0) {
      // Already on correct side — hold only (no hard re-kick / overshoot).
      if (newCommit && gateSeq > 0) {
        lastGateSeqDone = gateSeq;
        // If reject side is already open and a new Crack/Dirty commit arrives,
        // re-aim QUALITY Y-diverter (Dirty RIGHT / Crack LEFT) and extend hold.
        if (wantSide > 0) {
          qualityServoWrite(dirty ? QUALITY_DIRTY_US : QUALITY_CRACK_US);
          gateReturnAt = millis() + GATE_TRAVEL_MS;
          gateHoldUntil = gateReturnAt;
        }
      }
      gatePwmPaused = false;
      gateTargetUs = (wantSide < 0) ? GATE_LEFT_US : GATE_RIGHT_US;
      if (gateReturnAt && (long)(millis() - gateReturnAt) >= 0) {
        // Soft rest after Dirty/Crack RIGHT (hard center kick was overshooting).
        gateAndQualityReturnRestSoft();
        gateAngle = 0;
        gateLatchedSide = 0;
        gateReturnAt = 0;
        gateHoldUntil = 0;
        camGateDown = true;
        // Dirty/Crack finished at rest. Clean stays busy until SORT+PUSH.
        if (gateCycleBusy && !gateCycleNeedsPush) {
          // Dirty/Crack 3s done ï¿½ no weigh wait. Next Clean OK now; next Dirty/Crack on new eggSeen.
          gateCycleBusy = false;
          gateCycleStartedMs = 0;
          lastSwungWantSide = 0;
          pendingAfterReject = true;
          rejectRestSide = 1;
          gateCamClearSince = true;
          Serial.println("GATE+QUALITY middle ï¿½ Dirty/Crack done (3s); next Clean/Dirty/Crack ready");
        } else {
          Serial.println("GATE+QUALITY middle ï¿½ Clean still waiting weigh/SORT/PUSH");
        }
        needPostGateTare = true;
      }
    }
  }
}
#endif  // EGG_DEVKIT


#if EGG_DEVKIT
// Parse plain "C1R0E1W1D0N12" from /api/gate-flags into JSON for applyFarmGateFromBody.
static void devkitFlagsToJson(const char* flags, char* outBody, size_t outCap) {
  if (!outBody || outCap < 80) return;
  int c = 0, r = 0, e = 0, w = 0, d = 0, seq = 0;
  if (flags) {
    const char* p = flags;
    while (*p) {
      if (*p == 'C' && (p[1] == '0' || p[1] == '1')) c = p[1] - '0';
      if (*p == 'R' && (p[1] == '0' || p[1] == '1')) r = p[1] - '0';
      if (*p == 'E' && (p[1] == '0' || p[1] == '1')) e = p[1] - '0';
      if (*p == 'W' && (p[1] == '0' || p[1] == '1')) w = p[1] - '0';
      if (*p == 'D' && (p[1] == '0' || p[1] == '1')) d = p[1] - '0';
      if (*p == 'N' && p[1] >= '0' && p[1] <= '9') {
        seq = 0;
        const char* q = p + 1;
        while (*q >= '0' && *q <= '9') {
          seq = seq * 10 + (*q - '0');
          q++;
        }
      }
      p++;
    }
  }
  const char* cam = "Pending";
  if (d) cam = "Dirty";
  else if (r) cam = "Crack";
  else if (c) cam = "Clean";
  snprintf(outBody, outCap,
           "{\"ok\":true,\"cleanEgg\":%s,\"rejectEgg\":%s,\"dirtyEgg\":%s,"
           "\"eggSeen\":%s,\"weighArm\":%s,\"cameraResult\":\"%s\",\"gateSeq\":%d}",
           c ? "true" : "false", r ? "true" : "false", d ? "true" : "false",
           e ? "true" : "false", w ? "true" : "false", cam, seq);
}

// Find "C1R0E1W1D0" / "C1R0E1W1D0N12" anywhere in a TLS reply.
static bool devkitExtractFlags(const char* buf, char* flagsOut) {
  if (!buf || !flagsOut) return false;
  for (const char* p = buf; *p; p++) {
    if (p[0] == 'C' && (p[1] == '0' || p[1] == '1') && p[2] == 'R' && (p[3] == '0' || p[3] == '1') && p[4] == 'E' && (p[5] == '0' || p[5] == '1') && p[6] == 'W' && (p[7] == '0' || p[7] == '1')) {
      int n = 8;
      if (p[8] == 'D' && (p[9] == '0' || p[9] == '1')) n = 10;
      if (p[n] == 'N' && p[n + 1] >= '0' && p[n + 1] <= '9') {
        n++;  // 'N'
        while (p[n] >= '0' && p[n] <= '9') n++;
      }
      if (n > 48) n = 48;
      memcpy(flagsOut, p, (size_t)n);
      flagsOut[n] = 0;
      return true;
    }
  }
  return false;
}

static unsigned long parseGateSeq(const char* body) {
  if (!body) return 0;
  const char* keys[] = { "\"gateSeq\":", "\"gateSeq\": " };
  for (unsigned k = 0; k < 2; k++) {
    const char* p = strstr(body, keys[k]);
    if (!p) continue;
    p += strlen(keys[k]);
    while (*p == ' ') p++;
    unsigned long v = 0;
    if (*p < '0' || *p > '9') continue;
    while (*p >= '0' && *p <= '9') {
      v = v * 10UL + (unsigned long)(*p - '0');
      p++;
    }
    return v;
  }
  return 0;
}

// Raw TLS GET ï¿½ Content-Length body read (HTTPClient getString often returns "").
static int devkitRawHttpsGet(const char* path, char* outBody, size_t outCap) {
  if (outBody && outCap) outBody[0] = 0;
  if (!path || !outBody || outCap < 16) return -1;
  eggEnableTlsPsram();
  const char* host = "egg-farm.eggsorting.site";
  WiFiClientSecure cli;
  cli.setInsecure();
  cli.setTimeout(10000);
  if (!cli.connect(host, 443, 10000)) {
    Serial.println("DevKit TLS connect fail");
    return -1;
  }
  char req[320];
  int rn = snprintf(req, sizeof(req),
                    "GET %s HTTP/1.0\r\n"
                    "Host: %s\r\n"
                    "User-Agent: EggFarm-DevKit/1\r\n"
                    "Accept: */*\r\n"
                    "Accept-Encoding: identity\r\n"
                    "Connection: close\r\n",
                    path, host);
  if (rn > 0 && (size_t)rn < sizeof(req) && strlen(FARM_DEVICE_TOKEN) > 0) {
    int add = snprintf(req + rn, sizeof(req) - (size_t)rn,
                       "X-Farm-Device-Token: %s\r\n", FARM_DEVICE_TOKEN);
    rn = (add > 0) ? (rn + add) : -1;
  }
  if (rn > 0 && (size_t)rn < sizeof(req)) {
    int add = snprintf(req + rn, sizeof(req) - (size_t)rn, "\r\n");
    rn = (add > 0) ? (rn + add) : -1;
  }
  if (rn <= 0 || (size_t)rn >= sizeof(req) || cli.write((const uint8_t*)req, (size_t)rn) != (size_t)rn) {
    cli.stop();
    return -1;
  }
  cli.flush();

  char line[160];
  size_t li = 0;
  int status = 0;
  int contentLen = -1;
  bool inBody = false;
  size_t bi = 0;
  unsigned long t0 = millis();
  while ((millis() - t0) < 12000UL) {
    int ch = cli.read();
    if (ch < 0) {
      if (!cli.connected() && !cli.available()) break;
      delay(2);
      yield();
      continue;
    }
    if (!inBody) {
      if (ch == '\n') {
        line[li < sizeof(line) - 1 ? li : sizeof(line) - 1] = 0;
        if (li > 0 && line[li - 1] == '\r') line[li - 1] = 0;
        if (li == 0 || (li == 1 && line[0] == '\r')) {
          inBody = true;
          li = 0;
          continue;
        }
        if (status == 0 && strncmp(line, "HTTP/", 5) == 0) {
          const char* sp = strchr(line, ' ');
          if (sp) status = atoi(sp + 1);
        } else if (strncasecmp(line, "Content-Length:", 15) == 0) {
          contentLen = atoi(line + 15);
        }
        li = 0;
      } else if (li < sizeof(line) - 1) {
        line[li++] = (char)ch;
      } else {
        li = 0;
      }
    } else {
      if (bi < outCap - 1) outBody[bi++] = (char)ch;
      if (contentLen >= 0 && (int)bi >= contentLen) break;
    }
  }
  outBody[bi] = 0;
  cli.stop();
  if (status > 0) return status;
  if (bi > 0) return 200;
  return -1;
}

// No-PSRAM DevKit: prefer JSON gate-cue (has Dirty vs Crack), then flags.
static int devkitFetchGateCue(char* outBody, size_t outCap) {
  if (outBody && outCap) outBody[0] = 0;
  if (!farmBackendIsHttps()) return -1;
  eggEnableTlsPsram();

  char raw[384];
  char flags[16];

  // 1) JSON /api/gate-cue first ï¿½ includes cameraResult Clean/Crack/Dirty.
  {
    int code = devkitRawHttpsGet("/api/gate-cue", raw, sizeof(raw));
    if (code == 200 && raw[0]) {
      char* a = strchr(raw, '{');
      char* b = strrchr(raw, '}');
      if (a && b && b > a && outBody && outCap > 1) {
        size_t m = (size_t)(b - a + 1);
        if (m >= outCap) m = outCap - 1;
        memcpy(outBody, a, m);
        outBody[m] = 0;
        return 200;
      }
    }
  }

  // 2) Plain-text /api/gate-flags (C/R/E/W/D) via raw TLS.
  {
    int code = devkitRawHttpsGet("/api/gate-flags", raw, sizeof(raw));
    if (code == 200 && devkitExtractFlags(raw, flags)) {
      devkitFlagsToJson(flags, outBody, outCap);
      return 200;
    }
    if (code != 200) {
      static unsigned long lastFl = 0;
      if (millis() - lastFl > 4000UL) {
        lastFl = millis();
        Serial.printf("DevKit gate-flags HTTP %d\n", code);
      }
    }
  }

  // 3) HTTPClient last resort (some cores read CF better this way).
  WiFiClientSecure cli;
  cli.setInsecure();
  cli.setTimeout(12000);
  HTTPClient http;
  http.setReuse(false);
  http.setConnectTimeout(10000);
  http.setTimeout(12000);
  String url = String(FARM_PUBLIC_URL) + "/api/gate-flags";
  if (http.begin(cli, url)) {
    http.addHeader("User-Agent", "EggFarm-DevKit/1");
    http.addHeader("Accept", "text/plain");
    http.addHeader("Accept-Encoding", "identity");
    http.addHeader("Connection", "close");
    if (strlen(FARM_DEVICE_TOKEN) > 0) {
      http.addHeader("X-Farm-Device-Token", FARM_DEVICE_TOKEN);
    }
    int code = http.GET();
    if (code == 200) {
      String body = http.getString();
      body.trim();
      if (devkitExtractFlags(body.c_str(), flags)) {
        devkitFlagsToJson(flags, outBody, outCap);
        http.end();
        cli.stop();
        return 200;
      }
    }
    http.end();
  }
  cli.stop();

  Serial.println("DevKit gate-cue empty body");
  return -2;
}

static int devkitPostStatus(const char* payload) {
  eggEnableTlsPsram();
  WiFiClientSecure cli;
  cli.setInsecure();
  cli.setTimeout(12000);
  HTTPClient http;
  http.setReuse(false);
  http.setConnectTimeout(10000);
  http.setTimeout(12000);
  String url = String(FARM_PUBLIC_URL) + "/api/status";
  if (!http.begin(cli, url)) return -1;
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Connection", "close");
  if (strlen(FARM_DEVICE_TOKEN) > 0) {
    http.addHeader("X-Farm-Device-Token", FARM_DEVICE_TOKEN);
  }
  int code = http.POST((uint8_t*)payload, strlen(payload));
  http.end();
  cli.stop();
  return code;
}
#endif

void heartbeat(float g) {
#if ARDUINO_LOCAL && !GATE_FROM_FARM
  (void)g;
  return;
#elif EGG_DEVKIT && SCALE_ONLY
  (void)g;
  return;
#else
  // Allow GATE cue even if pad is occupied ï¿½ Clean must still open P14.
  // Only skip during active ADC settle/sample to protect grams.
#if USE_CELL_FSM
  if (eggSession && (cellFsmState == 2 || cellFsmState == 3)) return;
#endif
  if (wifiSwitching) return;
  if (WiFi.status() != WL_CONNECTED || strlen(FARM_BACKEND_URL) == 0) return;
  if (!urlStatus.length()) {
    if (farmBackendIsHttps() && FARM_PUBLIC_URL[0]) applyBackend(FARM_PUBLIC_URL);
    else if (activeBackend[0]) applyBackend(activeBackend);
    else applyBackend(FARM_BACKEND_URL);
  }
#if EGG_DEVKIT
  // Pause GATE soft-PWM only â€” ENTRANCE LEDC stays live on P13.
  gatePwmPaused = true;
  if (!takeHttpOut(50)) {
    gatePwmPaused = false;
    return;
  }
#else
  // Prefer live push: wait for first JPEG, then only HB if campush is idle.
  // Early HB + HTTPClient::getString raced campush ? InstrFetchProhibited reboot loop.
  if (camJpgLen < 200 && millis() < 30000UL) return;
  // Never steal the HTTP lock while a fresh JPEG is waiting to POST ï¿½ that
  // caused http_last=-2 then Core1 PC=0 crashes every few seconds.
  if (camPushRunning && camJpgSeq != camJpgPushed) return;
  if (!takeHttpOut(20)) return;
#endif

#if EGG_DEVKIT
  // Auto GATE: LAN first, then Cloudflare tunnel gate-cue. Must send device token
  // (401 without it ? Clean never reaches DevKit ? gateway never opens).
  int ip0 = 0, ip1 = 0, ip2 = 0, ip3 = 0;
  const char* pUrl = strstr(activeBackend, "://");
  pUrl = pUrl ? pUrl + 3 : activeBackend;
  // Prefer secrets LAN IP even if activeBackend drifted to https tunnel.
  const char* lanUrl = FARM_BACKEND_URL;
  const char* lanHostPart = strstr(lanUrl, "://");
  lanHostPart = lanHostPart ? lanHostPart + 3 : lanUrl;
  char host[16] = { 0 };
  int c = -1;
  static char hbBody[512];
  hbBody[0] = 0;
  char payload[160];
  int plen = snprintf(payload, sizeof(payload),
                      "{\"status\":\"ONLINE\",\"device\":\"ESP32-DevKit\",\"weightGrams\":%.1f}",
                      (g >= 0) ? g : 0.0f);

  bool haveLanIp = (sscanf(lanHostPart, "%d.%d.%d.%d", &ip0, &ip1, &ip2, &ip3) == 4);
  if (haveLanIp) {
    snprintf(host, sizeof(host), "%d.%d.%d.%d", ip0, ip1, ip2, ip3);
    const uint32_t connectMs = hbFails >= 1 ? 500u : 400u;
    const unsigned long replyMs = 700UL;

    WiFiClient cli;
    cli.setTimeout(replyMs);
    if (cli.connect(host, 8000, connectMs)) {
      char req[384];
      int rn = snprintf(req, sizeof(req),
                        "POST /api/status HTTP/1.0\r\n"
                        "Host: %s\r\n"
                        "Content-Type: application/json\r\n"
                        "Connection: close\r\n"
                        "Content-Length: %d\r\n",
                        host, plen);
      if (strlen(FARM_DEVICE_TOKEN) > 0) {
        rn += snprintf(req + rn, sizeof(req) - rn,
                       "X-Farm-Device-Token: %s\r\n", FARM_DEVICE_TOKEN);
      }
      rn += snprintf(req + rn, sizeof(req) - rn, "\r\n");
      cli.write((const uint8_t*)req, rn);
      cli.write((const uint8_t*)payload, plen);
      cli.flush();
      c = readFarmHttpReply(cli, hbBody, sizeof(hbBody), replyMs);
      cli.stop();
    }
    // Always pull gate-cue with token ï¿½ sticky Clean/Crack for auto GATE.
    {
      WiFiClient cli2;
      cli2.setTimeout(replyMs);
      if (cli2.connect(host, 8000, connectMs)) {
        char greq[320];
        int gn = snprintf(greq, sizeof(greq),
                          "GET /api/gate-cue HTTP/1.0\r\n"
                          "Host: %s\r\n"
                          "Accept: application/json\r\n"
                          "Connection: close\r\n",
                          host);
        if (strlen(FARM_DEVICE_TOKEN) > 0) {
          gn += snprintf(greq + gn, sizeof(greq) - gn,
                         "X-Farm-Device-Token: %s\r\n", FARM_DEVICE_TOKEN);
        }
        gn += snprintf(greq + gn, sizeof(greq) - gn, "\r\n");
        cli2.write((const uint8_t*)greq, gn);
        cli2.flush();
        char cueBody[512];
        cueBody[0] = 0;
        int gc = readFarmHttpReply(cli2, cueBody, sizeof(cueBody), replyMs);
        cli2.stop();
        if (gc == 200 && cueBody[0]) {
          strncpy(hbBody, cueBody, sizeof(hbBody) - 1);
          hbBody[sizeof(hbBody) - 1] = 0;
          c = 200;
        }
      }
    }
  }

  // LAN down (common on phone hotspots with client isolation): use tunnel.
  // POST /api/status so IoT marks DevKit online, then GET gate-cue for GATE.
  if (c != 200 || !hbBody[0]) {
    static unsigned long lastTlsCueAt = 0;
    // First miss ? try soon; while LAN stays dead keep ~10s tunnel HB.
    const unsigned long tlsGapMs = (lanPushFailStreak >= 2) ? 10000UL : 12000UL;
    if (FARM_PUBLIC_URL[0] && (lastTlsCueAt == 0 || millis() - lastTlsCueAt > tlsGapMs)) {
      lastTlsCueAt = millis();
      applyBackend(FARM_PUBLIC_URL);
      // Register DevKit on dashboard (gate-cue alone does not set hardwareOnline).
      int pc = httpsExchangeCapture(
        "POST", "/api/status", (const uint8_t*)payload, (size_t)plen,
        "application/json", nullptr, 0);
      int tc = httpsExchangeCapture(
        "GET", "/api/gate-cue", nullptr, 0, "application/json",
        hbBody, sizeof(hbBody));
      if (tc == 200 && hbBody[0]) {
        c = 200;
        lanPushFailStreak = (uint8_t)min(250, (int)lanPushFailStreak + 1);
        if (pc == 200) {
          Serial.printf("TUNNEL DevKit HB OK rssi=%d\n", WiFi.RSSI());
        }
      } else if (haveLanIp) {
        applyBackend(FARM_BACKEND_URL);
      }
    } else if (haveLanIp) {
      applyBackend(FARM_BACKEND_URL);
    }
  } else if (haveLanIp && farmBackendIsHttps()) {
    applyBackend(FARM_BACKEND_URL);
  }

  giveHttpOut();
  gatePwmPaused = false;
  // Swing GATE the instant Clean/Crack cue arrives ï¿½ fully automatic.
  if (c != 200) {
    hbFails++;
    if (hbFails == 3 || hbFails % 10 == 0) {
      Serial.printf(
        "Laptop HB fail x%d http=%d rssi=%d ï¿½ keep trying ? %s\n",
        hbFails, c, WiFi.RSSI(), activeBackend);
    }
  } else {
    bool wasDown = (hbFails >= 3) || !hbEverOk;
    hbFails = 0;
    hbEverOk = true;
    // Keep lan fail streak if this cue came via tunnel (set above).
    if (!farmBackendIsHttps()) lanPushFailStreak = 0;
    // Prefer LAN again after tunnel backup (faster Clean/Crack/Dirty assigns).
    if (farmBackendIsHttps() && farmPreferLan()) {
      static unsigned long lanRetryAt = 0;
      if (lanRetryAt == 0 || millis() - lanRetryAt > 12000UL) {
        lanRetryAt = millis();
        applyBackend(FARM_BACKEND_URL);
      }
    }
    if (wasDown) {
      Serial.printf("Farm cue OK rssi=%d ï¿½ auto GATE armed\n", WiFi.RSSI());
    }
    // Show what camera sent so we know auto Clean reached DevKit.
    if (strstr(hbBody, "\"cleanEgg\":true") || strstr(hbBody, "\"cameraResult\":\"Clean\"") || strstr(hbBody, "\"cleanEgg\": true")) {
      static unsigned long lastCleanLog = 0;
      if (millis() - lastCleanLog > 2000UL) {
        lastCleanLog = millis();
        Serial.println("AUTO Clean cue ï¿½ opening GATE LEFT");
      }
    }
#if !SERIAL_WEIGHT_ONLY
    {
      static unsigned long lastCueLog = 0;
      if (millis() - lastCueLog > 12000UL) {
        lastCueLog = millis();
        Serial.printf(
          "HB cue len=%u clean=%d reject=%d dirty=%d crack=%d eggSeen=%d seq=%lu\n",
          (unsigned)strlen(hbBody),
          (strstr(hbBody, "\"cleanEgg\":true") || strstr(hbBody, "\"cleanEgg\": true")) ? 1 : 0,
          (strstr(hbBody, "\"rejectEgg\":true") || strstr(hbBody, "\"rejectEgg\": true")) ? 1 : 0,
          (strstr(hbBody, "\"dirtyEgg\":true") || strstr(hbBody, "\"dirtyEgg\": true") || strstr(hbBody, "\"cameraResult\":\"Dirty\"")) ? 1 : 0,
          (strstr(hbBody, "\"cameraResult\":\"Crack\"")) ? 1 : 0,
          (strstr(hbBody, "\"eggSeen\":true") || strstr(hbBody, "\"eggSeen\": true")) ? 1 : 0,
          parseGateSeq(hbBody));
      }
    }
#endif
    applyFarmGateFromBody(hbBody);
  }
#else
  // Lock already taken above â€” skip fast so live push can own Wiâ€‘Fi.
  if (!streamUrl.length()) refreshStreamUrl();
  const char* devName = "ESP32-CAM";
  char pbuf[768];
  int n = snprintf(pbuf, sizeof(pbuf), "{\"status\":\"ONLINE\",\"device\":\"%s\",\"zoom\":%.2f", devName, camZoom);
  if (streamUrl.length()) n += snprintf(pbuf + n, sizeof(pbuf) - n, ",\"streamUrl\":\"%s\"", streamUrl.c_str());
  if (streamUrl.length()) {
    String jpgUrl = streamUrl;
    jpgUrl.replace(":81/mjpeg", ":82/jpg");
    n += snprintf(pbuf + n, sizeof(pbuf) - n, ",\"jpgUrl\":\"%s\"", jpgUrl.c_str());
  }
  n += snprintf(pbuf + n, sizeof(pbuf) - n, ",\"cam\":%d,\"h\":%u,\"p\":%u,\"jpg\":%u",
                camState, (unsigned)camHeap, (unsigned)camPsram, (unsigned)camJpgLen);
  // Report the sensor through the tunnel. The local :81/:82 web server is
  // deliberately skipped in tunnel mode, so GET /sensor is unreachable there.
  n += snprintf(pbuf + n, sizeof(pbuf) - n,
                ",\"sensorPid\":\"0x%04x\",\"sensorName\":\"%s\","
                "\"sensorMode\":\"%s\",\"sensorFrame\":\"%dx%d\","
                "\"softQ\":%d,\"hwJpeg\":%s",
                (unsigned)camSensorPid,
                camSensorName(),
                camSensorTag,
                (int)resolution[camLiveSize].width, (int)resolution[camLiveSize].height,
                (int)CAM_SOFT_JPEG_Q, camSkipHwJpeg ? "false" : "true");
  if (g >= 0) n += snprintf(pbuf + n, sizeof(pbuf) - n, ",\"weightGrams\":%.1f", g);
  snprintf(pbuf + n, sizeof(pbuf) - n, "}");
  int c = -1;
  if (farmBackendIsHttps()) {
    // Capture HB JSON so rebootCam / aec work on tunnel (not LAN-only).
    char hbCam[384];
    c = httpsExchangeCapture(
      "POST", "/api/status", (const uint8_t*)pbuf, strlen(pbuf),
      "application/json", hbCam, sizeof(hbCam));
    if (c == 200 && hbCam[0]) camApplyAecFromJson(hbCam);
  } else {
    // Raw WiFiClient ï¿½ HTTPClient on Core1 races campush and panics PC=0.
    int ip0 = 0, ip1 = 0, ip2 = 0, ip3 = 0;
    const char* pUrl = strstr(activeBackend, "://");
    pUrl = pUrl ? pUrl + 3 : activeBackend;
    char host[16] = { 0 };
    char hbCam[384];
    hbCam[0] = 0;
    if (sscanf(pUrl, "%d.%d.%d.%d", &ip0, &ip1, &ip2, &ip3) == 4) {
      snprintf(host, sizeof(host), "%d.%d.%d.%d", ip0, ip1, ip2, ip3);
      WiFiClient cli;
      const uint32_t connectMs = hbFails >= 2 ? 700u : 450u;
      const unsigned long replyMs = 600UL;
      cli.setTimeout(replyMs);
      if (cli.connect(host, 8000, connectMs)) {
        const int plen = (int)strlen(pbuf);
        char req[384];
        int rn = snprintf(req, sizeof(req),
                          "POST /api/status HTTP/1.0\r\n"
                          "Host: %s\r\n"
                          "Content-Type: application/json\r\n"
                          "Connection: close\r\n"
                          "Content-Length: %d\r\n",
                          host, plen);
        if (strlen(FARM_DEVICE_TOKEN) > 0) {
          rn += snprintf(req + rn, sizeof(req) - rn,
                         "X-Farm-Device-Token: %s\r\n", FARM_DEVICE_TOKEN);
        }
        rn += snprintf(req + rn, sizeof(req) - rn, "\r\n");
        cli.write((const uint8_t*)req, rn);
        cli.write((const uint8_t*)pbuf, plen);
        cli.flush();
        c = readFarmHttpReply(cli, hbCam, sizeof(hbCam), replyMs);
        cli.stop();
        if (c == 200 && hbCam[0] && camJpgLen >= 200) camApplyAecFromJson(hbCam);
      }
    } else {
      giveHttpOut();
      hbFails++;
      if (hbFails >= 2) farmUseTunnel("HB non-IP URL");
      return;
    }
  }
  giveHttpOut();
  if (c != 200) {
    hbFails++;
    if (!farmBackendIsHttps() && hbFails >= 2) farmUseTunnel("HB POST fail");
    if (hbFails == 1 || hbFails % 5 == 0) {
      Serial.printf("Laptop HB fail x%d http=%d rssi=%d (stay on %s) â†’ %s\n",
                    hbFails, c, WiFi.RSSI(), WiFi.SSID().c_str(), activeBackend);
    }
  } else {
    hbFails = 0;
    hbEverOk = true;
  }
#endif
#endif  // ARDUINO_LOCAL && !GATE_FROM_FARM
}

void applyBeltSpeedPct(int pct) {
  if (pct < 0) pct = 0;
  if (pct > 100) pct = 100;
  if (!beltLedcReady) {
    beltLedcReady = ledcAttachChannel(MOTOR_ENA_PIN, MOTOR_PWM_FREQ_HZ, MOTOR_PWM_RES_BITS, MOTOR_LEDC_CH);
    if (!beltLedcReady) {
      pinMode(MOTOR_ENA_PIN, OUTPUT);
    }
  }
  uint32_t duty = (uint32_t)((pct * 255 + 50) / 100);
  if (beltLedcReady) {
    ledcWrite(MOTOR_ENA_PIN, duty);
  } else {
    digitalWrite(MOTOR_ENA_PIN, pct > 0 ? HIGH : LOW);
  }
  beltCurrentPct = pct;
}

void setBeltScanSlow(bool slow, const char* reason) {
  bool wasSlow = beltSlowForScan;
  beltSlowForScan = slow;
  if (slow) {
    if (!wasSlow) beltSlowSinceAt = millis();
  } else {
    beltSlowSinceAt = 0;
  }
  int targetPct = slow ? beltScanPct : beltNormalPct;
  if (beltOn && motorRun && beltCurrentPct != targetPct) {
    applyBeltSpeedPct(targetPct);
    Serial.printf("BELT speed -> %d%% (%s)\n", targetPct, reason ? reason : (slow ? "scan" : "normal"));
  }
}

void serviceBeltSpeed() {
  if (beltSlowForScan && beltSlowSinceAt != 0 && millis() - beltSlowSinceAt > BELT_SLOW_MAX_MS) {
    setBeltScanSlow(false, "scan timeout -> resume 100%");
  }
}

void stopBelt() {
  pinMode(MOTOR_PIN, OUTPUT);
  pinMode(MOTOR_IN2_PIN, OUTPUT);
  digitalWrite(MOTOR_PIN, LOW);
  digitalWrite(MOTOR_IN2_PIN, LOW);
  applyBeltSpeedPct(0);
  motorRun = false;
}

void startBelt() {
  // Direction on IN1/IN2 (GPIO); PWM speed on ENA (LEDC ch 4, separate from 50Hz servos).
  pinMode(MOTOR_PIN, OUTPUT);
  pinMode(MOTOR_IN2_PIN, OUTPUT);
  if (motorForward) {
    digitalWrite(MOTOR_IN2_PIN, LOW);
    digitalWrite(MOTOR_PIN, HIGH);
  } else {
    digitalWrite(MOTOR_PIN, LOW);
    digitalWrite(MOTOR_IN2_PIN, HIGH);
  }
  int targetPct = beltSlowForScan ? beltScanPct : beltNormalPct;
  applyBeltSpeedPct(targetPct);
  motorRun = true;
  Serial.printf("BELT START %d%% (ENA=P%d IN1=P%d=%d IN2=P%d=%d pwm=%d)\n",
                targetPct, MOTOR_ENA_PIN,
                MOTOR_PIN, motorForward ? 1 : 0,
                MOTOR_IN2_PIN, motorForward ? 0 : 1,
                beltLedcReady ? 1 : 0);
}

void learnIrIdle() {
  // IR sensor removed ï¿½ no-op kept for old call sites.
  irEgg = false;
  eggLatched = false;
}

void sampleIr() {
  // IR sensor removed ï¿½ entrance times out to MIDDLE on its own.
  irEgg = false;
}

void holdSckLow() {
  gpio_hold_dis(GPIO_NUM_12);
  pinMode(hxSckPin, OUTPUT);
  digitalWrite(hxSckPin, LOW);
}

void latchSckLow() {
  holdSckLow();
}

void claimServoGpio(int pin) {
  gpio_num_t p = (gpio_num_t)pin;
  rtc_gpio_deinit(p);
  gpio_hold_dis(p);
  gpio_pulldown_dis(p);
  gpio_pullup_dis(p);
  ledcDetach(pin);
  gpio_reset_pin(p);
  pinMode(pin, OUTPUT);
  digitalWrite(pin, LOW);
}

int servoSlot(int pin) {
  if (pin == SERVO_REJECT_PIN) return 0;
  if (pin == SERVO_SIZE_PIN) return 1;
  if (pin == SERVO_CAM_PIN) return 2;
  if (pin == ENTRANCE_PIN) return 3;
  return -1;
}

void servoApply(int slot) {
  if (slot < 0 || slot > 3) return;
  int us = servoTargetUs[slot];
  // Slot 1 = PUSH micro 9g (500–2400). Slot 2 = GATE MG995/MG996 (500–2500).
  const int usMin = (slot == 1) ? MICRO_MIN_US : ((slot == 2) ? MG995_MIN_US : 500);
  const int usMax = (slot == 1) ? MICRO_MAX_US : ((slot == 2) ? MG995_MAX_US : 2500);
  if (us < usMin) us = usMin;
  if (us > usMax) us = usMax;
  servoTargetUs[slot] = us;
  // Pulse is generated by servoFrameCb ï¿½ only the target is stored here.
}

void servoKickDrive() {
  servoDriveUntil = millis() + SERVO_DRIVE_MS;
  if (!servoTimer || !servoDriverOk) return;
  if (!servoTimerRunning) {
    if (esp_timer_start_periodic(servoTimer, 20000) == ESP_OK) servoTimerRunning = true;
  }
}

// One 50 Hz frame: HIGH for target Âµs on each horn, then LOW (bit-bang).
// Stops after SERVO_DRIVE_MS so horns do not chatter when idle.
static void servoFrameCb(void* /*arg*/) {
  if (servoFrameBusy || !servoDriverOk) return;
  servoFrameBusy = true;
  if ((long)(millis() - servoDriveUntil) >= 0) {
    for (int i = 0; i < 4; i++) {
#if EGG_DEVKIT
      // PUSH/SORT only â€” GATE/ENTRANCE are soft-PWM in the main loop.
      if (servoPins[i] == ENTRANCE_PIN || servoPins[i] == SERVO_CAM_PIN) continue;
#endif
      digitalWrite(servoPins[i], LOW);
    }
    if (servoTimer && servoTimerRunning) {
      esp_timer_stop(servoTimer);
      servoTimerRunning = false;
    }
    servoFrameBusy = false;
    return;
  }
  for (int i = 0; i < 4; i++) {
    int pin = servoPins[i];
#if EGG_DEVKIT
    if (pin == ENTRANCE_PIN || pin == SERVO_CAM_PIN) continue;
    // Don't fight the dedicated PUSH 100ï¿½?MIDDLE burst.
    if (pin == SERVO_SIZE_PIN && pushStrokeActive) continue;
#endif
    int us = servoTargetUs[i];
    const int usMin = (pin == SERVO_SIZE_PIN) ? MICRO_MIN_US
                     : ((pin == SERVO_CAM_PIN) ? MG995_MIN_US : 500);
    const int usMax = (pin == SERVO_SIZE_PIN) ? MICRO_MAX_US
                     : ((pin == SERVO_CAM_PIN) ? MG995_MAX_US : 2500);
    if (us < usMin) us = usMin;
    if (us > usMax) us = usMax;
    digitalWrite(pin, HIGH);
    delayMicroseconds(us);
    digitalWrite(pin, LOW);
    delayMicroseconds(40);
  }
  servoFrameBusy = false;
}

void irEnsureInterrupt() {}  // IR removed
void pollIrObjectPass() {}   // IR removed

#if EGG_DEVKIT
// 9g micros NEED continuous 50Hz PWM. Ending with digitalWrite(LOW) makes SG90 limp
// (PUSH looked OK because its long blocking burst stayed continuous). Use LEDC for all three (P13/P14/P27).
static bool entranceLedcOn = false;
static bool qualityLedcOn = false;
static bool gateLedcOn = false;

static void microLedcWrite(int pin, int us) {
  const int usMin = (pin == SERVO_CAM_PIN) ? MG995_MIN_US : MICRO_MIN_US;
  const int usMax = (pin == SERVO_CAM_PIN) ? MG995_MAX_US : MICRO_MAX_US;
  if (us < usMin) us = usMin;
  if (us > usMax) us = usMax;
  bool* on = (pin == ENTRANCE_PIN) ? &entranceLedcOn
           : ((pin == SERVO_CAM_PIN) ? &gateLedcOn : &qualityLedcOn);
  if (!*on) {
    // ESP32 Arduino 3.x: attach 50Hz / 14-bit ? period 20000ï¿½s
    if (!ledcAttach(pin, 50, 14)) {
      // Fallback bit-bang if LEDC fails
      pinMode(pin, OUTPUT);
      for (int i = 0; i < 40; i++) {
        digitalWrite(pin, HIGH);
        delayMicroseconds(us);
        digitalWrite(pin, LOW);
        if (us < 20000) delayMicroseconds(20000 - us);
        else delayMicroseconds(100);
        if ((i & 3) == 3) yield();
      }
      return;
    }
    *on = true;
  }
  // duty = us / 20000 * 2^14
  uint32_t duty = (uint32_t)(((uint64_t)us * 16384ULL) / 20000ULL);
  if (duty >= 16384) duty = 16383;
  ledcWrite(pin, duty);
}

static void microLedcHold(int pin, int us, int holdMs) {
  microLedcWrite(pin, us);
  if (holdMs < 200) holdMs = 200;
  unsigned long t0 = millis();
  while ((long)(millis() - t0) < holdMs) {
    yield();
    delay(10);
  }
}

static void hornForceBurst(int pin, int us, int frames) {
  const bool isMg = (pin == SERVO_CAM_PIN
#if EGG_DEVKIT
                     || pin == SERVO_QUALITY_PIN
#endif
  );
  const int usMin = isMg ? MG995_MIN_US : MICRO_MIN_US;
  const int usMax = isMg ? MG995_MAX_US : MICRO_MAX_US;
  if (us < usMin) us = usMin;
  if (us > usMax) us = usMax;
  // ENTRANCE (P13), GATE (P14), and QUALITY (P27) all use hardware 50 Hz LEDC PWM.
  if (pin == ENTRANCE_PIN || pin == SERVO_CAM_PIN || pin == SERVO_QUALITY_PIN) {
    int ms = frames * 20;
    if (ms < 400) ms = 400;
    microLedcHold(pin, us, ms);
    return;
  }
  if (frames > 45) frames = 45;
  ledcDetach(pin);
  pinMode(pin, OUTPUT);
  for (int i = 0; i < frames; i++) {
    digitalWrite(pin, HIGH);
    delayMicroseconds(us);
    digitalWrite(pin, LOW);
    if (us < 20000) delayMicroseconds(20000 - us);
    else delayMicroseconds(100);
    if ((i & 3) == 3) yield();
  }
}

static void entrancePulsePos(int us, int frames) {
  int ms = frames * 20;
  if (ms < 80) ms = 80;
  microLedcHold(ENTRANCE_PIN, us, ms);
}

static void qualityPulsePos(int us, int frames) {
  int ms = frames * 20;
  if (ms < 500) ms = 500;
  microLedcHold(SERVO_QUALITY_PIN, us, ms);
}

static void entranceDoDownStroke() {
  // Positional return: OPEN ? MIDDLE (must finish ï¿½ never leave horn open).
  entranceStrokeActive = true;
  entrancePwmActive = false;
  int frames = (int)(ENTRANCE_DOWN_MS / 20UL);
  if (frames < 12) frames = 12;
  Serial.println(">>> ENTRANCE MIDDLE <<<");
  Serial.printf("ENTRANCE P13 MIDDLE (%dus x %d frames)\n",
                ENTRANCE_STOP_US, frames);
  entrancePulsePos(ENTRANCE_STOP_US, frames);
  int brakeFrames = (int)(ENTRANCE_BRAKE_MS / 20UL);
  if (brakeFrames < 4) brakeFrames = 4;
  entrancePulsePos(ENTRANCE_STOP_US, brakeFrames);
  entranceOpen = false;
  entranceMovingUp = false;
  entranceDownReq = false;
  entranceUpFramesDone = 0;
  entranceAt = millis();
  int slot = servoSlot(ENTRANCE_PIN);
  if (slot >= 0) servoTargetUs[slot] = ENTRANCE_STOP_US;
  entrancePwmUs = ENTRANCE_STOP_US;
  entrancePwmActive = true;
  entrancePwmUntil = millis() + ENTRANCE_HOLD_PWM_MS;
  entranceStrokeActive = false;
  noteEntranceScaleShock();
}

static void entranceServoWrite(int us) {
  // Same pattern as working PUSH: full OPEN burst, then auto MIDDLE.
  const bool openIsLow = (ENTRANCE_OPEN_US < ENTRANCE_STOP_US);
  const bool goOpen = openIsLow ? (us < ENTRANCE_STOP_US) : (us > ENTRANCE_STOP_US);
  const int driveUs = goOpen ? ENTRANCE_OPEN_US : ENTRANCE_STOP_US;
  int slot = servoSlot(ENTRANCE_PIN);
  if (slot >= 0) servoTargetUs[slot] = driveUs;

  Serial.printf("ENTRANCE P13 %s (%dus) [9g]\n",
                goOpen ? "OPEN full" : "MIDDLE", driveUs);

  if (!goOpen) {
    entranceMovingUp = false;
    entranceDoDownStroke();
    return;
  }

  entranceStrokeActive = true;
  entrancePwmActive = false;
  entranceMovingUp = true;
  entranceOpen = true;
  entranceDownReq = false;
  entranceUpFramesDone = 0;

  int moveFrames = (int)(ENTRANCE_MOVE_MS / 20UL);
  if (moveFrames < 12) moveFrames = 12;
  if (moveFrames > 40) moveFrames = 40;
  int holdFrames = 2;

  // Dedicated bursts (PUSH style) ï¿½ soft PWM alone was too weak for 9g.
  entrancePulsePos(driveUs, moveFrames);
  entrancePulsePos(driveUs, holdFrames);
  entranceUpFramesDone = moveFrames;

  Serial.println("ENTRANCE OPEN done ï¿½ auto MIDDLE");
  entranceDoDownStroke();
  forceResetDEma = true;
#if EGG_DEVKIT
  latchSckLow();
#endif
  entranceScaleQuietUntil = millis() + ENTRANCE_AFTER_MS;
  Serial.println("ENTRANCE MIDDLE parked ï¿½ ready for next egg");
}

static void gateServoWrite(int us) {
  // GATE is MG995/MG996 after the hardware swap — stay in 500–2500µs.
  // Do not jump: set target and let serviceHornPwm() slew at GATE_SPEED_PCT.
  if (us < MG995_MIN_US) us = MG995_MIN_US;
  if (us > MG995_MAX_US) us = MG995_MAX_US;
  int slot = servoSlot(SERVO_CAM_PIN);
  if (slot >= 0) servoTargetUs[slot] = us;
  gateTargetUs = us;
}

// Return both to middle after Dirty/Crack. GATE soft (less overshoot);
// QUALITY needs a full kick home (weak burst left it stuck on the divert side).
static void gateAndQualityReturnRestSoft() {
  int gslot = servoSlot(SERVO_CAM_PIN);
  if (gslot >= 0) servoTargetUs[gslot] = GATE_CENTER_US;
  gateTargetUs = GATE_CENTER_US;  // move GATE home immediately via hardware LEDC
  gatePwmUs = GATE_CENTER_US;
  microLedcWrite(SERVO_CAM_PIN, GATE_CENTER_US);
  // Only return QUALITY now if its 5s hold has finished; otherwise let serviceHornPwm() return it at qualityReturnAt.
  if (qualityReturnAt == 0 || (long)(millis() - qualityReturnAt) >= 0) {
    qualityReturnAt = 0;
    qualityPwmUs = QUALITY_CENTER_US;
    qualityPwmActive = true;
    qualityPwmUntil = millis() + 2800UL;
    qualityPulsePos(QUALITY_CENTER_US, 50);
    qualityPulsePos(QUALITY_CENTER_US, 20);
    Serial.println("GATE slew -> MIDDLE (80%) + QUALITY full -> MIDDLE [MG996R]");
  } else {
    Serial.println("GATE slew -> MIDDLE (80%); QUALITY holding until 5s timer finishes [MG996R]");
  }
}

void serviceHornPwm() {
  if (!servoDriverOk) return;
  unsigned long now = millis();
  if (now - hornPwmPhaseAt < 20UL) return;
  hornPwmPhaseAt = now;
  // ENTRANCE/QUALITY 9g: keep LEDC running (never digitalWrite LOW ï¿½ that limp-kills SG90).
  if (entrancePwmActive && !entranceStrokeActive) {
    if (entrancePwmUntil != 0 && (long)(now - entrancePwmUntil) >= 0) {
      entrancePwmActive = false;
      // Stay at MIDDLE via LEDC (do not float the pin).
      microLedcWrite(ENTRANCE_PIN, ENTRANCE_STOP_US);
    } else {
      microLedcWrite(ENTRANCE_PIN, entrancePwmUs);
    }
  }
  // GATE P14 (MG995/MG996): continuous hardware 50Hz LEDC (never pauses during Wi-Fi/HB/HX711).
  {
    // Ramp toward target at GATE_SPEED_PCT (80% of full slew per 20ms frame).
    int tgt = gateTargetUs;
    if (tgt < MG995_MIN_US) tgt = MG995_MIN_US;
    if (tgt > MG995_MAX_US) tgt = MG995_MAX_US;
    int gus = gatePwmUs;
    int step = GATE_SLEW_US;
    if (step < 1) step = 1;
    if (gus < tgt) {
      gus += step;
      if (gus > tgt) gus = tgt;
    } else if (gus > tgt) {
      gus -= step;
      if (gus < tgt) gus = tgt;
    }
    if (gus < MG995_MIN_US) gus = MG995_MIN_US;
    if (gus > MG995_MAX_US) gus = MG995_MAX_US;
    gatePwmUs = gus;
    microLedcWrite(SERVO_CAM_PIN, gus);
  }
  // QUALITY: Crack LEFT / Dirty RIGHT 50ï¿½, then AUTO MIDDLE.
  if (qualityReturnAt && (long)(now - qualityReturnAt) >= 0) {
    qualityReturnAt = 0;
    qualityPwmUs = QUALITY_CENTER_US;
    qualityPwmActive = true;
    qualityPwmUntil = now + 2500UL;
    // Hard burst home first (9g), then LEDC hold ï¿½ same idea as PUSH snap middle.
    qualityPulsePos(QUALITY_CENTER_US, 40);
    qualityPulsePos(QUALITY_CENTER_US, 15);
    microLedcHold(SERVO_QUALITY_PIN, QUALITY_CENTER_US, 900);
    Serial.println("QUALITY P27 ? AUTO MIDDLE (after 50ï¿½ divert)");
  }
  if (qualityPwmActive) {
    if (qualityPwmUntil != 0 && (long)(now - qualityPwmUntil) >= 0) {
      qualityPwmActive = false;
      microLedcWrite(SERVO_QUALITY_PIN, QUALITY_CENTER_US);
    } else {
      microLedcWrite(SERVO_QUALITY_PIN, qualityPwmUs);
    }
  }
  yield();
}
#endif

bool servoDriverInit() {
  if (servoDriverOk) return true;
  const int restUs[4] = { SORT_MID_US, PUSH_HOME_US, GATE_CENTER_US, ENTRANCE_STOP_US };
  for (int i = 0; i < 4; i++) {
    claimServoGpio(servoPins[i]);
    servoTargetUs[i] = restUs[i];
  }
  esp_timer_create_args_t args = {};
  args.callback = &servoFrameCb;
  args.arg = nullptr;
  args.dispatch_method = ESP_TIMER_TASK;
  args.name = "servo50";
  if (esp_timer_create(&args, &servoTimer) != ESP_OK) {
    Serial.println("SERVO timer create failed");
    return false;
  }
  servoTimerRunning = false;
  servoDriverOk = true;
#if EGG_DEVKIT
  gatePwmPaused = false;
  entrancePwmUs = ENTRANCE_STOP_US;
  entrancePwmActive = false;
  entrancePwmUntil = 0;
  gatePwmUs = GATE_CENTER_US;
  gateTargetUs = GATE_CENTER_US;
  entranceLedcOn = false;
  qualityLedcOn = false;
  gateLedcOn = false;
  // Park 9g ENTRANCE (P13), GATE (P14), and QUALITY (P27) with continuous hardware LEDC 50Hz.
  microLedcWrite(ENTRANCE_PIN, ENTRANCE_STOP_US);
  microLedcWrite(SERVO_CAM_PIN, GATE_CENTER_US);
  microLedcWrite(SERVO_QUALITY_PIN, QUALITY_CENTER_US);
  entrancePwmUs = ENTRANCE_STOP_US;
  entrancePwmActive = true;
  entrancePwmUntil = millis() + 2500UL;
  qualityPwmUs = QUALITY_CENTER_US;
  qualityPwmActive = true;
  qualityPwmUntil = millis() + 2500UL;
  qualityReturnAt = 0;
#endif
  servoKickDrive();
#if !SIMPLE_CELL_UI
  Serial.println("SERVO ready ï¿½ 9g ENTRANCE/QUALITY on LEDC 50Hz");
#endif
  return true;
}

void servoRestart() {
  if (servoTimer) {
    if (servoTimerRunning) esp_timer_stop(servoTimer);
    esp_timer_delete(servoTimer);
    servoTimer = nullptr;
  }
  servoTimerRunning = false;
  servoDriverOk = false;
#if EGG_DEVKIT
  gatePwmPaused = false;
#endif
  servoDriverInit();
}

void servoReattach() {
  if (!servoDriverOk) {
    servoDriverInit();
    return;
  }
  for (int i = 0; i < 4; i++) {
    pinMode(servoPins[i], OUTPUT);
    servoApply(i);
  }
}

void entranceForceDown(const char* why) {
#if EGG_DEVKIT
  // If main OPEN stroke owns the pin, only latch ï¿½ open loop finishes to MIDDLE.
  if (entranceStrokeActive || entranceDownBusy) {
    entranceDownReq = true;
    Serial.println(why);
    return;
  }
  entranceDownBusy = true;
  entranceDownReq = true;
  entranceDoDownStroke();
  entranceDownBusy = false;
#else
  int slot = servoSlot(ENTRANCE_PIN);
  servoTargetUs[slot] = ENTRANCE_HOLD_US;
  servoKickDrive();
  entranceOpen = false;
#endif
  entranceAt = millis();
  Serial.println(why);
}

void serviceEntrance() {
  if (!servoDriverOk) return;

#if EGG_DEVKIT && WEIGH_PAD_FIRST
  // Hard-busy: egg on pad / weighing / FSM settle ï¿½ never shake CELL then.
  // Also pause on live grams =15 g (DETECT used to leave cellFsmBusy=false so
  // ENTRANCE stroked every 8s ? EMI ? never locked RESULT).
  if (eggSession || padArrivalSeen || weightShown
#if USE_CELL_FSM
      || cellFsmBusy
#endif
#if SIMPLE_CELL_UI
      || scaleUiPhase >= 2
#endif
      || scaleG >= 15.0f || liveG >= 15.0f
  ) {
    entranceAt = millis();  // pause idle timer while CELL busy ï¿½ no EMI on HX711
    return;
  }
  // Sticky flags after a weigh used to freeze P13 forever even with an empty
  // pad (~0 g). If the pad clearly looks idle, clear them and allow ENTRANCE.
  const bool padClearlyIdle = (scaleG < 8.0f);
  if (!padClearlyIdle && (needForceRezero || announceEggRemoved || !sawEmptySinceWeigh)) {
    entranceAt = millis();
    return;
  }
  if (padClearlyIdle) {
    if (!sawEmptySinceWeigh) sawEmptySinceWeigh = true;
    if (needForceRezero) needForceRezero = false;
    if (announceEggRemoved) announceEggRemoved = false;
  }
#endif

  // Force MIDDLE if still flagged open after stroke (safety).
  if (entranceDownReq && !entranceStrokeActive && !entranceDownBusy) {
    entranceForceDown("ENTRANCE AUTO-DOWN ï¿½ return MIDDLE");
    return;
  }

  // Was OPEN forever (MAX=0) ? continuous HX711 EMI, no egg class.
  if (entranceOpen && !entranceMovingUp && !entranceStrokeActive && ENTRANCE_OPEN_MAX_MS > 0 && entranceOpenedAt > 0 && millis() - entranceOpenedAt >= ENTRANCE_OPEN_MAX_MS) {
    Serial.println("ENTRANCE auto-DOWN ï¿½ open timeout (protect CELL)");
    entranceForceDown("ENTRANCE open timeout ? MIDDLE");
    return;
  }

  if (entranceOpen || entranceMovingUp || entranceStrokeActive) return;

  // Do not feed the next egg while SORT diverter / PUSH still finishing.
  if (sortCycleBusy || pushArmed || pushReturn) {
    entranceAt = millis();  // hold timer until sort cycle frees
    return;
  }

  // entranceAt==0 ? first stroke soon (not a full EVERY lockout).
  if (entranceAt == 0) {
    entranceAt = millis() - ENTRANCE_EVERY_MS + ENTRANCE_BOOT_DELAY_MS;
  }
  if (millis() - entranceAt >= ENTRANCE_EVERY_MS) {
#if EGG_DEVKIT
    entranceServoWrite(ENTRANCE_OPEN_US);  // RIGHT 40ï¿½ ? auto MIDDLE (9g)
    entranceOpenedAt = millis();
    entranceAt = millis();
    Serial.println("ENTRANCE stroke ï¿½ full OPEN then auto MIDDLE (9g)");
#else
    int slot = servoSlot(ENTRANCE_PIN);
    servoTargetUs[slot] = ENTRANCE_OPEN_US;
    servoKickDrive();
    entranceOpen = true;
#endif
  }
}

#if EGG_DEVKIT
// Dedicated P25 micro 9g pulses (shared 50Hz timer went silent between stroke→home = glitch).
static void pushPulsePos(int us, int frames) {
  if (us < MICRO_MIN_US) us = MICRO_MIN_US;
  if (us > MICRO_MAX_US) us = MICRO_MAX_US;
  if (frames < 1) frames = 1;
  if (frames > 80) frames = 80;
  ledcDetach(SERVO_SIZE_PIN);
  pinMode(SERVO_SIZE_PIN, OUTPUT);
  for (int i = 0; i < frames; i++) {
    digitalWrite(SERVO_SIZE_PIN, HIGH);
    delayMicroseconds(us);
    digitalWrite(SERVO_SIZE_PIN, LOW);
    if (us < 20000) delayMicroseconds(20000 - us);
    else delayMicroseconds(100);
    if ((i & 3) == 3) yield();
  }
  digitalWrite(SERVO_SIZE_PIN, LOW);
}

// When PUSH starts: 45° → 180° → back to 45° (no step ramp).
static void pushDoStrokeAndHome() {
  if (pushStrokeActive) return;
  pushStrokeActive = true;
  claimServoGpio(SERVO_SIZE_PIN);
  int slot = servoSlot(SERVO_SIZE_PIN);

  int toUs = PUSH_STROKE_US;
  if (toUs < MICRO_MIN_US) toUs = MICRO_MIN_US;
  if (toUs > MICRO_MAX_US) toUs = MICRO_MAX_US;
  int outFrames = PUSH_OUT_FRAMES;
  if (outFrames < 12) outFrames = 12;
  int homeFrames = PUSH_HOME_FRAMES;
  if (homeFrames < 12) homeFrames = 12;

#if !SERIAL_WEIGHT_ONLY
  Serial.printf("PUSH P25 [9g] — %d°→%d° (us %d→%d), then back to %d°\n",
                PUSH_HOME_DEG, PUSH_END_DEG, PUSH_HOME_US, toUs, PUSH_HOME_DEG);
#endif

  // 0) Guarantee start / rest at 45° before pushing.
  if (slot >= 0) servoTargetUs[slot] = PUSH_HOME_US;
  pushPulsePos(PUSH_HOME_US, 12);

  // 1) Swing from 45° to 180° (full throw).
  if (slot >= 0) servoTargetUs[slot] = toUs;
  pushPulsePos(toUs, outFrames);

  // 2) Return to 45° rest.
  if (slot >= 0) servoTargetUs[slot] = PUSH_HOME_US;
  pushPulsePos(PUSH_HOME_US, homeFrames);
  pushPulsePos(PUSH_HOME_US, 8);  // settle on 45°
#if !SERIAL_WEIGHT_ONLY
  Serial.println("PUSH P25 ï¿½ back to 45ï¿½ done");
#endif
#if EGG_DEVKIT
  latchSckLow();
#endif
  pushStrokeActive = false;
}
#endif

static void pushFinishCleanup() {
  // SORT stays on the aimed lane until the next weigh moves it again.
  delay(SORT_PASS_MS);
  sortCycleBusy = false;
  sortCycleStartedAt = 0;
#if !SERIAL_WEIGHT_ONLY
  Serial.println("SORT P26 hold lane ï¿½ next weigh will re-aim");
#endif
#if EGG_DEVKIT
  // Leftover PUSH from a previous egg must not abort a new Clean?GATE weigh.
  if (weighArmedClean && !weightShown && !eggResultPrinted) {
#if !SERIAL_WEIGHT_ONLY
    Serial.println("PUSH P25 home (previous) ï¿½ pad still armed for this egg");
#endif
    needPostGateTare = true;
  } else if (announceEggRemoved || weightShown || eggResultPrinted) {
    // Clean egg fully done (weigh + SORT + PUSH) ï¿½ next grade after FOV clear / re-arm.
    gateCycleBusy = false;
    gateCycleNeedsPush = false;
    gateCycleStartedMs = 0;
    lastSwungWantSide = 0;
    gateCamClearSince = true;
    gateHoldUntil = 0;
    gateDecisionPulsed = 0;
    eggLatched = false;
    weightShown = false;
    announceEggRemoved = false;
    eggResultPrinted = false;
    eggSession = false;
    eggSessionAt = 0;
    postedEgg = false;
    sizeDone = false;
    liveG = 0;
    scaleG = 0;
    lastStableG = 0;
    awaitNextEgg = true;
    mustSeeEmpty = true;
    idleShownOk = true;
    sessionDone = false;
    padArrivalSeen = false;
    padArrivalAt = 0;
    padArrivalHits = 0;
    padEmptyHits = 0;
    clearSinceAt = 0;
    needForceRezero = true;
    forceRezeroAfter = millis() + 1200UL;
    needPostGateTare = false;
    sawEmptySinceWeigh = false;
    padEmptyLatched = false;
    nextEggArmAfter = millis() + 1500UL;
    weighCooldownUntil = millis() + 600UL;
    entranceAt = millis() - ENTRANCE_EVERY_MS + ENTRANCE_BOOT_DELAY_MS;
#if SIMPLE_CELL_UI
    if (scaleUiPhase == 3) scaleUiPhase = 1;
#endif
#if !SERIAL_WEIGHT_ONLY
    Serial.println();
    Serial.println("========== EGG REMOVED ==========");
    Serial.println("Ready ï¿½ wait EMPTY, then put next egg");
    Serial.println("================================");
#endif
  }
#endif
}

void servicePush() {
  // Watchdog: never leave ENTRANCE blocked forever on a stuck SORT/PUSH cycle.
  if (sortCycleBusy && sortCycleStartedAt != 0 && (long)(millis() - sortCycleStartedAt) >= (long)SORT_CYCLE_MAX_MS) {
    pushArmed = false;
    pushReturn = false;
#if EGG_DEVKIT
    if (!pushStrokeActive) {
      pushPulsePos(PUSH_HOME_US, 20);
    }
#else
    servoHold(SERVO_SIZE_PIN, PUSH_HOME_US, 400);
#endif
    servoHold(SERVO_REJECT_PIN, SORT_HOME_US, 500);
    sortCycleBusy = false;
    sortCycleStartedAt = 0;
#if EGG_DEVKIT
    gateCycleBusy = false;
    gateCycleNeedsPush = false;
#endif
#if !SERIAL_WEIGHT_ONLY
    Serial.println("SORT/PUSH watchdog ï¿½ forced HOME");
#endif
  }

  // Legacy async return path (should be rare after atomic stroke).
  if (pushReturn && !pushArmed && millis() >= pushDueAt) {
    pushReturn = false;
#if EGG_DEVKIT
    if (!pushStrokeActive) {
      int slot = servoSlot(SERVO_SIZE_PIN);
      if (slot >= 0) servoTargetUs[slot] = PUSH_HOME_US;
      pushPulsePos(PUSH_HOME_US, (int)(SERVO_DOWN_MS / 20UL) + 12);
    }
#else
    servoHold(SERVO_SIZE_PIN, PUSH_HOME_US, SERVO_DOWN_MS);
#endif
#if !SERIAL_WEIGHT_ONLY
    Serial.println("PUSH P25 ? MIDDLE");
#endif
    pushFinishCleanup();
    return;
  }

  if (!pushArmed || pushStrokeActive || millis() < pushDueAt) return;
  pushArmed = false;
  pushReturn = false;
#if EGG_DEVKIT
  // Full swing ? back to MIDDLE.
  pushDoStrokeAndHome();
#else
  servoHold(SERVO_SIZE_PIN, PUSH_STROKE_US, SERVO_UP_MS);
  servoHold(SERVO_SIZE_PIN, PUSH_STROKE_US, (int)PUSH_OUT_HOLD_MS);
  servoHold(SERVO_SIZE_PIN, PUSH_HOME_US, SERVO_DOWN_MS);
#endif
  pushFinishCleanup();
}

void servoWriteUs(int pin, int us) {
  // GATE / QUALITY = MG995/MG996R (500–2500). ENTRANCE / PUSH = micro 9g (500–2400).
  int usMin = 500;
  int usMax = 2500;
  if (pin == SERVO_CAM_PIN
#if EGG_DEVKIT
      || pin == SERVO_QUALITY_PIN
#endif
  ) {
    usMin = MG995_MIN_US;
    usMax = MG995_MAX_US;
  } else if (pin == ENTRANCE_PIN || pin == SERVO_SIZE_PIN) {
    usMin = MICRO_MIN_US;
    usMax = MICRO_MAX_US;
  }
  if (us < usMin) us = usMin;
  if (us > usMax) us = usMax;
  int slot = servoSlot(pin);
  if (slot < 0) return;
  if (!servoDriverOk) servoDriverInit();
  if (us < usMin) us = usMin;
  if (us > usMax) us = usMax;
#if EGG_DEVKIT
  if (pin == ENTRANCE_PIN) {
    entranceServoWrite(us);
    return;
  }
  if (pin == SERVO_CAM_PIN) {
    gateServoWrite(us);
    return;
  }
#endif
  // Skip re-kick if already at this angle â€” avoids chatter from repeated writes.
  if (servoTargetUs[slot] == us && servoTimerRunning && (long)(millis() - servoDriveUntil) < 0) {
    return;
  }
  servoTargetUs[slot] = us;
  servoApply(slot);
  servoKickDrive();
}

void camServoWrite(int us) {
#if EGG_DEVKIT
  // MUST drive gatePwmUs ï¿½ serviceHornPwm() owns P14 every 20ms.
  // Calling servoWriteUs alone was OK only if it redirected; keep explicit.
  gateServoWrite(us);
#else
  servoWriteUs(SERVO_CAM_PIN, us);
#endif
  camPwmLive = servoDriverOk;
}

#if EGG_DEVKIT
// Crack/Dirty Y on P27 (MG996R): dedicated LEDC bursts with full 500–2500µs range.
void qualityServoWrite(int us) {
  if (us < MG995_MIN_US) us = MG995_MIN_US;
  if (us > MG995_MAX_US) us = MG995_MAX_US;
  qualityPwmUs = us;
  qualityPwmActive = true;
  const bool toSide = (us != QUALITY_CENTER_US);
  qualityPulsePos(us, 50);
  if (toSide) qualityPulsePos(us, 15);
  // Start the 5s hold timer AFTER the move burst finishes so the servo stays a full 5 seconds.
  if (toSide) {
    qualityPwmUntil = millis() + QUALITY_SIDE_MS + 2000UL;
    qualityReturnAt = millis() + QUALITY_SIDE_MS;
    Serial.printf("QUALITY P27 [MG996R] -> ~%ddeg (%dus) hold %lums then AUTO MIDDLE\n",
                  QUALITY_SIDE_DEG, us, (unsigned long)QUALITY_SIDE_MS);
  } else {
    qualityReturnAt = 0;
    qualityPwmUntil = millis() + 2000UL;
    Serial.println("QUALITY P27 -> MIDDLE [MG996R]");
  }
}

// Single QUALITY P27 bench test: 0° MIDDLE -> RIGHT Crack (+15°) -> MIDDLE -> LEFT Dirty (-15°) -> MIDDLE.
static void qualityTestSwing() {
  if (!servoDriverOk) servoDriverInit();
  Serial.printf("TEST QUALITY P27: 0deg MID(%d) -> RIGHT CRACK +%ddeg(%d) -> MID -> LEFT DIRTY -%ddeg(%d) -> MID\n",
                QUALITY_CENTER_US, QUALITY_SIDE_DEG, QUALITY_CRACK_US,
                QUALITY_SIDE_DEG, QUALITY_DIRTY_US);
  // 1) Start centered at 0°
  qualityPwmUs = QUALITY_CENTER_US;
  qualityPwmActive = true;
  qualityReturnAt = 0;
  qualityPulsePos(QUALITY_CENTER_US, 35);
  delay(250);

  // 2) Swing RIGHT = CRACK (+15°)
  Serial.printf("  QUALITY P27 -> RIGHT CRACK (+%ddeg, %dus)\n", QUALITY_SIDE_DEG, QUALITY_CRACK_US);
  qualityPwmUs = QUALITY_CRACK_US;
  qualityPulsePos(QUALITY_CRACK_US, 45);
  delay(700);

  // 3) Return to MIDDLE (0°)
  Serial.println("  QUALITY P27 -> MIDDLE (0deg)");
  qualityPwmUs = QUALITY_CENTER_US;
  qualityPulsePos(QUALITY_CENTER_US, 40);
  delay(400);

  // 4) Swing LEFT = DIRTY (-15°)
  Serial.printf("  QUALITY P27 -> LEFT DIRTY (-%ddeg, %dus)\n", QUALITY_SIDE_DEG, QUALITY_DIRTY_US);
  qualityPwmUs = QUALITY_DIRTY_US;
  qualityPulsePos(QUALITY_DIRTY_US, 45);
  delay(700);

  // 5) Always finish firmly back at MIDDLE (0°)
  qualityPwmUs = QUALITY_CENTER_US;
  qualityReturnAt = 0;
  qualityPwmUntil = millis() + 2000UL;
  qualityPulsePos(QUALITY_CENTER_US, 50);
  qualityPulsePos(QUALITY_CENTER_US, 15);
  Serial.println("  QUALITY P27 -> MIDDLE (0deg) DONE");
}

// Arm GATE (MG995/MG996) + QUALITY (MG996R): GATE via LEDC; QUALITY dedicated MG996R burst.
static void gateAndQualityTogether(int gateUs, int qualityUs) {
  if (gateUs < MG995_MIN_US) gateUs = MG995_MIN_US;
  if (gateUs > MG995_MAX_US) gateUs = MG995_MAX_US;
  if (qualityUs < MG995_MIN_US) qualityUs = MG995_MIN_US;
  if (qualityUs > MG995_MAX_US) qualityUs = MG995_MAX_US;
  if (!servoDriverOk) servoDriverInit();
  int gslot = servoSlot(SERVO_CAM_PIN);
  if (gslot >= 0) servoTargetUs[gslot] = gateUs;
  gateTargetUs = gateUs;
  gatePwmUs = gateUs;
  // Drive GATE immediately via hardware LEDC so it swings in sync with QUALITY (not 1.4s late).
  microLedcWrite(SERVO_CAM_PIN, gateUs);
  qualityPwmUs = qualityUs;
  qualityPwmActive = true;
  qualityPulsePos(qualityUs, 50);
  if (qualityUs != QUALITY_CENTER_US) {
    qualityPulsePos(qualityUs, 20);
    // Start full 5s hold timer AFTER reaching Crack/Dirty angle.
    qualityPwmUntil = millis() + QUALITY_SIDE_MS + 2000UL;
    qualityReturnAt = millis() + QUALITY_SIDE_MS;
  } else {
    qualityReturnAt = 0;
    qualityPwmUntil = millis() + 1500UL;
  }
  Serial.printf("GATE+QUALITY  G?%d @%d%%  Q=%d [9g]\n",
                gateUs, GATE_SPEED_PCT, qualityUs);
}
#endif

void servoHold(int pin, int us, int holdMs) {
  servoWriteUs(pin, us);
  if (pin == SERVO_CAM_PIN) camPwmLive = servoDriverOk;
  // Keep bit-bang pulses alive for the whole hold (was stopping at SERVO_DRIVE_MS).
  if (holdMs > 0 && pin != ENTRANCE_PIN) {
    servoDriveUntil = millis() + (unsigned long)holdMs + 50UL;
    servoKickDrive();
  }
  if (holdMs > 0) delay(holdMs);
}

void servoSet(int pin, int us) {
  servoHold(pin, us, 800);
}

void servoSweep(int pin, int pushUs, int homeUs) {
  Serial.printf("SERVO pin=%d UP %d â†’ DOWN %d\n", pin, pushUs, homeUs);
  servoHold(pin, pushUs, SERVO_UP_MS);
  servoHold(pin, homeUs, SERVO_DOWN_MS);
  holdSckLow();
}

void servoStop() {
  if (gateAngle == 0) return;
  Serial.println("GATE back to middle (P14)");
  camServoWrite(GATE_CENTER_US);
  gateAngle = 0;
  gateLatchedSide = 0;
  camGateDown = true;
  laneOpen = false;
  holdSckLow();
}

void servoPass() {
  // Clean = full LEFT; live path holds until egg leaves camera (heartbeat).
  if (!servoDriverOk) servoDriverInit();
  camServoWrite(GATE_LEFT_US);
  Serial.println("CLEAN â€” GATE P14 full LEFT");
  gateAngle = -1;
  gateLatchedSide = -1;
  camGateDown = false;
  laneOpen = false;
#if EGG_DEVKIT
  gateReturnAt = millis() + GATE_MAX_HOLD_MS;
  gateHoldUntil = gateReturnAt;
  gateDecisionPulsed = -1;
#endif
  holdSckLow();
}

void servoReject() {
  // Crack/Dirty = full RIGHT; live path holds until egg leaves camera (heartbeat).
  if (!servoDriverOk) servoDriverInit();
  camServoWrite(GATE_RIGHT_US);
  Serial.println("CRACK/DIRTY â€” GATE P14 full RIGHT");
  gateAngle = 1;
  gateLatchedSide = 1;
  camGateDown = false;
  rejectArmDown = false;
#if EGG_DEVKIT
  gateReturnAt = millis() + GATE_MAX_HOLD_MS;
  gateHoldUntil = gateReturnAt;
  gateDecisionPulsed = 1;
#endif
  holdSckLow();
}

#if EGG_DEVKIT
void serviceGate() {
  // Safety only ï¿½ return GATE + QUALITY middle after hold. Do NOT clear
  // gateDecisionPulsed: farm sticky clean would re-fire LEFT every 12s.
  if (gateReturnAt == 0) return;
  if ((long)(millis() - gateReturnAt) < 0) return;
#if USE_CELL_FSM
  // Do not swing GATE during SETTLE/SAMPLE ï¿½ shakes pad ? wrong grams.
  if (cellFsmState == 2 || cellFsmState == 3) {
    gateReturnAt = millis() + 400UL;
    return;
  }
#endif
  gateReturnAt = 0;
  if (gateAngle == 0 && gateLatchedSide == 0) return;
  camServoWrite(GATE_CENTER_US);
  qualityServoWrite(QUALITY_CENTER_US);
  gateAngle = 0;
  gateLatchedSide = 0;
  camGateDown = true;
  laneOpen = false;
  Serial.println("GATE+QUALITY middle ï¿½ hold timeout (decision latched)");
  holdSckLow();
}
#endif

#if ARDUINO_LOCAL
// After weight: keep GATE in middle. Camera/farm moves it clean (right) or crack (left).
void localGateAfterWeight() {
  if (!servoDriverOk) servoDriverInit();
  Serial.println("GATE P14 middle â€” camera decides clean/crack");
  servoWriteUs(SERVO_CAM_PIN, GATE_CENTER_US);
  gateAngle = 0;
  gateLatchedSide = 0;
  camGateDown = true;
  laneOpen = false;
  gateHoldUntil = 0;
  holdSckLow();
}
#endif

#if EGG_DEVKIT
// Park every station horn at MIDDLE (1500 ï¿½s family).
// Type: mid | home | park | middle
void parkAllServosMiddle() {
  Serial.println();
  Serial.println("========== PARK ALL ? MIDDLE ==========");
  if (!servoDriverOk) servoDriverInit();
  pushArmed = false;
  pushReturn = false;
  sortCycleBusy = false;
  camGateDown = true;
  gateAngle = 0;
  gateLatchedSide = 0;

  // ENTRANCE P13 middle
  entranceServoWrite(ENTRANCE_STOP_US);
  entranceOpen = false;
  entranceAt = millis();

  // GATE P14 middle
  camServoWrite(GATE_CENTER_US);

  // PUSH P25 middle
  servoHold(SERVO_SIZE_PIN, PUSH_HOME_US, 500);

  // SORT P26 middle
  servoHold(SERVO_REJECT_PIN, SORT_MID_US, 500);

  // QUALITY P27 middle
  qualityServoWrite(QUALITY_CENTER_US);

  holdSckLow();
  Serial.println("ENTRANCE / GATE / PUSH / SORT / QUALITY ? MIDDLE");
  Serial.println("==============================================");
}

// Move every station horn once ï¿½ watch Serial + each arm.
// Type in Serial Monitor: all | servos | horn | testservos
void testAllServos() {
  Serial.println();
  Serial.println("========== ALL SERVO TEST ==========");
  Serial.println("Watch each horn. No move = wrong S pin / no 5V servo power.");
  Serial.println("Order: ENTRANCE ? GATE ? PUSH ? SORT ? QUALITY");
  Serial.println("====================================");
  if (!servoDriverOk) servoDriverInit();
  rejectedEgg = false;
  sizeDone = false;
  camGateDown = false;
  pushArmed = false;
  pushReturn = false;

  // 1) ENTRANCE P13 ï¿½ RIGHT ~30ï¿½ then MIDDLE
  Serial.println();
  Serial.println("[1/5] ENTRANCE P13 ï¿½ RIGHT 30ï¿½ then MIDDLE");
  entranceServoWrite(ENTRANCE_OPEN_US);  // does RIGHT ? MIDDLE itself
  entranceOpen = false;
  entranceAt = millis();
  delay(300);
  Serial.println("      ENTRANCE done ï¿½ did P13 go right ~30ï¿½ then middle?");

  // 2) GATE P14 ï¿½ middle ? Clean LEFT ? Crack RIGHT ? middle
  Serial.println();
  Serial.println("[2/5] GATE P14 ï¿½ middle ? LEFT(Clean) ? RIGHT(Crack) ? middle");
  camServoWrite(GATE_CENTER_US);
  gateAngle = 0;
  delay(700);
  camServoWrite(GATE_LEFT_US);
  delay(900);
  camServoWrite(GATE_RIGHT_US);
  delay(900);
  camServoWrite(GATE_CENTER_US);
  gateAngle = 0;
  gateLatchedSide = 0;
  delay(500);
  Serial.println("      GATE done ï¿½ did P14 swing left+right?");

  // 3) PUSH P25 ï¿½ slow to limit, snap MIDDLE
  Serial.println();
  Serial.println("[3/5] PUSH P25 ï¿½ jump (no steps) ? instant MIDDLE");
  pushDoStrokeAndHome();
  Serial.println("      PUSH done ï¿½ slow out, snap home?");

  // 4) SORT P26 ï¿½ HOME ? SMALL(L) ? MED ? LARGE ? JUMBO(R) ? HOME
  Serial.println();
  Serial.println("[4/5] SORT P26 ï¿½ HOME ? SMALL(LEFT) ? MED ? LARGE ? JUMBO(RIGHT) ? HOME");
  servoHold(SERVO_REJECT_PIN, SORT_HOME_US, 600);
  servoHold(SERVO_REJECT_PIN, SORT_SMALL_US, 700);
  servoHold(SERVO_REJECT_PIN, SORT_MEDIUM_US, 700);
  servoHold(SERVO_REJECT_PIN, SORT_LARGE_US, 700);
  servoHold(SERVO_REJECT_PIN, SORT_JUMBO_US, 700);
  servoHold(SERVO_REJECT_PIN, SORT_HOME_US, 700);
  Serial.println("      SORT done ï¿½ bins L?R SMALL/MEDIUM/LARGE/JUMBO; park HOME");

  // 5) QUALITY P27 ï¿½ Crack RIGHT ? Dirty LEFT ? middle
  Serial.println();
  Serial.println("[5/5] QUALITY P27 ï¿½ Crack RIGHT ? Dirty LEFT ? MIDDLE");
  qualityServoWrite(QUALITY_CRACK_US);
  delay(1500);
  qualityServoWrite(QUALITY_DIRTY_US);
  delay(1500);
  qualityServoWrite(QUALITY_CENTER_US);
  delay(800);
  Serial.println("      QUALITY done ï¿½ did P27 move ï¿½35ï¿½?");

  // Park everything quiet at MIDDLE
  parkAllServosMiddle();

  Serial.println();
  Serial.println("========== ALL SERVO TEST DONE ==========");
  Serial.println("PASS = each horn moved. All parked MIDDLE after test.");
  Serial.println("Single: entrance | gate | push | sort | qcrack | mid");
  Serial.println("=========================================");
}

// Sample empty pad: PASS if quiet enough to see a ~50g egg (dï¿½200 @ factor 4).
int hxStabilityCheck(const char* tag) {
  long buf[24];
  int n = 0;
  holdSckLow();
  delay(30);
  for (int i = 0; i < 40 && n < 20; i++) {
    long a = 0;
    if (readAdc(&a) && hxRawOk(a) && !hxStuck(a)) buf[n++] = a;
    delay(15);
  }
  if (n < 8) {
    Serial.printf("HX711 HEALTH [%s]: FAIL ï¿½ few samples (%d)\n", tag, n);
    return 0;
  }
  for (int i = 0; i < n; i++) {
    for (int j = i + 1; j < n; j++) {
      if (buf[j] < buf[i]) {
        long t = buf[i];
        buf[i] = buf[j];
        buf[j] = t;
      }
    }
  }
  long mid = buf[n / 2];
  long span = buf[n - 1] - buf[0];
  if (span < 0) span = -span;
  long q1 = buf[n / 4];
  long q3 = buf[(n * 3) / 4];
  long iqr = q3 - q1;
  if (iqr < 0) iqr = -iqr;
  long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
  long d = mid - zero;
  if (d < 0) d = -d;
  // Prefer IQR (stability). |d| alone can FAIL after a mode-hop with stale zero.
  int grade = 2;
  if (iqr > 800 || span > 5000) grade = 0;
  else if (iqr > 200 || span > 1200) grade = 1;
  else if (d > 800) grade = 1;  // offset hop ï¿½ WARN, not FAIL if iqr quiet
  // Boot tare already proved wiring (iqr=28 in your log)
  if (lastTareSpan > 0 && lastTareSpan <= 80 && iqr <= 400) {
    if (grade == 0) grade = 1;
    if (iqr <= 120 && span <= 1500) grade = 2;
  }
  const char* word = (grade == 2) ? "PASS" : (grade == 1) ? "WARN"
                                                          : "FAIL";
#if !SIMPLE_CELL_UI
  Serial.println();
  Serial.printf("========== HX711 HEALTH [%s] ==========\n", tag);
  Serial.printf("%s  samples=%d  iqr=%ld  span=%ld  |d|=%ld  tareSpan=%ld  factor=%.2f\n",
                word, n, iqr, span, d, lastTareSpan, scaleFactorNow());
  if (grade == 2) {
    Serial.println("Cell OK ï¿½ empty is quiet; egg ~50g should show ~d 150ï¿½300");
  } else if (grade == 1) {
    Serial.println("Mostly OK ï¿½ if d jumps ~30k after ENTRANCE, firmware will re-zero hop");
  } else {
    Serial.println("NOT stable enough to weigh:");
    Serial.println("  1) DT=32 SCK=33 VCC=3.3V GND solid (short wires)");
    Serial.println("  2) Wood only on weighing end ï¿½ no bind/rub");
    Serial.println("  3) LM2596 5V servos separate from HX711 3V3");
    Serial.println("  4) Keep pad empty & still during this check");
  }
  Serial.println("========================================");
#else
  (void)word;
  (void)tag;
#endif
  return grade;
}

// Boot: quiet park only. Available online (ARDUINO_LOCAL=0) and local.
bool bootComponentCheck(bool hxOk) {
#if !SIMPLE_CELL_UI
  Serial.println();
  Serial.println("========== STATION PARK ==========");
#endif
  bool ok = true;

  if (!servoDriverOk) {
#if !SIMPLE_CELL_UI
    Serial.println("[FAIL] SERVO driver");
#endif
    ok = false;
  } else {
#if !SIMPLE_CELL_UI
    Serial.println("[OK]   SERVO driver ï¿½ quiet park (no horn test dance)");
#endif
  }

  // Quiet rest only ï¿½ NO GPIO blink / FULL LEFT-RIGHT / all-servo tests.
  servoWriteUs(SERVO_SIZE_PIN, PUSH_HOME_US);
  servoWriteUs(SERVO_REJECT_PIN, SORT_MID_US);
  servoWriteUs(SERVO_CAM_PIN, GATE_CENTER_US);
  digitalWrite(ENTRANCE_PIN, LOW);
  entranceOpen = false;
  entranceAt = millis() - ENTRANCE_EVERY_MS + ENTRANCE_BOOT_DELAY_MS;

  gateAngle = 0;
  gateLatchedSide = 0;
  camGateDown = true;
  pushArmed = false;
  pushReturn = false;
  sortCycleBusy = false;
  sizeDone = false;

#if !SIMPLE_CELL_UI
  if (hxOk) {
    Serial.printf("[OK]   HX711 idle=%ld factor=%.2f\n", idleAdc, factor);
  } else {
    Serial.println("[..]   HX711 ï¿½ tare after this check");
  }

  Serial.println("When eggs run:");
  Serial.println("  P13 ENTRANCE: timed RIGHT then auto MIDDLE (no IR)");
  Serial.println("  P14 GATE: Clean=LEFT Crack/Dirty=RIGHT no-egg=MIDDLE");
  Serial.println("  HX711 weigh -> P26 SORT 1S/2M/3L/4J -> P25 PUSH");
  Serial.println("=================================");
#else
  (void)hxOk;
#endif
  return ok;
}
#endif

void rejectSweep(bool force) {
  if (!force && liveG < EGG_G) {
#if !SERIAL_WEIGHT_ONLY
    Serial.println("REJECT skipped â€” no egg");
#endif
    return;
  }
  servoReject();
}

int sizeUsOf(const String& cls) {
  String c = cls;
  c.toLowerCase();
  c.replace(" ", "");
  if (c == "pewee" || c == "peewee" || c == "small") return SORT_SMALL_US;
  if (c == "medium") return SORT_MEDIUM_US;
  if (c == "large" || c == "extralarge" || c == "xl") return SORT_LARGE_US;
  return SORT_JUMBO_US;
}

void sizeSweep(const String& cls, bool force) {
  if (!force && rejectedEgg) return;
  if (!force && sizeDone) return;
  // After a printed result, always sort â€” do not require liveG >= EGG_G (soft cell).
  if (!force && !eggResultPrinted && liveG < EGG_G && lastStableG < EGG_G) {
    return;
  }
  String use = cls.length() ? cls : pendingSize;
  if (!use.length()) use = "medium";
  int us = sizeUsOf(use);
  // Output lanes after weigh: 1 SMALL | 2 MEDIUM | 3 LARGE | 4 JUMBO
  int lane = 4;
  const char* name = "JUMBO";
  if (use.equalsIgnoreCase("pewee") || use.equalsIgnoreCase("peewee") || use.equalsIgnoreCase("small")) {
    lane = 1;
    name = use.equalsIgnoreCase("small") ? "SMALL" : "PEWEE";
  } else if (use.equalsIgnoreCase("medium")) {
    lane = 2;
    name = "MEDIUM";
  } else if (use.equalsIgnoreCase("large") || use.equalsIgnoreCase("extralarge") || use.equalsIgnoreCase("xl")) {
    lane = 3;
    name = use.equalsIgnoreCase("large") ? "LARGE" : "EXTRA LARGE";
  }
  pendingSize = use;
  // 1) Aim SORT diverter at the matching TOP bin (L?R: S M L J), then hold once.
  sortCycleBusy = true;
  sortCycleStartedAt = millis();
  servoHold(SERVO_REJECT_PIN, us, (int)SORT_AIM_HOLD_MS);
#if !SERIAL_WEIGHT_ONLY
  Serial.printf(
    "SORT P26 ? lane %d %s  us=%d  (bins L?R: SMALL/MEDIUM/LARGE/JUMBO)\n",
    lane, name, us);
#endif
  // 2) Short extra settle, then PUSH (was aim 1s + settle 1.2s = double wait).
  pushReturn = false;
  pushArmed = true;
  pushDueAt = millis() + SORT_SETTLE_MS;
  sizeDone = true;
  ignoreEmptyUntil = millis() + SORT_AIM_HOLD_MS + SORT_SETTLE_MS + 400;
  holdSckLow();
}

bool gramsStable() {
  if (eggHits < 2) return false;
  if (liveG < EGG_G) return false;
  if (lastStableG < EGG_G) return false;
  if (!eggStill()) return false;  // moving egg = not a result yet
  float dd = liveG - lastStableG;
  if (dd < 0) dd = -dd;
  if (dd > 8.0f) return false;
  return (millis() - stableAt) >= 150;
}

int farmAsk() {
#if ARDUINO_LOCAL
  return -2;
#else
  if (WiFi.status() != WL_CONNECTED || strlen(FARM_BACKEND_URL) == 0) return -2;
  if (!takeHttpOut(40)) return -2;
  HTTPClient http;
  http.setReuse(false);
  http.setConnectTimeout(250);
  http.setTimeout(350);
  http.begin(urlInspect);
  farmHeaders(http);
  int c = http.POST("{}");
  int d = -2;
  if (c == 200) {
    String b = http.getString();
#if !SERIAL_WEIGHT_ONLY
    Serial.printf("Inspect POST 200 %s\n", b.c_str());
#endif
    d = readInspectBody(b);
  } else {
#if !SERIAL_WEIGHT_ONLY
    Serial.printf("Inspect POST %d\n", c);
#endif
    if (c >= 400) d = -3;
    else if (c > 0 && c < 400) d = -1;
  }
  http.end();
  giveHttpOut();
  return d;
#endif
}

int farmDecide() {
#if ARDUINO_LOCAL
  return -1;
#else
  if (WiFi.status() != WL_CONNECTED || strlen(FARM_BACKEND_URL) == 0) return -1;
  if (!takeHttpOut(40)) return -1;
  HTTPClient http;
  http.setReuse(false);
  http.setConnectTimeout(250);
  http.setTimeout(350);
  http.begin(urlInspect);
  farmHeaders(http);
  int c = http.GET();
  int d = -1;
  if (c == 200) {
    String b = http.getString();
    d = readInspectBody(b);
#if !SERIAL_WEIGHT_ONLY
    if (d >= 0) Serial.printf("Inspect GET reject=%d\n", d);
#endif
  }
  http.end();
  giveHttpOut();
  return d;
#endif
}

void finishInspect(int d) {
  inspectedEgg = true;
  rejectedEgg = (d == 1);
  float g = lastStableG >= EGG_G ? lastStableG : liveG;
  if (!pendingSize.length()) pendingSize = sizeClassOf(g);
  if (d == 2) {
#if !SERIAL_WEIGHT_ONLY
    Serial.println("DIRTY â€” gate stays");
#endif
    inspect = I_DONE;
    return;
  }
  if (rejectedEgg) {
    stopBelt();
    rejectSweep(true);
  } else {
    servoPass();
  }
  inspect = I_DONE;
}

void beginInspect() {
  if (inspect != I_IDLE || inspectedEgg) return;
  if (!eggLatched && !irEgg) return;
  inspect = I_ASK;
  inspectPosted = false;
  inspectAt = millis();
  lastFrame = 0;
  lastDecide = 0;
  stopBelt();
  camGateDown = false;
  servoStop();
  float g = lastStableG >= EGG_G ? lastStableG : liveG;
  pendingSize = sizeClassOf(g);
#if !SERIAL_WEIGHT_ONLY
  Serial.println("EGG STOPPED center â€” camera check");
#endif
  if (g >= EGG_G) postWeight(g);
}

void runInspect() {
  if (inspect == I_IDLE) return;
  if (motorRun) stopBelt();
  if (inspect == I_ASK) {
    if (!inspectPosted) {
      // loop() no longer sleeps inside the scale read, so space the retries.
      if (millis() - lastAskAt < 300) return;
      lastAskAt = millis();
      int asked = farmAsk();
      if (asked >= 0) {
        inspectPosted = true;
        finishInspect(asked);
        return;
      }
      if (asked == -3) {
        static int postFails = 0;
        postFails++;
        if (postFails >= 6) {
          postFails = 0;
#if !SERIAL_WEIGHT_ONLY
          Serial.println("Inspect stopped â€” laptop error");
#endif
          inspect = I_IDLE;
          inspectPosted = false;
          eggLatched = false;
          liveG = 0;
          scaleG = 0;
          smoothG = 0;
          lastStableG = 0;
          eggHits = 0;
          return;
        }
      }
      inspectPosted = (asked != -2);
      if (!inspectPosted) return;
    }
    if (lastFrame == 0 || millis() - lastFrame >= 280) {
      lastFrame = millis();
      int pic = postFrame();
      if (pic >= 0) {
        finishInspect(pic);
        return;
      }
    }
    inspect = I_WAIT;
    return;
  }
  if (inspect == I_WAIT) {
    if (millis() - lastFrame >= 280) {
      lastFrame = millis();
      int pic = postFrame();
      if (pic >= 0) {
        finishInspect(pic);
        return;
      }
    }
    if (millis() - lastDecide < 150) return;
    lastDecide = millis();
    int d = farmDecide();
    if (d < 0) {
      if (millis() - inspectAt > 6500) {
        // Scale may have the egg while the camera never saw it ï¿½ keep gate, do not wipe weight.
#if !SERIAL_WEIGHT_ONLY
        Serial.println("Inspect timeout â€” no camera egg, gate stays");
#endif
        if (irEgg || liveG >= EGG_G) {
          inspectedEgg = true;
          inspect = I_DONE;
#if !SERIAL_WEIGHT_ONLY
          Serial.println("Egg still on station (scale) ï¿½ lift for next, or fix camera view");
#endif
        } else {
          inspectedEgg = false;
          inspect = I_IDLE;
          eggLatched = false;
        }
        return;
      }
      return;
    }
    finishInspect(d);
    return;
  }
  if (inspect == I_DONE) {
#if !SERIAL_WEIGHT_ONLY
    Serial.println("Inspect done â€” lift egg for next");
#endif
    inspect = I_IDLE;
  }
}

// Classic ESP32 GPIO32â€“39. SCK high longer than 60 us powers the HX711 down.
// DOUT then sits high and the word is mostly ones (-1, 4194303, 8388607,
// -4194305). A delay function can stall on flash while SCK is already high.
// This pulse only reads the CPU cycle counter, and the other core is stalled
// so Wi-Fi cannot stretch that wait.
extern "C" void spi_flash_disable_interrupts_caches_and_other_cpu(void);
extern "C" void spi_flash_enable_interrupts_caches_and_other_cpu(void);

static const uint32_t HX_OUT1_W1TS = 0x3FF44014;
static const uint32_t HX_OUT1_W1TC = 0x3FF44018;
static const uint32_t HX_EN1_W1TS = 0x3FF44030;
static const uint32_t HX_EN1_W1TC = 0x3FF44034;
static const uint32_t HX_IN1 = 0x3FF44040;

static void IRAM_ATTR __attribute__((noinline)) hxSpin(uint32_t cycles) {
  uint32_t start, now;
  __asm__ __volatile__("rsr %0, ccount"
                       : "=a"(start));
  do {
    __asm__ __volatile__("rsr %0, ccount"
                         : "=a"(now));
  } while ((now - start) < cycles);
}

static void IRAM_ATTR __attribute__((noinline)) hxWake() {
  const uint32_t sckBit = 1UL << (HX711_SCK - 32);
  *((volatile uint32_t*)HX_EN1_W1TS) = sckBit;
  *((volatile uint32_t*)HX_OUT1_W1TS) = sckBit;
  hxSpin(20000);
  *((volatile uint32_t*)HX_OUT1_W1TC) = sckBit;
  *((volatile uint32_t*)HX_OUT1_W1TC) = sckBit;  // ensure SCK stays LOW (powered on)
}

// 24 data bits, then the gain clocks. DOUT stays valid through the low time,
// so the bit is sampled after SCK falls. Cache and the other core are stopped
// for the burst so the high time cannot run past 60 us.
bool hxRadioOn = false;

static long IRAM_ATTR __attribute__((noinline)) hxShift24() {
  const uint32_t sckBit = 1UL << (HX711_SCK - 32);
  const uint32_t dtBit = 1UL << (HX711_DT - 32);
  volatile uint32_t* setSck = (volatile uint32_t*)HX_OUT1_W1TS;
  volatile uint32_t* clrSck = (volatile uint32_t*)HX_OUT1_W1TC;
  volatile uint32_t* in1 = (volatile uint32_t*)HX_IN1;
  int pulses = 25;
  if (hxGain == 32) pulses = 26;
  else if (hxGain == 64) pulses = 27;
  uint32_t value = 0;
  bool radio = hxRadioOn;
  if (radio) spi_flash_disable_interrupts_caches_and_other_cpu();
  else noInterrupts();
  *((volatile uint32_t*)HX_EN1_W1TS) = sckBit;
  *clrSck = sckBit;
  for (int i = 0; i < pulses; i++) {
    uint32_t start, now;
    *setSck = sckBit;
    __asm__ __volatile__("rsr %0, ccount"
                         : "=a"(start));
    do {
      __asm__ __volatile__("rsr %0, ccount"
                           : "=a"(now));
    } while ((now - start) < 1000);
    if (i < 24) {
      value <<= 1;
      if (*in1 & dtBit) value |= 1UL;
    }
    *clrSck = sckBit;
    __asm__ __volatile__("rsr %0, ccount"
                         : "=a"(start));
    do {
      __asm__ __volatile__("rsr %0, ccount"
                           : "=a"(now));
    } while ((now - start) < 1000);
  }
  if (radio) spi_flash_enable_interrupts_caches_and_other_cpu();
  else interrupts();
  if (value & 0x800000UL) value |= 0xFF000000UL;
  return (long)(int32_t)value;
}

bool hxStuck(long v);

bool hxReadOnce(long* out) {
  // HX711 @10SPS needs ~100ms between samples. 40ms caused endless pr=0.
  // Give the chip enough time ï¿½ short waits + constant wake made Serial look dead.
#if EGG_DEVKIT
  latchSckLow();
#endif
  if (!scale.is_ready() && !scale.wait_ready_timeout(180, 2)) return false;
  *out = hxShift24();
#if EGG_DEVKIT
  latchSckLow();
#endif
  return true;
}

bool hxBatchLive(long* s, int n) {
  long good[8];
  int g = 0;
  for (int i = 0; i < n && g < 8; i++) {
    if (hxStuck(s[i])) continue;
    good[g++] = s[i];
  }
  if (g < 4) return false;
  long lo = good[0], hi = good[0];
  for (int i = 1; i < g; i++) {
    if (good[i] < lo) lo = good[i];
    if (good[i] > hi) hi = good[i];
  }
  return (hi - lo) < 150000L;
}

// Non-blocking HX711. Takes at most one sample per call, only when the chip is ready,
// then returns at once so heartbeat, camera and servos keep running.
// Same filter as readAdc(): median of a batch, outliers beyond 8000 counts dropped.
// Returns 0 = no new reading yet, 1 = new reading in *out, -1 = batch failed.
#if EGG_DEVKIT && USE_CELL_FSM
const int ADC_BATCH = 1;  // one good sample = live weight (batch-of-3 starved Serial)
#else
const int ADC_BATCH = 3;  // faster still detect (HX711 ~10 Hz)
#endif
long adcBuf[ADC_BATCH];
int adcN = 0;
unsigned long adcBatchAt = 0;
bool hxSaw = false;
bool hxLocked = false;
// 0, -1, the rails, and a run of low bits all ones (4194303 and friends)
// are a floating DT pin. A live cell jitters and does not land on those codes.
bool hxStuck(long v) {
  if (v == 0 || v == -1) return true;
  if (v <= -8388607L || v >= 8388607L) return true;
  unsigned long u = (unsigned long)v & 0xFFFFFFUL;
  // A solid run of low ones is DOUT rising and staying high:
  // 262143, 2097151, 4194303, 8388607, -4194305.
  if (u >= 0x0FFFFUL && (u & (u + 1UL)) == 0) return true;
  return (u & 0x0FFFFFUL) == 0x0FFFFFUL;
}
// Soft cell empty can sit ~2k OR ~80k (your board locked at raw=79971).
// Only reject rails / stuck ï¿½ NEVER drop a live offset outside the old 20k cap
// (that made boot tare n=0 while openLoadCell still said OK).
const long HX_RAW_LO = -4000000L;
const long HX_RAW_HI = 4000000L;
bool hxRawOk(long adc) {
  if (hxStuck(adc)) return false;
  return adc >= HX_RAW_LO && adc <= HX_RAW_HI;
}
int pollAdc(long* out) {
  unsigned long now = millis();
  // Keep SCK low. Holding it high for more than 60 us powers the HX711 down,
  // and the first reading after that is often the full-scale code 8388607.
  if (adcN > 0 && now - adcBatchAt > 1500) {
    // The loop was slow (for example Wi-Fi retries). Use the newest good sample, do not fail.
    *out = adcBuf[adcN - 1];
    adcN = 0;
    return 1;
  }
  if (scale.is_ready()) {
    long v = 0;
    if (!hxReadOnce(&v)) return 0;
    hxSaw = true;
    // Never batch 10kâ€“45k garbage (your log). Keep last good for display.
    if (hxStuck(v) || !hxRawOk(v)) {
      adcN = 0;  // discard partial batch; noteMotion gap clears "still"
      // Rare rail/stuck codes only â€” do not spam when egg pulls raw down.
      static unsigned long lastNoiseAt = 0;
      static unsigned long lastWakeAt = 0;
      if (hxStuck(v)) {
        // Power-cycle SCK wake â€” need ~400 ms settle (delay(2) never recovered).
        if (now - lastWakeAt > 5000UL) {
          lastWakeAt = now;
          hxWake();
        #if EGG_DEVKIT
  latchSckLow();
#endif
#if EGG_DEVKIT
          hxRecoverUntil = now + 400UL;
#endif
        }
        if (now - lastNoiseAt > 30000) {
          lastNoiseAt = now;
          Serial.printf("HX711 stuck raw=%ld â€” check DT=P32 SCK=P33 3V3/GND, then t\n", v);
        }
      }
      return 0;
    }
#if EGG_DEVKIT
    if (hxRecoverUntil != 0) {
      if (now < hxRecoverUntil) return 0;  // discard samples during settle
      hxRecoverUntil = 0;
    }
#endif
    hxLastRaw = v;
    if (adcN == 0) adcBatchAt = now;
    adcBuf[adcN++] = v;
  }
  if (adcN < ADC_BATCH && !(adcN >= 1 && now - adcBatchAt > 300)) return 0;

  int n = adcN;
  adcN = 0;
  long s[ADC_BATCH];
  for (int i = 0; i < n; i++) s[i] = adcBuf[i];
  for (int i = 0; i < n; i++) {
    for (int j = i + 1; j < n; j++) {
      if (s[j] < s[i]) {
        long t = s[i];
        s[i] = s[j];
        s[j] = t;
      }
    }
  }
  long med = s[n / 2];
  // Soft wood / 1kg cell: placement bounce can scatter >400 ï¿½ do not drop whole batch (pr=0 storm).
#if LOAD_CELL_KG == 1
  const long clusterR = 2500L;
#else
  const long clusterR = 400L;
#endif
  long tight[ADC_BATCH];
  int k = 0;
  for (int i = 0; i < n; i++) {
    if (!hxRawOk(s[i]) || hxStuck(s[i])) continue;
    long d = s[i] - med;
    if (d < 0) d = -d;
    if (d <= clusterR) tight[k++] = s[i];
  }
  if (k >= 1) {
    *out = tight[k / 2];
  } else {
    *out = med;  // still return something ï¿½ Serial + weigh keep moving
  }
  hxLastRaw = *out;
  return 1;
}

bool adcInRange(long v) {
  return v > -8388607L && v < 8388607L;
}

// Full-scale 8388607 means this channel's inputs are open. Try the other
// gain, the B channel, and DT/SCK swapped before giving up.
void releaseHxPin(int pin) {
  gpio_num_t p = (gpio_num_t)pin;
  if (rtc_gpio_is_valid_gpio(p)) {
    rtc_gpio_hold_dis(p);
    rtc_gpio_deinit(p);
  }
  gpio_hold_dis(p);
  gpio_reset_pin(p);
}

void hxArm(int dt, int sck) {
  hxDtPin = dt;
  hxSckPin = sck;
  releaseHxPin(dt);
  releaseHxPin(sck);
  scale.begin((uint8_t)dt, (uint8_t)sck, true, false);
  // No pull-up on DT â€” the HX711 drives this pin. A pull-up can freeze the word.
  pinMode(dt, INPUT);
  pinMode(sck, OUTPUT);
  digitalWrite(sck, LOW);
  scale.set_gain(hxGain, true);
}

bool tryLoadCell(int dt, int sck, uint8_t gain) {
  hxGain = gain;
  hxArm(dt, sck);
  long got[6];
  int n = 0;
  for (int i = 0; i < 10 && n < 6; i++) {
    long v = 0;
    if (!hxReadOnce(&v)) continue;
    hxSaw = true;
    hxLastRaw = v;
#if !SERIAL_WEIGHT_ONLY
    Serial.printf("HX711 DT=%d SCK=%d gain %u raw %ld\n", dt, sck, gain, v);
#endif
    got[n++] = v;
    delay(1);
  }
  return hxBatchLive(got, n);
}

static uint32_t IRAM_ATTR __attribute__((noinline)) hxProbePins() {
  const uint32_t sckBit = 1UL << (HX711_SCK - 32);
  const uint32_t dtBit = 1UL << (HX711_DT - 32);
  *((volatile uint32_t*)HX_EN1_W1TS) = sckBit;
  *((volatile uint32_t*)HX_OUT1_W1TC) = sckBit;
  hxSpin(2000);
  uint32_t low = *((volatile uint32_t*)HX_IN1);
  *((volatile uint32_t*)HX_OUT1_W1TS) = sckBit;
  hxSpin(800);
  uint32_t high = *((volatile uint32_t*)HX_IN1);
  *((volatile uint32_t*)HX_OUT1_W1TC) = sckBit;
  uint32_t pack = 0;
  if (low & sckBit) pack |= 1;
  if (low & dtBit) pack |= 2;
  if (high & sckBit) pack |= 4;
  if (high & dtBit) pack |= 8;
  return pack;
}

void hxPinCheck() {
  pinMode(HX711_SCK, OUTPUT);
  digitalWrite(HX711_SCK, LOW);
  pinMode(HX711_DT, INPUT_PULLUP);
  delay(2);
  int idle = digitalRead(HX711_DT);
  int sckLevel = digitalRead(HX711_SCK);
  uint32_t pack = hxProbePins();
#if !SERIAL_WEIGHT_ONLY
  Serial.printf("PINCHECK idle DT=%d SCK=%d  3us SCK low=%lu high=%lu  DT while SCK low=%lu high=%lu\n",
                idle, sckLevel, pack & 1, (pack >> 2) & 1, (pack >> 1) & 1, (pack >> 3) & 1);
#else
  (void)idle;
  (void)sckLevel;
  (void)pack;
#endif
}

bool openLoadCell() {
  hxLocked = false;
#if !SIMPLE_CELL_UI && !SCALE_ONLY
  hxPinCheck();
#if !SERIAL_WEIGHT_ONLY
  Serial.printf("HX711 clock code %p\n", (const void*)hxShift24);
#endif
#endif
#if SIMPLE_CELL_UI || SCALE_ONLY
  const uint8_t gains[1] = { 128 };  // fast ï¿½ skip 64/32 probe
#else
  const uint8_t gains[3] = { 128, 64, 32 };
#endif
  for (int i = 0; i < (int)(sizeof(gains) / sizeof(gains[0])); i++) {
    if (!tryLoadCell(HX711_DT, HX711_SCK, gains[i])) continue;
#if !SCALE_ONLY && !SIMPLE_CELL_UI
    Serial.printf("[OK] HX711 locked DT=%d SCK=%d gain %u raw=%ld\n",
                  HX711_DT, HX711_SCK, gains[i], hxLastRaw);
#endif
    hxLocked = true;
    return true;
  }
  hxGain = 128;
  hxArm(HX711_DT, HX711_SCK);
#if !SIMPLE_CELL_UI && !SCALE_ONLY
  Serial.println("[FAIL] HX711 ï¿½ check DT=P32 SCK=P33 3V3/GND, then type t");
#endif
  return false;
}

bool readAdc(long* out) {
  // Soft cell at raw~70k: take more hits, median, then cluster (wide enough for flicker).
  // SIMPLE boot/UI: few samples ï¿½ 24ï¿½HX711 was multi-second boot lag.
  long samples[12];
  int n = 0;
#if SIMPLE_CELL_UI
  const int maxTries = 6;
  const int wantN = 3;
#else
  const int maxTries = 24;
  const int wantN = 11;
#endif
  for (int i = 0; i < maxTries && n < wantN; i++) {
    long v = 0;
    if (!hxReadOnce(&v)) continue;
    hxSaw = true;
    if (hxStuck(v) || !hxRawOk(v)) continue;
    hxLastRaw = v;
    samples[n++] = v;
  }
#if SIMPLE_CELL_UI
  if (n >= 1) {
    *out = samples[n / 2];
    return true;
  }
  return false;
#endif
  if (n < 3) return false;
  for (int i = 0; i < n; i++) {
    for (int j = i + 1; j < n; j++) {
      if (samples[j] < samples[i]) {
        long x = samples[i];
        samples[i] = samples[j];
        samples[j] = x;
      }
    }
  }
  // Trim ends then median ï¿½ kills EMI spikes that inflated tare IQR to 3000+.
  int lo = (n >= 7) ? 1 : 0;
  int hi = (n >= 7) ? (n - 1) : n;
  long med = samples[(lo + hi - 1) / 2];
#if EGG_DEVKIT
  const long clusterR = 250L;  // soft wood flicker
#else
  const long clusterR = 80L;
#endif
  long sum = 0;
  int k = 0;
  for (int i = lo; i < hi; i++) {
    long d = samples[i] - med;
    if (d < 0) d = -d;
    if (d <= clusterR) {
      sum += samples[i];
      k++;
    }
  }
  if (k >= 3) {
    *out = (sum + k / 2) / k;
  } else {
    *out = med;
  }
  hxLastRaw = *out;
  return true;
}


// Good cell ~2280â€“3200. Empty wood drifts ~10â€“20 counts â€” that used to print fake eggs.
const float EMPTY_NOISE_G = 5.0f;
// Soft cell: empty chatter is only a few counts. Do NOT set this near egg bend (~15â€“25).
const long EMPTY_NOISE_COUNTS = 8;  // empty-band noise; egg start needs EGG_ADC_MIN / PLACE_RISE
const float FORCE_G = 2.0f;
const long FORCE_COUNTS = 12;

// Soft cell floor â€” keep this LOW or weighing never starts.
long forceCountsNow() {
  return EGG_ADC_MIN;
}
// Allow large bend when A+/Aâˆ’ polarity makes raw fall hard under an egg.
const long HX_MAX_DELTA = 2800L;
// Placement can jump >700 counts; only treat rail/stuck spikes as glitches.
const long HX_GLITCH_JUMP = 2200L;
unsigned long hxGlitchUntil = 0;
int hxGoodStreak = 0;
long motionBuf[8];
int motionN = 0;
// Empty spanâ‰ˆ40. Wood mount wobbles more â€” was 140 and never stayed "still" 3s.
const long MOTION_SPAN_MAX = 220;
int emptyHits = 0;
unsigned long stillSince = 0;
unsigned long lastGoodMotionAt = 0;
unsigned long weakBendMsgAt = 0;
float smoothD = 0;
long holdPeakD = 0;  // best bend in the last PEAK_HOLD_MS
unsigned long holdPeakAt = 0;

// Call when live bend is back near empty after a weighed egg.
void clearEggToEmpty(long dNow) {
  eggPeakD = 0;
  smoothD = 0;
  holdPeakD = 0;
  holdPeakAt = 0;
  smoothG = 0;
  scaleG = 0;
  liveG = 0;
  lastGoodG = 0;
  lastGoodAt = 0;
  lastStableG = 0;
  eggHits = 0;
  weightSince = 0;
  weightShown = false;
  eggSession = false;
  eggSessionAt = 0;
  eggGoneHits = 0;
  eggSeenHits = 0;
  sessionBestRestG = 0;
  sessionPeakD = 0;
  lowStreak = 0;
  emptyHits = 0;
  emptySince = 0;
  wasEmpty = true;
  postedEgg = false;
  inspectedEgg = false;
  rejectedEgg = false;
  camRejectDone = false;
  sizeDone = false;
  pendingSize = "";
  eggLatched = false;
  lastAutoZeroAt = millis();  // block tare chase so egg #2 is not absorbed
  inspect = I_IDLE;
  inspectPosted = false;
  // printEggRemoved sets the only cooldown for the next egg
  if (announceEggRemoved) printEggRemoved(dNow);
  else {
    eggResultPrinted = false;
    needIdlePrint = false;
    weighCooldownUntil = millis() + WEIGH_COOLDOWN_MS;
  }
}

void noteMotion(long adc) {
  lastGoodMotionAt = millis();
  if (motionN < 8) motionBuf[motionN++] = adc;
  else {
    for (int i = 1; i < 8; i++) motionBuf[i - 1] = motionBuf[i];
    motionBuf[7] = adc;
  }
}

long motionSpan() {
  if (motionN < 2) return 9999;
  long lo = motionBuf[0], hi = motionBuf[0];
  for (int i = 1; i < motionN; i++) {
    if (motionBuf[i] < lo) lo = motionBuf[i];
    if (motionBuf[i] > hi) hi = motionBuf[i];
  }
  long span = hi - lo;
  return span < 0 ? -span : span;
}

bool eggStill() {
  // Empty log spanâ‰ˆ40 counts â€” that is still. Need 3 good samples in the buffer.
  if (motionN < 3) return false;
  if (lastGoodMotionAt == 0 || millis() - lastGoodMotionAt > 2500) return false;
  long span = motionSpan();
  if (span > MOTION_SPAN_MAX) {
    stillSince = 0;
    return false;
  }
  if (stillSince == 0) stillSince = millis();
  return (millis() - stillSince) >= 80;
}

// Boot tare often locked while raw was still climbing (quiet~2400 ? idle~3100).
// Then empty bar looks like d=500 ? fake 200g. Track settled raw and snap zero.
// CRITICAL: never lock tare onto ENTRANCE EMI (your log idle=-513751 / -852199).
bool applyEmptyZero(long adc, const char* why) {
  if (!hxRawOk(adc) || hxStuck(adc)) return false;
  // First good tare at boot becomes the sanity anchor.
  if (bootTareAdc == 0) {
    bootTareAdc = adc;
  } else {
    long drift = adc - bootTareAdc;
    if (drift < 0) drift = -drift;
    // Empty pad stays near boot tare. Mid EMI (~30k) must NEVER become tare.
    if (drift > 8000L) {
#if !SIMPLE_CELL_UI
      Serial.printf("REJECT bad tare %s raw=%ld (boot=%ld) ï¿½ EMI/hop ignored\n",
                    why ? why : "?", adc, bootTareAdc);
#endif
      return false;
    }
  }
  emptyAdc = adc;
  idleAdc = adc;
  clearEmptyAdc = adc;
  haveClearEmpty = true;
  haveIdle = true;
  peakDelta = 0;
  eggPeakD = 0;
  smoothD = 0;
  holdPeakD = 0;
  holdPeakAt = 0;
  emptyHits = 0;
  liveG = 0;
  smoothG = 0;
  scaleG = 0;
  lastGoodG = 0;
  lastStableG = 0;
  lastGoodAt = 0;
  lowStreak = 0;
  eggHits = 0;
  weightShown = false;
  weightSince = 0;
  eggResultPrinted = false;
  announceEggRemoved = false;
  // Do NOT set needIdlePrint here ï¿½ iot auto-zero was spamming SCALE IDLE forever.
  wasEmpty = true;
  scale.set_offset(adc);
#if !SERIAL_WEIGHT_ONLY
  Serial.printf("SCALE %s â†’ idle=%ld (empty bar = 0.0g)\n", why, emptyAdc);
#else
  (void)why;
#endif
  return true;
}

bool readSettledEmpty(long* out) {
  // Wait out HX711 warm drift after WiFi, then take a tight median.
  delay(500);
  long buf[10];
  int n = 0;
  for (int pass = 0; pass < 4 && n < 8; pass++) {
    n = 0;
    for (int i = 0; i < 14 && n < 10; i++) {
      long v = 0;
      if (!readAdc(&v) || !hxRawOk(v) || hxStuck(v)) {
        delay(40);
        continue;
      }
      buf[n++] = v;
      delay(35);
    }
    if (n < 6) continue;
    for (int i = 0; i < n; i++) {
      for (int j = i + 1; j < n; j++) {
        if (buf[j] < buf[i]) {
          long t = buf[i];
          buf[i] = buf[j];
          buf[j] = t;
        }
      }
    }
    long span = buf[n - 1] - buf[0];
    if (span < 0) span = -span;
    if (span <= 180) {
      *out = buf[n / 2];
      return true;
    }
    delay(200);
  }
  if (n >= 5) {
    *out = buf[n / 2];
    return true;
  }
  return false;
}

void healEmptyZero(long adc) {
  // Corrupt tare (emptyAdc stuck at a glitch) made dâ‰ˆ45000 while rawâ‰ˆ2300.
#if EGG_DEVKIT
  if (padEmptyLatched || padArrivalSeen) return;  // never fight egg / frozen zero
#endif
  if (!hxRawOk(emptyAdc) && hxRawOk(adc)) {
    applyEmptyZero(adc, "zero healed");
    return;
  }
  if (haveClearEmpty && hxRawOk(clearEmptyAdc) && hxRawOk(emptyAdc)) {
    long drift = emptyAdc - clearEmptyAdc;
    if (drift < 0) drift = -drift;
#if LOAD_CELL_KG == 1
    // 1 kg raw is ~ï¿½250k; only repair absurd jumps (not egg / ENTRANCE wobble).
    if (drift > 50000L) {
      applyEmptyZero(clearEmptyAdc, "zero repaired");
    }
#else
    if (drift > 220) {
      applyEmptyZero(clearEmptyAdc, "zero repaired");
    }
#endif
  }
}

// IoT: keep empty pad at 0g until egg arrives. Never chase while egg is on cell.
void maybeAutoZero(long adc) {
  if (!hxRawOk(adc) || hxStuck(adc)) return;
  if (eggSession || weightShown || announceEggRemoved || eggResultPrinted) return;
#if EGG_DEVKIT
  if (padArrivalSeen) return;   // egg landed ï¿½ freeze zero until weigh/remove
  if (padEmptyLatched) return;  // freeze ï¿½ egg/press must raise d
#endif
#if !GATE_FROM_FARM
  if (!haveIdle) return;
  if (millis() - lastAutoZeroAt < 5000) return;
#endif

  long zero0 = emptyAdc != 0 ? emptyAdc : idleAdc;
  long preD = (zero0 != 0) ? (adc - zero0) : 0;
  if (preD < 0) preD = -preD;

  if (settleN < 12) settleBuf[settleN++] = adc;
  else {
    for (int i = 1; i < 12; i++) settleBuf[i - 1] = settleBuf[i];
    settleBuf[11] = adc;
  }
  if (settleN < 8) return;

  long lo = settleBuf[0], hi = settleBuf[0], sum = 0;
  for (int i = 0; i < settleN; i++) {
    long v = settleBuf[i];
    if (v < lo) lo = v;
    if (v > hi) hi = v;
    sum += v;
  }
  long span = hi - lo;
  if (span < 0) span = -span;
#if GATE_FROM_FARM
    // BEFORE empty latch: only fix SMALL empty drift. Never absorb an egg.
#if LOAD_CELL_KG == 1
  const long eggFloor = AUTO_CAL_MIN_D / 2;  // ~40 ï¿½ egg-sized bend
#else
  const long eggFloor = 28;
#endif
  // Only heal SMALL empty drift. Do NOT chase d=thousands (that blocked empty
  // latch forever and prevented weighing ï¿½ your log empty=0 d=41430).
  if (preD >= eggFloor) return;  // looks loaded / hop ï¿½ freeze zero
  if (span > 80) return;         // motion ï¿½ wait
  long med = sum / settleN;
  if (emptyAdc == 0) {
    // first zero only
  } else if (preD < 12 && span > 40) {
    return;
  }
  if (millis() - lastAutoZeroAt < 800UL) return;
  applyEmptyZero(med, "iot auto-zero");
  lastAutoZeroAt = millis();
  settleN = 0;
  haveIdle = true;
  tareSuspect = false;
  forceResetDEma = true;
#else
    // SCALE_ONLY / no farm: NEVER auto re-zero on high d ï¿½ that ate the egg
    // (log: "Scale re-zero was d~33985" while egg on pad ? empty=0 forever).
#if SCALE_ONLY
  (void)preD;
  (void)span;
  (void)sum;
  return;
#else
  if (preD < 800) return;
  if (span > 150) return;
  long med = sum / settleN;
  applyEmptyZero(med, "bad tare rezero");
  lastAutoZeroAt = millis();
  settleN = 0;
  Serial.printf("Scale re-zero (was d~%ld)\n", preD);
#endif
#endif
}

float gramsFromDelta(long d) {
  if (d < 0) d = -d;
#if EGG_DEVKIT && LOAD_CELL_KG == 1
  if (!haveIdle && bootTareAdc == 0) return 0;
  float g = cellGramsFromD(d);
  if (g > LIVE_MAX_G) g = LIVE_MAX_G;
  return g;
#else
  if (!haveIdle || scaleFactorNow() < FACTOR_MIN) return -1;
  long need = forceCountsNow();
  if (d < need || d > HX_MAX_DELTA) return 0;
  float g = serialGramsFromD(d);
  if (g < FORCE_G) return 0;
  return g;
#endif
}

float gramsFrom(long adc) {
  if (!hxRawOk(adc)) return 0;
  long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
  if (!hxRawOk(zero)) return 0;
  long d = adc - zero;
  if (d < 0) d = -d;
  return gramsFromDelta(d);
}

void loadFactor() {
  factor = FACTOR_DEFAULT;
  gPerCount = GPC_DEFAULT;
  if (!prefs.begin("eggscale", true)) {
#if EGG_DEVKIT && !SCALE_ONLY && !SIMPLE_CELL_UI
    Serial.printf("Scale factor default %.4f (1kg measured grams)\n", factor);
#endif
    return;
  }
  float s = prefs.getFloat("cal_v2", 0);                // SmartSort Bogde factor
  if (s < FACTOR_MIN) s = prefs.getFloat("factor", 0);  // migrate old key once
  uint8_t g = prefs.getUChar("gain", 128);
#if EGG_DEVKIT
  long cr = (long)prefs.getInt("cal_rest", 0);
#if LOAD_CELL_KG == 1
  // This cellï¿½s egg bend is ~35kï¿½55k counts (old 20k cap dropped the save).
  if (cr >= 30 && cr <= 200000) calRestD = cr;
#else
  if (cr >= 12 && cr <= 80) calRestD = cr;
#endif
  float ck = prefs.getFloat("cal_known", 0);
  if (ck >= 40.0f && ck <= 100.0f) calKnownG = ck;
#endif
  prefs.end();
  bool badCal = false;
#if EGG_DEVKIT && LOAD_CELL_KG == 1
#if SIMPLE_CELL_UI
  // Automated station: ignore old NVS c50 leftovers ï¿½ fixed factor, no typing.
  (void)s;
  factor = CELL_COUNTS_PER_GRAM;
  calRestD = 0;
  calKnownG = 0;
  calIsSoftAuto = false;
  badCal = false;
#else
  // 1 kg: NEVER /12.5 migrate ï¿½ that turned factor~7.2 into bogus 0.5775 (under-read).
  if (s >= FACTOR_MIN && s <= FACTOR_MAX) factor = s;
  // Prefer saved cal_rest ratio when valid.
  if (calRestD >= 200 && calKnownG >= 40.0f && calKnownG <= 100.0f) {
    float fCal = (float)calRestD / calKnownG;
    // 1kg egg factor is hundreds of counts/g ï¿½ never accept ~1.0 leftovers.
    if (fCal >= 200.0f && fCal <= 2500.0f) {
      factor = fCal;
      calIsSoftAuto = false;
    } else {
      calRestD = 0;
      calKnownG = 0;
    }
  }
#endif
  // Wipe soft-0.36 / factor=1 (counts-as-grams ? empty shows 85g jumbo).
  if ((factor > 0.15f && factor < 0.80f) || (factor >= 0.80f && factor < 1.5f && calRestD < 60) || (factor >= 0.80f && factor <= 1.25f && calRestD < 60)) {
    Serial.printf("Clearing bad 1kg factor %.4f ï¿½ use %.1f\n", factor,
                  FACTOR_DEFAULT);
    factor = FACTOR_DEFAULT;
    calRestD = 0;
#if !SCALE_ONLY
    calIsSoftAuto = false;
#else
    calIsSoftAuto = true;
#endif
    badCal = true;
  }
  // Keep a real 1kg factor (yours ~770). Only replace tiny/soft leftovers.
  if (factor >= 50.0f && factor <= FACTOR_MAX) {
    // learned / CELL_COUNTS_PER_GRAM ï¿½ keep
    calIsSoftAuto = false;
  } else if (factor < 1.5f || calIsSoftAuto || badCal) {
    factor = CELL_COUNTS_PER_GRAM;
    gPerCount = 1.0f / factor;
    calIsSoftAuto = false;
    if (calRestD < 60) calRestD = 0;
    badCal = false;
    Serial.printf("1kg working factor=%.2f (measured grams)\n", factor);
  }
#else
  // Old station used factor~4.64 with DISPLAY_SCALE 12.5 ï¿½ convert to Bogde.
  if (s > 2.0f && s < 40.0f) {
    s = s / 12.5f;
    Serial.printf("Migrated old scale factor -> Bogde %.4f\n", s);
  }
  if (s >= FACTOR_MIN && s <= FACTOR_MAX) factor = s;
#if EGG_DEVKIT
  if (calRestD == 18 && factor > 0.30f && factor < 0.42f) calIsSoftAuto = true;
  if (calRestD < 12 && factor >= 0.80f && factor <= 1.25f) {
    factor = SOFT_FACTOR;
    badCal = true;
  }
  if (factor > 4.0f) {
    Serial.printf("Bad saved factor %.4f ï¿½ reset %.4f\n", factor, FACTOR_DEFAULT);
    factor = FACTOR_DEFAULT;
    badCal = true;
  }
#endif
#endif
  if (factor > 0.0f && factor < 0.12f) {
    Serial.printf("Bad saved factor %.4f ï¿½ reset %.4f\n", factor, FACTOR_DEFAULT);
    factor = FACTOR_DEFAULT;
    badCal = true;
  }
  gPerCount = (factor > 0.0001f) ? (1.0f / factor) : GPC_DEFAULT;
  if (g == 64 || g == 128) hxGain = g;
  if (badCal) {
#if EGG_DEVKIT
    calRestD = 0;
#if LOAD_CELL_KG == 1 && !SCALE_ONLY
    calIsSoftAuto = false;
#else
    calIsSoftAuto = true;
#endif
#endif
    saveFactor();
  }
#if EGG_DEVKIT && !SIMPLE_CELL_UI
  Serial.printf("Scale factor=%.4f  (1kg measured)\n", factor);
#endif
}

void saveFactor() {
  if (!prefs.begin("eggscale", false)) return;
  prefs.putFloat("cal_v2", factor);
  prefs.putFloat("factor", factor);
  prefs.putFloat("gpc", (factor > 0.0001f) ? (1.0f / factor) : GPC_DEFAULT);
  prefs.putUChar("gain", hxGain);
#if EGG_DEVKIT
  prefs.putInt("cal_rest", (int)calRestD);
  prefs.putFloat("cal_known", calKnownG);
#endif
  prefs.end();
}

// Egg exposure (declared early for Serial "aecNN").
// Low fixed exposure ï¿½ LED on white shell blooms hard if aec is mid/high.
#ifndef CAM_AEC_VALUE
// Indoor soft-JPEG (GC2145) baseline. Too low + AGC=0 ? black Live / no SCAN.
#define CAM_AEC_VALUE 12
#endif
#ifndef CAM_AEC_MIN
// Keep a floor so soft RGB never sticks at true black indoors.
#define CAM_AEC_MIN 2
#endif
#ifndef CAM_AEC_MAX
// Soft path uses the same 0..80 Serial scale (was 14 ? stuck underexposed).
#define CAM_AEC_MAX 80
#endif
static int camAecValue = CAM_AEC_VALUE;
// true = keep shell detail (phone-like). Serial "auto" turns AEC back on.
// Defined near camIdentifySensor() so the sensor profile can set the boot mode:
//   OV2640/OV3660 -> sensor AEC/AGC + AE bias + 2X ceiling (automatic exposure)
//   OV5640        -> sensor AEC/AGC + AE bias + 4X ceiling, sharpness 1
//   GC2145        -> manual/host closed loop (proven stable under white LEDs)
static uint32_t camAecAdaptAt = 0;
// Laptop /aec or HB "aec" owns exposure until this millis (then onboard resume).
static uint32_t camAecHostUntil = 0;
static void camApplyEggExposure(sensor_t* s);
static void camSetAecValue(int v, bool fromHost);
static int camSampleBrightLuma(camera_fb_t* fb);
static void camAdaptEggExposureFromBright(int bright);
static void camAdaptEggExposureFromFb(camera_fb_t* fb);
static void camApplyAecFromJson(const char* body);
static void camPrintDiagnostics();
static bool camSwitchResolutionProfile(const char* profileArg, char* msgOut, size_t msgCap);

void runSerialLine(String line) {
  line.trim();
  if (!line.length()) return;
  if (line.length() >= 5 && line.substring(0, 5).equalsIgnoreCase("wifi ")) {
#if ARDUINO_LOCAL
    Serial.println("Arduino-only station â€” WiFi/Firebase disabled");
    return;
#else
    // Save ANY new Wi-Fi at runtime via Serial: "wifi <ssid> <password>" (or "wifi <ssid>" for open AP).
    String rest = line.substring(5);
    rest.trim();
    if (!rest.length()) {
      Serial.println("Usage: wifi <ssid> <password>");
      return;
    }
    int sp = rest.indexOf(' ');
    String newSsid = (sp > 0) ? rest.substring(0, sp) : rest;
    String newPass = (sp > 0) ? rest.substring(sp + 1) : String("");
    newSsid.trim();
    newPass.trim();
    if (!newSsid.length() || newSsid.length() > 32 || newPass.length() > 64) {
      Serial.println("WiFi error: invalid SSID/password length");
      return;
    }
    if (prefs.begin("eggwifi", false)) {
      prefs.putString("ssid", newSsid);
      prefs.putString("pass", newPass);
      prefs.end();
    }
    newSsid.toCharArray(prefSsid, sizeof(prefSsid));
    newPass.toCharArray(prefPass, sizeof(prefPass));
    havePrefWifi = true;
    wifiTry = 0;
    Serial.printf("WiFi saved -> %s (connecting now, persists across reboot)\n", prefSsid);
    WiFi.disconnect(false, false);
    delay(80);
    connectSavedWifi();
    wifiSwitching = stationOn;
    hbFails = 0;
    laptopSweepDone = false;
    findOctet = 0;
    return;
#endif
  }
  line.toLowerCase();
  Serial.printf("> %s\n", line.c_str());
#if EGG_DEVKIT
  if (line == "servo" || line == "cam" || line == "gate") {
    Serial.println("TEST GATE P14 ï¿½ middle ? Clean LEFT ? Crack RIGHT ? middle");
    servoDriverInit();
    gatePwmPaused = false;
    camServoWrite(GATE_CENTER_US);
    gateAngle = 0;
    delay(800);
    Serial.println("  Clean ? GATE LEFT");
    gateAndQualityTogether(GATE_LEFT_US, QUALITY_CENTER_US);
    gateAngle = -1;
    delay(1500);
    Serial.println("  Crack ? GATE RIGHT");
    gateAndQualityTogether(GATE_RIGHT_US, QUALITY_CRACK_US);
    gateAngle = 1;
    delay(1500);
    camServoWrite(GATE_CENTER_US);
    qualityServoWrite(QUALITY_CENTER_US);
    gateAngle = 0;
    delay(800);
    Serial.println("TEST GATE done ï¿½ P14 must swing LEFT then RIGHT");
    return;
  }
  if (line == "clean") {
    Serial.println("FORCE Clean ï¿½ GATE LEFT (same as camera Clean)");
    servoDriverInit();
    gatePwmPaused = false;
    gateAndQualityTogether(GATE_LEFT_US, QUALITY_CENTER_US);
    gateAngle = -1;
    gateLatchedSide = -1;
    gateDecisionPulsed = -1;
    weighArmedClean = true;
    weighArmedUntil = millis() + WEIGH_ARMED_MS;
    gateReturnAt = millis() + 5000UL;
    gateHoldUntil = gateReturnAt;
    camGateDown = false;
    Serial.println("GATE P14 holding LEFT ï¿½ type mid to park");
    return;
  }
  if (line == "push") {
    Serial.println("TEST PUSH P25 ï¿½ 45ï¿½?180ï¿½?45ï¿½");
    servoDriverInit();
    pushDoStrokeAndHome();
    return;
  }
#endif
  if (line == "size") {
    Serial.println("TEST PUSH P25 then SORT P26 large");
    rejectedEgg = false;
    sizeDone = false;
    servoDriverInit();
    sizeSweep("large", true);
    return;
  }
  if (line == "qtest" || line == "qswing" || line == "qualitytest" || line == "quality") {
#if EGG_DEVKIT
    qualityTestSwing();
#endif
    return;
  }
  if (line == "qcrack" || line == "crackbin") {
#if EGG_DEVKIT
    Serial.printf("TEST QUALITY P27 RIGHT CRACK %dus (+%ddeg) -> AUTO MIDDLE\n",
                  QUALITY_CRACK_US, QUALITY_SIDE_DEG);
    if (!servoDriverOk) servoDriverInit();
    qualityServoWrite(QUALITY_CRACK_US);
#endif
    return;
  }
  if (line == "qdirty" || line == "dirtybin") {
#if EGG_DEVKIT
    Serial.printf("TEST QUALITY P27 LEFT DIRTY %dus (-%ddeg) -> AUTO MIDDLE\n",
                  QUALITY_DIRTY_US, QUALITY_SIDE_DEG);
    if (!servoDriverOk) servoDriverInit();
    qualityServoWrite(QUALITY_DIRTY_US);
#endif
    return;
  }
  if (line == "qmid") {
#if EGG_DEVKIT
    Serial.println("TEST QUALITY P27 MIDDLE (0deg)");
    if (!servoDriverOk) servoDriverInit();
    qualityServoWrite(QUALITY_CENTER_US);
#endif
    return;
  }
  if (line == "sort") {
    Serial.println("TEST SORT P26 ï¿½ HOME?SMALL(L)?MED?LARGE?JUMBO(R)?HOME");
    Serial.printf("  us: home=%d  S=%d(%dï¿½) M=%d(%dï¿½) L=%d(+%dï¿½) J=%d(+%dï¿½)\n",
                  SORT_HOME_US,
                  SORT_SMALL_US, SORT_SMALL_DEG,
                  SORT_MEDIUM_US, SORT_MEDIUM_DEG,
                  SORT_LARGE_US, SORT_LARGE_DEG,
                  SORT_JUMBO_US, SORT_JUMBO_DEG);
    servoDriverInit();
    servoHold(SERVO_REJECT_PIN, SORT_HOME_US, 600);
    servoHold(SERVO_REJECT_PIN, SORT_SMALL_US, 700);
    servoHold(SERVO_REJECT_PIN, SORT_MEDIUM_US, 700);
    servoHold(SERVO_REJECT_PIN, SORT_LARGE_US, 700);
    servoHold(SERVO_REJECT_PIN, SORT_JUMBO_US, 700);
    servoHold(SERVO_REJECT_PIN, SORT_HOME_US, 700);
    return;
  }
  if (line == "swap") {
    Serial.println("P13 entrance | P14 gate | P25 push | P26 sorting");
    return;
  }
  if (line == "static" || line == "empty" || line == "idle") {
    printCurrentStaticWeight();
    return;
  }
  if (line == "horn" || line == "all" || line == "servos" || line == "testservos") {
#if EGG_DEVKIT
    testAllServos();
#else
    Serial.println("all/servos is DevKit only ï¿½ set EGG_DEVKIT 1, upload COM5");
#endif
    return;
  }
  if (line == "mid" || line == "middle" || line == "home" || line == "park") {
#if EGG_DEVKIT
    parkAllServosMiddle();
#else
    Serial.println("mid/park is DevKit only ï¿½ set EGG_DEVKIT 1, upload COM5");
#endif
    return;
  }
  if (line == "m" || line == "motor") {
    beltOn = true;
    startBelt();
    Serial.printf("BELT ON (%d%%) — type s to stop, rev to reverse, speed <0-100>, slow <0-100>\n", beltCurrentPct);
    return;
  }
  if (line.startsWith("speed ")) {
    int p = line.substring(6).toInt();
    if (p < 0) p = 0;
    if (p > 100) p = 100;
    beltNormalPct = p;
    if (beltOn && motorRun && !beltSlowForScan) applyBeltSpeedPct(beltNormalPct);
    Serial.printf("BELT normal speed set to %d%%\n", beltNormalPct);
    return;
  }
  if (line.startsWith("slow ")) {
    int p = line.substring(5).toInt();
    if (p < 0) p = 0;
    if (p > 100) p = 100;
    beltScanPct = p;
    if (beltOn && motorRun && beltSlowForScan) applyBeltSpeedPct(beltScanPct);
    Serial.printf("BELT scan slow speed set to %d%%\n", beltScanPct);
    return;
  }
  if (line == "rev") {
    motorForward = !motorForward;
    if (motorRun) startBelt();
    Serial.println(motorForward ? "BELT direction forward (IN1 high)" : "BELT direction reversed (IN2 high)");
    return;
  }
  if (line == "ir") {
    Serial.println("IR removed ï¿½ entrance auto MIDDLE only (no P19)");
    return;
  }
  if (line == "entrance" || line == "ent" || line == "p13") {
#if EGG_DEVKIT
    if (!servoDriverOk) servoDriverInit();
    irEgg = false;
    eggLatched = false;
    entranceDownReq = false;
    Serial.printf("ENTRANCE TEST GPIO%d ï¿½ RIGHT then auto MIDDLE (no IR)\n", ENTRANCE_PIN);
    Serial.printf("  MIDDLE %d ? RIGHT 30ï¿½ %d ? MIDDLE %d\n",
                  ENTRANCE_STOP_US, ENTRANCE_OPEN_US, ENTRANCE_STOP_US);
    entranceServoWrite(ENTRANCE_STOP_US);  // park middle first
    delay(300);
    entranceServoWrite(ENTRANCE_OPEN_US);  // RIGHT 30ï¿½ then auto MIDDLE
    entranceOpen = false;
    entranceAt = millis() - ENTRANCE_EVERY_MS + ENTRANCE_BOOT_DELAY_MS;
    Serial.println("ENTRANCE TEST done ï¿½ must go right ~30ï¿½ then middle. No move = GPIO13 / 5V");
#else
    Serial.println("entrance test is DevKit only ï¿½ this build is CAM (EGG_DEVKIT 0)");
#endif
    return;
  }
  if (line == "s" || line == "stop") {
    beltOn = false;
    stopBelt();
    Serial.println("BELT OFF");
    return;
  }
  if (line == "start") {
#if ARDUINO_LOCAL
    if (stationOn) {
      Serial.println("Station already running");
      return;
    }
    Serial.println("Starting station...");
    goOnline();
    return;
#else
    Serial.println("start is only for the DevKit Arduino-only station");
    return;
#endif
  }
  if (line == "egg" || line == "go") {
#if EGG_DEVKIT
    if (!stationOn) {
      Serial.println("Station was idle â€” starting (empty tare)â€¦");
      goOnline();
      Serial.println("Next: put egg on wood, then type egg to weigh");
      return;
    }
    // NEVER auto-tare here ï¿½ taring with egg on pad zeros the egg.
    // c50 optional but recommended for accurate S/M/L/J.
    if (scaleMotionBusy()) {
      Serial.println("Scale busy (servo moving) ï¿½ wait for PUSH home, then type egg");
      return;
    }
    needIdlePrint = false;
    idleShownOk = true;
    awaitNextEgg = false;
    mustSeeEmpty = false;
    eggSession = false;
    eggSeenHits = 0;
    eggResultPrinted = false;
    weightShown = false;
    announceEggRemoved = false;
    sessionDone = false;
    motionN = 0;
    stillSince = 0;
    if (!haveIdle) {
      Serial.println("No zero yet ï¿½ EMPTY pad, type t! then egg");
      return;
    }
    if (tareSuspect || lastTareSpan > 180) {
      Serial.println("NOTE: weak/noisy tare ï¿½ still weighing (re-zero later with t!)");
    }
    Serial.println("Weighing ï¿½ egg CENTER on wood, hands OFF, hold STILLï¿½");
    long peak = 0;
    long useLock = sampleRestDelta(56, 1500UL, &peak);
    if (useLock == -2) {
      Serial.printf("UNSTABLE (peak=%ld) ï¿½ hands off, hold STILL, type egg\n", peak);
      return;
    }
    if (useLock < 0) {
      Serial.println("Scale read fail ï¿½ EMPTY pad type t! then egg on pad ? egg");
      return;
    }
    long emptyMax = emptyNoiseD + 4;
    if (calRestD >= 14) {
      long half = calRestD / 2;
      if (half > emptyMax) emptyMax = half;
    }
    if (emptyMax < 10) emptyMax = 10;
    if (useLock < emptyMax) {
      Serial.printf("EMPTY / too light ï¿½ rest d=%ld peak=%ld (need d>=%ld)\n",
                    useLock, peak, emptyMax);
      Serial.println("Put egg CENTER on WOOD pad, hold STILL, type egg again");
      return;
    }
    float useF = scaleFactorNow();
    lastEggLockD = useLock;
    float dF = (lastSampleRestDf > 0.5f) ? lastSampleRestDf : (float)useLock;
    lastEggLockDf = dF;
    float lockG = serialGramsFromDf(dF);
    float shown = displayGrams(lockG);
    Serial.println("========== REAL EGG WEIGHT ==========");
    Serial.printf("grams = d / factor\n");
    Serial.printf("d=%.2f  factor=%.4f  ?  %.1f g\n", dF, useF, shown);
    if (calRestD >= 12) {
      Serial.printf("cal: %ldg = %.0fg (c50)\n", calRestD, calKnownG);
    } else {
      Serial.println("UNCALIBRATED soft factor ï¿½ put 50g, type c50 for real grams");
    }
    Serial.printf("class: %s  peak=%ld\n", gradeOf(sizeClassOf(lockG)).c_str(), peak);
    Serial.println("====================================");
    weighArmedClean = true;
    weighArmedUntil = millis() + 5000UL;
    if (!commitEggResult(lockG)) {
      Serial.println("Reject ï¿½ center egg, hold still, type egg again");
    }
    return;
#else
    Serial.println("egg arm is only for the DevKit station");
    return;
#endif
  }
  if (line.startsWith("sim") || line.startsWith("SIM")) {
    // Integration test weight â€” does NOT use load cell. Labeled simulated on backend.
    float g = 55.0f;
    if (line.length() > 3) {
      float parsed = line.substring(3).toFloat();
      if (parsed >= 40.0f && parsed <= 100.0f) g = parsed;
    }
    String cls = sizeClassOf(g);
    if (!cls.length()) cls = "medium";
    Serial.println();
    Serial.println("========== SIMULATED WEIGHT (IoT TEST) ==========");
    Serial.printf("TEST WEIGHT: %.1f g  [%s] â€” NOT from load cell\n", g, cls.c_str());
    Serial.println("measurementStatus=simulated â€” do not treat as production mass");
    Serial.println("=================================================");
    pendingSize = cls;
    postWeightEx(g, cls.c_str(), "simulated", true);
#if ARDUINO_LOCAL
    if (!sizeDone) {
      sizeSweep(cls, true);
    }
#endif
    return;
  }
  if (line == "hx" || line == "hx711" || line == "scale") {
#if EGG_DEVKIT
    long a = 0;
    bool ok = readAdc(&a);
    long z = (emptyAdc != 0) ? emptyAdc : idleAdc;
    long d = ok ? (a - z) : 0;
    if (d < 0) d = -d;
    float g = ok ? actualGrams(d) : 0;
    Serial.println("========== HX711 / LOAD CELL ==========");
    Serial.printf("locked=%d gain=%u DT=P%d SCK=P%d\n",
                  hxLocked ? 1 : 0, (unsigned)hxGain, HX711_DT, HX711_SCK);
    Serial.printf("raw=%ld idle=%ld empty=%ld d=%ld ~%.1fg factor=%.4f\n",
                  ok ? a : hxLastRaw, idleAdc, emptyAdc, d, g, factor);
    Serial.printf("tareSpan=%ld suspect=%d haveIdle=%d\n",
                  lastTareSpan, tareSuspect ? 1 : 0, haveIdle ? 1 : 0);
    Serial.printf("weighArm=%d padEmpty=%d arrived=%d cam=%s\n",
                  weighArmedClean ? 1 : 0, padEmptyLatched ? 1 : 0,
                  padArrivalSeen ? 1 : 0, farmCamResult);
    Serial.println("TEST: empty?t | egg on pad?egg | Camera Clean=auto");
    Serial.println("======================================");
#else
    Serial.println("hx is DevKit only");
#endif
    return;
  }
  if (line == "help" || line == "?" || line == "calhelp") {
#if EGG_DEVKIT
    Serial.println("SERVO TEST: all | servos | horn  (moves P13/P14/P25/P26/P27)");
    Serial.println("PARK MIDDLE: mid | home | park  (all horns ? middle)");
    Serial.println("ONE HORN: entrance | gate | push | sort | qcrack | qdirty | qmid");
    Serial.println("WEIGH: empty?t | egg on pad?egg | now | hx | c50 | v50");
    Serial.println("OTHER: m | s | rev | ir | wifi Name,password");
#if !ARDUINO_LOCAL
    Serial.println("CAM (other board): auto | aec8..aec80");
#endif
#else
    Serial.println("servo | size | cam | horn | t | c50 | w | mount | m | s | rev | ir | wifi Name,password");
    Serial.println("CAM: diag | res vga|svga|xga|uxga|5mp | anti60|50|auto|off | auto | aec8..aec80");
#endif
    return;
  }
  if (line.equalsIgnoreCase("diag") || line.equalsIgnoreCase("sensor")) {
    camPrintDiagnostics();
    return;
  }
  if (line.equalsIgnoreCase("res") ||
      (line.length() > 4 && line.substring(0, 4).equalsIgnoreCase("res "))) {
    String arg = (line.length() > 4) ? line.substring(4) : "";
    arg.trim();
    if (!arg.length()) {
      Serial.printf("CAM resolution current=%s (%dx%d actual=%ux%u) | profiles: vga, svga, xga, uxga, 5mp\n",
                    camProfileName(camLiveSize),
                    (int)resolution[camLiveSize].width, (int)resolution[camLiveSize].height,
                    (unsigned)camActualW, (unsigned)camActualH);
      return;
    }
    char msg[128] = { 0 };
    bool ok = camSwitchResolutionProfile(arg.c_str(), msg, sizeof(msg));
    Serial.printf("CAM res %s -> %s (%s)\n", arg.c_str(), ok ? "OK" : "FAILED", msg);
    return;
  }
  if (line.equalsIgnoreCase("auto")) {
    camManualExposure = false;
    camExposureUserLocked = true;  // do not let a later re-init override Serial choice
    camApplyEggExposure(esp_camera_sensor_get());
    Serial.println("CAM exposure AUTO (AEC/AGC + sensor AWB)");
    return;
  }
  if (line.equalsIgnoreCase("anti60") || line.equalsIgnoreCase("flicker60")) {
    camAntibanding = 2;
    camApplyEggExposure(esp_camera_sensor_get());
    Serial.println("CAM antibanding set to 60Hz (PH mains standard - fixes horizontal line flicker)");
    return;
  }
  if (line.equalsIgnoreCase("anti50") || line.equalsIgnoreCase("flicker50")) {
    camAntibanding = 1;
    camApplyEggExposure(esp_camera_sensor_get());
    Serial.println("CAM antibanding set to 50Hz");
    return;
  }
  if (line.equalsIgnoreCase("antiauto") || line.equalsIgnoreCase("flickerauto")) {
    camAntibanding = 3;
    camApplyEggExposure(esp_camera_sensor_get());
    Serial.println("CAM antibanding set to AUTO");
    return;
  }
  if (line.equalsIgnoreCase("antioff") || line.equalsIgnoreCase("flickeroff")) {
    camAntibanding = 0;
    camApplyEggExposure(esp_camera_sensor_get());
    Serial.println("CAM antibanding set to OFF");
    return;
  }
  // Optional manual exposure (AEC/AGC off) - also used by the laptop /aec loop.
  if (line.startsWith("aec") && line.length() >= 4) {
    camExposureUserLocked = true;
    int v = line.substring(3).toInt();
    camSetAecValue(v, true);
    if (camSensorKind == CAM_SENSOR_OV5640) {
      Serial.printf("CAM aec=%d MANUAL (AEC off, AGC auto)\n", camAecValue);
    } else {
      Serial.printf("CAM aec=%d MANUAL (AEC/AGC off)\n", camAecValue);
    }
    return;
  }
  if (line == "v50" || line == "verify") {
#if EGG_DEVKIT
    if (scaleMotionBusy()) {
      Serial.println("Scale busy â€” wait, then v50");
      return;
    }
    if (!haveIdle) {
      Serial.println("Type t first (empty), then put 50g, then v50");
      return;
    }
    Serial.println("VERIFY 50g â€” keep reference STILLâ€¦");
    servoPausePulses();
    delay(900);
    long buf[64];
    int n = 0;
    long peak = 0;
    long z = emptyAdc != 0 ? emptyAdc : idleAdc;
    for (int i = 0; i < SCALE_READS; i++) {
      long a = 0;
      if (readAdc(&a) && hxRawOk(a)) {
        long d = a - z;
        if (d < 0) d = -d;
        if (d > peak) peak = d;
        if (d >= 10 && d <= 80 && n < 64) buf[n++] = d;
      }
      delay(55);
    }
    servoResumePulses();
    if (n < 6) {
      Serial.printf("VERIFY fail n=%d peak=%ld â€” put 50g still\n", n, peak);
      return;
    }
    long d = softRestD(buf, n);
    float g = actualGrams(d);  // same stretch path as egg weigh
    float ref = (calKnownG > 1.0f) ? calKnownG : 50.0f;
    float err = pctErrorG(g, ref);
    Serial.println("========== VERIFY ==========");
    Serial.printf("d=%ld  measured=%.1fg  reference=%.1fg\n", d, g, ref);
    Serial.printf("%% error = |meas-ref|/ref*100 = %.2f %%\n", err);
    Serial.printf("factor=%.4f  softGPC=%.2f g/count  (target: error < 2%%)\n", factor, SOFT_GPC);
    if (err > 5.0f) Serial.println("HIGH ERROR â€” redo t + c50 or check mount/wiring");
    else if (err > 2.0f) Serial.println("Fair â€” redo c50 with still 50g");
    else Serial.println("GOOD â€” calibration looks consistent");
    Serial.println("============================");
#else
    Serial.println("v50 is DevKit only");
#endif
    return;
  }
  if (line == "mount" || line == "wood") {
    Serial.println();
    Serial.println("=== WHY NUTS WORK BUT EGG ON WOOD DOES NOT ===");
    Serial.println("Your dâ‰ˆ0-30 with egg = almost ZERO force on the cell.");
    Serial.println("Finger on a nut bends the bar. Wood on BOTH ends cancels the bend.");
    Serial.println();
    Serial.println("CORRECT (side view):");
    Serial.println("  [BASE]====[fixed-end nuts]====CELL====[weigh nuts]==[WOOD/EGG]");
    Serial.println("                              ^ air gap under wood â€” not on table");
    Serial.println();
    Serial.println("WRONG (what your log looks like):");
    Serial.println("  [WOOD sitting on BOTH ends / on the table]  -> d stays ~0");
    Serial.println();
    Serial.println("Fix: unscrew wood from the fixed end. Bolt wood ONLY to weighing-end nuts.");
    Serial.println("Then: empty -> t -> set egg on wood (no press). d should jump to hundreds.");
    Serial.println("Send w while egg sits on wood to measure span.");
    return;
  }
  if (line == "w" || line == "weight" || line == "ok" || line == "OK") {
    // Try A128, A64, B32. Egg on wood OR press weighing-end nuts.
    Serial.println();
    Serial.println("*** WEIGHT TEST â€” put EGG on WOOD (or press weighing-end nuts) NOW ***");
    const uint8_t gains[3] = { 128, 64, 32 };
    long bestSpan = 0;
    uint8_t bestGain = hxGain;
    for (int gi = 0; gi < 3; gi++) {
      hxGain = gains[gi];
      scale.set_gain(hxGain, true);
      delay(80);
      long zero = 0;
      int zn = 0;
      for (int i = 0; i < 8; i++) {
        long v = 0;
        if (!hxReadOnce(&v) || hxStuck(v)) continue;
        zero += v;
        zn++;
        delay(20);
      }
      if (zn < 3) {
        Serial.printf("  gain %u â€” no samples\n", gains[gi]);
        continue;
      }
      zero /= zn;
      long lo = zero, hi = zero;
      unsigned long endAt = millis() + 2500;
      while (millis() < endAt) {
        long v = 0;
        if (!hxReadOnce(&v) || hxStuck(v)) {
          delay(5);
          continue;
        }
        hxLastRaw = v;
        if (v < lo) lo = v;
        if (v > hi) hi = v;
        long d = v - zero;
        if (d < 0) d = -d;
        Serial.printf("  gain %u raw %ld d=%ld\n", gains[gi], v, d);
        delay(100);
      }
      long span = hi - lo;
      if (span < 0) span = -span;
      Serial.printf("  gain %u span=%ld (zero=%ld)\n", gains[gi], span, zero);
      if (span > bestSpan) {
        bestSpan = span;
        bestGain = gains[gi];
      }
    }
    hxGain = bestGain;
    scale.set_gain(hxGain, true);
    saveFactor();
    // Fresh empty zero after the test.
    long adc = 0;
    if (readAdc(&adc)) {
      idleAdc = adc;
      emptyAdc = adc;
      haveIdle = true;
      peakDelta = 0;
    }
    Serial.printf("*** WEIGHT TEST END best gain %u span=%ld ***\n", bestGain, bestSpan);
    if (bestSpan < 150) {
      Serial.println("NO FORCE â€” HX711 OK, but egg/wood is not bending the cell.");
      Serial.println("Send mount â€” bolt wood ONLY to weighing-end nuts (not both ends / table).");
      Serial.println("If pressing a nut still gives span>150 but egg on wood does not: wood mount is wrong.");
    } else if (bestSpan < 600) {
      Serial.printf("WEAK span=%ld â€” light force only. Check wood is on weighing end only.\n", bestSpan);
    } else {
      float fakeG = (float)bestSpan / factor;
      Serial.printf("WEIGHT OK span=%ld â‰ˆ %.0fg â€” resting egg/wood path is good\n", bestSpan, fakeG);
    }
    return;
  }
#if EGG_DEVKIT
  if (line == "t" || line == "tare" || line == "t!") {
    // Tare = load cell only.
    // After failed boot tare, plain "t" was blocked forever (noise looked like weight).
    bool forceTare = (line == "t!") || tareSuspect || !haveIdle || emptyAdc == 0 || lastTareSpan > 200;
    if (!forceTare) {
      long z = emptyAdc != 0 ? emptyAdc : idleAdc;
      long probe = 0;
      long dd = 0;
      if (readAdc(&probe) && hxRawOk(probe) && hxRawOk(z)) {
        dd = probe - z;
        if (dd < 0) dd = -dd;
      }
      // Soft cell residual often d=20ï¿½80 ï¿½ do not absorb that into baseline.
#if SCALE_ONLY
      long tareBlockD = 25;
#else
      long tareBlockD = 80;
#endif
      if (dd >= tareBlockD) {
        Serial.printf(
          "TARE BLOCKED ï¿½ pad not empty (d=%ld ï¿½ %.1fg). Clear pad, or type t!\n",
          dd, serialGramsFromD(dd));
        return;
      }
    } else if (line != "t!") {
      Serial.println("Tare recover ï¿½ forcing zero on current empty padï¿½");
    }
    Serial.println("Empty pad ï¿½ taring (servos paused)ï¿½");
    if (tareMedianNow(forceTare ? "force" : "manual")) {
      tareSuspect = false;
      Serial.println("NEXT: put egg on WOOD center, STILL, type: egg");
      return;
    }
    // Last resort snap so egg is never locked out.
    digitalWrite(HX711_SCK, LOW);
    delay(250);
    long buf[9];
    int n = 0;
    for (int i = 0; i < 16 && n < 9; i++) {
      long v = 0;
      if (!hxReadOnce(&v) || hxStuck(v)) {
        delay(30);
        continue;
      }
      buf[n++] = v;
      delay(25);
    }
    if (n < 3) {
      Serial.println("TARE FAIL ï¿½ check DT=P32 SCK=P33 3V3/GND, then t!");
      return;
    }
    for (int i = 0; i < n; i++) {
      for (int j = i + 1; j < n; j++) {
        if (buf[j] < buf[i]) {
          long t = buf[i];
          buf[i] = buf[j];
          buf[j] = t;
        }
      }
    }
    long adc = buf[n / 2];
    idleAdc = adc;
    emptyAdc = adc;
    clearEmptyAdc = adc;
    haveClearEmpty = true;
    haveIdle = true;
    tareSuspect = false;
    lastTareSpan = 0;
    peakDelta = 0;
    eggPeakD = 0;
    smoothD = 0;
    holdPeakD = 0;
    holdPeakAt = 0;
    liveG = 0;
    smoothG = 0;
    scaleG = 0;
    lastGoodG = 0;
    lastGoodAt = 0;
    lowStreak = 0;
    Serial.printf("TARE SNAP idle=%ld (noisy cell) ï¿½ type egg with egg on pad\n", adc);
    eggHits = 0;
    lastStableG = 0;
    wasEmpty = true;
    weightShown = false;
    weightSince = 0;
    // Keep saved/default factor â€” tare only zeros empty (do not wipe c50).
    scale.set_scale(factor);
    scale.tare(10);
    Serial.printf("TARE OK idle=%ld factor=%.4f\n", idleAdc, factor);
    // Prove empty pad = 0 g after tare.
    // IMPORTANT: use SIGNED mean (a-idle). Soft cell |d| flicker is NOT mass.
    // Noise floor = ~75th |d| (NOT max) â€” max spikes were 22+ and blocked all eggs.
    {
      long sumSigned = 0;
      long sumAbs = 0;
      int n = 0;
      long lo = 0, hi = 0;
      long absBuf[24];
      for (int i = 0; i < 24; i++) {
        long a = 0;
        if (!readAdc(&a) || !hxRawOk(a)) {
          delay(30);
          continue;
        }
        long sd = a - idleAdc;
        long ad = (sd < 0) ? -sd : sd;
        if (n == 0) {
          lo = hi = ad;
        } else {
          if (ad < lo) lo = ad;
          if (ad > hi) hi = ad;
        }
        sumSigned += sd;
        sumAbs += ad;
        if (n < 24) absBuf[n] = ad;
        n++;
        delay(40);
      }
      if (n >= 5) {
        float meanSigned = (float)sumSigned / (float)n;
        long avgAbs = sumAbs / n;
        // Sort abs â†’ 75th percentile as egg deadband (ignore rare max spikes).
        for (int i = 0; i < n; i++) {
          for (int j = i + 1; j < n; j++) {
            if (absBuf[j] < absBuf[i]) {
              long t = absBuf[i];
              absBuf[i] = absBuf[j];
              absBuf[j] = t;
            }
          }
        }
        long p75 = absBuf[(n * 3) / 4];
        emptyNoiseD = p75;
        if (emptyNoiseD < 6) emptyNoiseD = 6;
        // Hard cap: 50g soft cal sits ~18â€“23. Floor must stay below that.
        if (emptyNoiseD > 12) emptyNoiseD = 12;
        float g = (factor > 0.05f) ? (meanSigned / factor) : 0;
        if (g < 0) g = -g;
        if (g <= 3.0f || (meanSigned < (float)emptyNoiseD && meanSigned > -(float)emptyNoiseD)) {
          g = 0;
        }
        Serial.println("========== EMPTY PAD (no egg) ==========");
        Serial.printf("Exact weight now:  %.2f g\n", g);
        Serial.printf("signed mean d=%.1f  |d| avg=%ld (min=%ld max=%ld p75=%ld)  n=%d\n",
                      meanSigned, avgAbs, lo, hi, p75, n);
        Serial.printf("egg sample floor dâ‰¥%ld  factor=%.4f  idle raw=%ld\n",
                      emptyNoiseD, factor, idleAdc);
        lastTareSpan = (hi > 500) ? 500 : hi;
        // Soft flicker must NOT lock out egg forever (was tareSuspect on hi>25).
        tareSuspect = false;
        if (g <= 0.05f) {
          Serial.println("OK ï¿½ empty is 0 g (tare locked)");
          if (hi >= 18) {
            Serial.println("NOTE: soft flicker spikes high ï¿½ eggs still weigh via type egg");
          }
          Serial.println("Zero quality: ready ï¿½ type egg with egg on pad");
        } else {
          Serial.println("NOT ZERO ï¿½ clear pad, wait 2s, type t! again");
        }
        Serial.println("========================================");
      }
    }
    Serial.println("NEXT: put egg on WOOD scale center, STILL, then type: egg");
    return;
  }
  if (line == "now" || line == "0" || line == "empty" || line == "wt") {
#if EGG_DEVKIT
    // Live exact weight â€” signed mean vs tare (empty â†’ ~0). Abs softRest is egg-only.
    if (scaleMotionBusy()) {
      Serial.println("Scale busy â€” wait, then type now");
      return;
    }
    servoPausePulses();
    delay(300);
    long z = emptyAdc != 0 ? emptyAdc : idleAdc;
    long buf[24];
    int n = 0;
    long peak = 0;
    long sumSigned = 0;
    for (int i = 0; i < 30 && n < 24; i++) {
      long a = 0;
      if (!readAdc(&a) || !hxRawOk(a)) {
        delay(40);
        continue;
      }
      long sd = a - z;
      long ad = (sd < 0) ? -sd : sd;
      if (ad > peak) peak = ad;
      sumSigned += sd;
      buf[n++] = ad;
      delay(45);
    }
    servoResumePulses();
    if (n < 5) {
      Serial.println("HX711 fail â€” check DT=P32 SCK=P33 3V3 GND");
      return;
    }
    float meanSigned = (float)sumSigned / (float)n;
    long dMed = softRestD(buf, n);
    long span = softSpanD(buf, n);
    long floorD = emptyNoiseD;
    if (floorD < 8) floorD = 8;
    float useF = (factor > 0.05f) ? factor : 0.35f;
    // Exact empty weight = signed mean (tare zero). Inside noise floor â†’ 0.00 g.
    float gExact = meanSigned / useF;
    bool looksEmpty = (meanSigned < (float)floorD && meanSigned > -(float)floorD) || (dMed <= floorD);
    if (looksEmpty) gExact = 0;
    else if (gExact < 0) gExact = -gExact;
    // Egg-style reading (abs rest) for when mass is on the pad.
    float gEgg = (float)dMed / useF;
    Serial.println();
    Serial.println("========== SCALE NOW ==========");
    Serial.printf("EXACT WEIGHT:  %.2f g\n", gExact);
    Serial.printf("signed mean d=%.1f  |d| rest=%ld  peak=%ld  span=%ld  n=%d\n",
                  meanSigned, dMed, peak, span, n);
    Serial.printf("tare raw=%ld  factor=%.4f  noise floor dâ‰¤%ld\n", z, factor, floorD);
    if (looksEmpty) {
      Serial.println("Pad EMPTY â€” exact weight is 0.00 g");
    } else if (gEgg < SMALL_MIN_G) {
      Serial.printf("Light load ~%.1fg (egg rest) â€” not a full egg yet\n", gEgg);
    } else {
      Serial.printf("Egg-style rest: %.1fg â†’ %s\n", gEgg, gradeOf(sizeClassOf(gEgg)).c_str());
    }
    Serial.println("================================");
#else
    Serial.println("now is DevKit only");
#endif
    return;
  }
  if (line == "r" || line == "R" || line == "test") {
    // Diagnostic: empty vs egg â€” if d barely moves, mount/cell not software.
    long sum = 0;
    int n = 0;
    long z = emptyAdc != 0 ? emptyAdc : idleAdc;
    for (int i = 0; i < 8; i++) {
      long adc = 0;
      if (readAdc(&adc) && hxRawOk(adc) && !hxStuck(adc)) {
        long d = adc - z;
        if (d < 0) d = -d;
        sum += d;
        n++;
      }
      delay(40);
    }
    if (n < 3) {
      Serial.println("HX711 fail â€” check DT=P32 SCK=P33 3V3 GND");
      return;
    }
    long d = sum / n;
    float grams = serialGramsFromD(d);
    Serial.println();
    Serial.println("========== SCALE TEST ==========");
    Serial.printf("avg d=%ld   grams=%.1f   factor=%.4f\n", d, grams, factor);
    if (d < 10) {
      Serial.println("â†’ EMPTY / weak bend (no egg or mount issue)");
    } else if (d < 12) {
      Serial.println("â†’ WEAK â€” little force on cell; check mount air-gap");
    } else {
      Serial.printf("â†’ OK signal for weigh (need dâ‰¥%ld)\n", EGG_SAMPLE_MIN_D);
    }
    Serial.println("Empty: type t then test | Egg on wood: type test again");
    Serial.println("================================");
    return;
  }
#endif
  if (line.startsWith("c") && line != "cam") {
    float known = 50;
    if (line.length() > 1) known = line.substring(1).toFloat();
    if (known < 5 || known > 500) known = 50;
#if EGG_DEVKIT
    // Optional fine-tune: c50 or c100 with a real known mass.
    if (known < 20.0f || known > 200.0f) {
      Serial.println("Use c50 or c100 with a real known weight on the pad");
      return;
    }
#endif
    if (!haveIdle) {
      Serial.println("Empty pad ? type t first, then put known weight, then c50");
      return;
    }
#if EGG_DEVKIT
    if (scaleMotionBusy()) {
      Serial.println("Scale busy (servo moving) â€” wait, then c50");
      return;
    }
#endif
    Serial.printf("Calibrating %.1fg ï¿½ keep reference STILL (no hands)ï¿½\n", known);
    Serial.println("1kg formula: scale_factor = raw_delta / known_grams");
    Serial.println("             grams        = raw_delta / scale_factor");
#if EGG_DEVKIT
    long peak = 0;
    long d = -1;
    long span = 0;
#if SCALE_ONLY
    // Use last settled bench reading (same egg you just matched on kitchen scale).
    if (scaleBenchLastD >= 8000L) {
      d = scaleBenchLastD;
      peak = d;
      Serial.printf("Using settled raw_d=%ld from live weight\n", d);
    }
#endif
    if (d < 0) {
      long savedCal = calRestD;
      calRestD = 0;
      d = sampleRestDelta(48, 1500UL, &peak);
      calRestD = savedCal;
    }
    if (d < 0) {
      Serial.printf("CAL fail ï¿½ few samples (peak=%ld). Hold still, type c70.4\n", peak);
      return;
    }
#else
    delay(1200);
    long dbuf[64];
    int dn = 0;
    long peak = 0;
    long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
    for (int i = 0; i < SCALE_READS; i++) {
      long adc = 0;
      if (!readAdc(&adc) || !hxRawOk(adc) || hxStuck(adc)) {
        delay(55);
        continue;
      }
      long dd = adc - zero;
      if (dd < 0) dd = -dd;
      if (dd > peak) peak = dd;
      if (dd >= 5 && dd <= 8000 && dn < 64) dbuf[dn++] = dd;
      delay(55);
    }
    if (dn < 8) {
      Serial.printf("CAL fail ï¿½ only %d samples (peak=%ld). Hold %.0fg STILL, c50\n", dn, peak, known);
      return;
    }
    long d = softCalD(dbuf, dn);
    long span = softTrimSpanD(dbuf, dn);
#endif
    // 1kg pad bend is ~30kï¿½60k counts; old d>8000 blocked real c70.4 cal.
#if LOAD_CELL_KG == 1
    if (d < 5 || d > 200000L) {
#else
    if (d < 5 || d > 8000) {
#endif
      Serial.printf("CAL fail ï¿½ d=%ld (peak=%ld). Rest %.0fg gently, retry c70.4\n", d, peak, known);
      return;
    }
    if (d < 8) {
      Serial.printf("CAL REJECTED d=%ld ï¿½ signal too weak for %.0fg\n", d, known);
      Serial.println("Check mount/wiring/A+/A-");
      return;
    }
    if (d < 18) {
      Serial.printf("WARNING: soft cal d=%ld ï¿½ stiffen mount for better egg accuracy\n", d);
    }
    // |d| / known ? positive factor. Signed wiring is handled by abs(raw-baseline).
    // If your cell reads inverted, tare still works; factor stays positive and valid.
    factor = (float)d / known;
    if (factor < 0) factor = -factor;  // retain magnitude if a signed d is ever used
    if (factor < FACTOR_MIN) factor = FACTOR_MIN;
    if (factor > FACTOR_MAX) factor = FACTOR_MAX;
    gPerCount = 1.0f / factor;
#if EGG_DEVKIT
    calRestD = d;
    calKnownG = known;
    calIsSoftAuto = false;
    calLivePending = false;
#endif
    scale.set_scale(factor);
    saveFactor();
    float shown = serialGramsFromD(d);
    Serial.println("========== CALIBRATION OK ==========");
    Serial.printf("Known weight:        %.1f g\n", known);
    Serial.printf("Rest delta (d):      %ld\n", d);
    Serial.printf("factor = d/known:    %.6f\n", factor);
    Serial.printf("Readback:            %.1f g\n", shown);
    Serial.println("Formula: egg_g = |raw - baseline| / factor");
#if EGG_DEVKIT
    {
      float errPct = pctErrorG(shown, known);
      Serial.printf("%% error:             %.2f %%\n", errPct);
      (void)span;
      if (errPct > 2.0f) Serial.println("WARNING: %%error > 2% ï¿½ repeat c50 with still reference");
    }
#endif
    Serial.println("Sizes: S50-55 M55-60 L60-70 J70-85");
    Serial.println("NEXT: remove weight ? t ? put egg on pad (auto weigh)");
    Serial.println("====================================");
    needIdlePrint = false;
    idleShownOk = true;
    eggSession = false;
    eggSessionAt = 0;
    eggSeenHits = 0;
    weightShown = false;
    eggResultPrinted = false;
    announceEggRemoved = false;
  }
}

void handleSerial() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    serialAt = millis();
    if (c == '\r') continue;
    if (c == '\n') {
      runSerialLine(serialBuf);
      serialBuf = "";
      return;
    }
    if (serialBuf.length() < 96) serialBuf += c;
  }
  if (serialBuf.length() > 0 && millis() - serialAt > 90) {
    runSerialLine(serialBuf);
    serialBuf = "";
  }
}

static const char* STREAM_TYPE = "multipart/x-mixed-replace;boundary=123456789000000000000987654321";
static const char* STREAM_B = "\r\n--123456789000000000000987654321\r\n";
static const char* STREAM_P = "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";
static const char INDEX_HTML[] =
  "<html><head><title>Egg camera</title></head>"
  "<body style='margin:0;background:#111'>"
  "<img src='/mjpeg' style='width:100vw;height:100vh;object-fit:contain;background:#000;display:block'>"
  "</body></html>";

struct JpgSink {
  uint8_t* buf;
  size_t cap;
  size_t len;
};

static size_t jpgWrite(void* arg, size_t index, const void* data, size_t len) {
  JpgSink* s = (JpgSink*)arg;
  if (!data || !len) return 1;
  if (index + len > s->cap) return 0;
  memcpy(s->buf + index, data, len);
  if (index + len > s->len) s->len = index + len;
  return len;
}

static uint8_t* scaleBuf = NULL;
static size_t scaleCap = 0;
static uint8_t* encBuf = NULL;
static uint8_t* holdBuf = NULL;
static const size_t kJpgCap = 180 * 1024;

static bool ensureJpgBufs() {
  if (!encBuf) {
    encBuf = (uint8_t*)heap_caps_malloc(kJpgCap, MALLOC_CAP_8BIT | MALLOC_CAP_SPIRAM);
    if (!encBuf) encBuf = (uint8_t*)malloc(kJpgCap);
  }
  if (!holdBuf) {
    holdBuf = (uint8_t*)heap_caps_malloc(kJpgCap, MALLOC_CAP_8BIT | MALLOC_CAP_SPIRAM);
    if (!holdBuf) holdBuf = (uint8_t*)malloc(kJpgCap);
  }
  return encBuf && holdBuf;
}

// About 320x240 from the wide frame, so the JPEG finishes before the egg moves on.
static bool shrinkYuv(const camera_fb_t* fb, camera_fb_t* out) {
  *out = *fb;
  // QVGA is already small â€” shrinking it wastes time. Only downscale bigger frames.
  if (!fb || fb->format != PIXFORMAT_YUV422 || fb->width <= 320 || fb->height <= 240) return false;
  int ow = (fb->width * 2) / 5;
  ow &= ~1;
  int oh = (fb->height * 2) / 5;
  int opairs = ow / 2;
  if (opairs < 1 || oh < 1) return false;
  size_t need = (size_t)opairs * 4 * (size_t)oh;
  if (!scaleBuf || scaleCap < need) {
    if (scaleBuf) free(scaleBuf);
    scaleBuf = (uint8_t*)heap_caps_malloc(need, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!scaleBuf) scaleBuf = (uint8_t*)malloc(need);
    scaleCap = scaleBuf ? need : 0;
  }
  if (!scaleBuf) return false;
  size_t stride = (size_t)fb->width * 2;
  int maxPair = fb->width / 2 - 1;
  for (int y = 0; y < oh; y++) {
    int sy = (y * 5) / 2;
    if (sy >= fb->height) sy = fb->height - 1;
    const uint8_t* src = fb->buf + (size_t)sy * stride;
    uint8_t* dst = scaleBuf + (size_t)y * (size_t)opairs * 4;
    for (int p = 0; p < opairs; p++) {
      int sp = (p * 5) / 2;
      if (sp > maxPair) sp = maxPair;
      const uint8_t* s = src + (size_t)sp * 4;
      dst[0] = s[0];
      dst[1] = s[1];
      dst[2] = s[2];
      dst[3] = s[3];
      dst += 4;
    }
  }
  out->buf = scaleBuf;
  out->len = need;
  out->width = opairs * 2;
  out->height = oh;
  return true;
}

static bool jpegHasEoi(const uint8_t* p, size_t n) {
  if (!p || n < 4) return false;
  size_t start = (n > 24) ? (n - 24) : 0;
  for (size_t i = start; i + 1 < n; i++) {
    if (p[i] == 0xFF && p[i + 1] == 0xD9) return true;
  }
  return false;
}

// fmt2jpg_cb() uses standard 1..100 JPEG quality (higher = sharper).
static int camSoftJpegQNow() {
  if (farmBackendIsHttps()) return CAM_SOFT_JPEG_Q_TUNNEL;
  int q = CAM_SOFT_JPEG_Q - (int)camSoftQDegrade;
  return (q < 50) ? 50 : q;
}

// Allocate soft-JPEG work buffer ONLY when a non-HW-JPEG fallback sensor (e.g. GC2145)
// is active. OV5640 produces hardware JPEG directly, so skipping this saves 16-48KB.
static bool camSoftJpgWorkEnsure() {
  if (!camSkipHwJpeg && camSensorKind == CAM_SENSOR_OV5640) {
    if (camSoftJpgWork) {
      free(camSoftJpgWork);
      camSoftJpgWork = nullptr;
      camSoftJpgWorkCap = 0;
    }
    return true;
  }
  const bool havePsram = psramFound() && ESP.getPsramSize() >= 1024UL * 1024UL;
  const size_t need = havePsram ? CAM_SOFT_JPG_WORK_PSRAM : 8192;
  if (camSoftJpgWork && camSoftJpgWorkCap >= need) return true;
  if (camSoftJpgWork) {
    free(camSoftJpgWork);
    camSoftJpgWork = nullptr;
    camSoftJpgWorkCap = 0;
  }
  if (havePsram) {
    const size_t wantPs[] = { CAM_SOFT_JPG_WORK_PSRAM, 32768, CAM_SOFT_JPG_WORK_BYTES };
    for (size_t i = 0; i < sizeof(wantPs) / sizeof(wantPs[0]); i++) {
      uint8_t* p =
        (uint8_t*)heap_caps_malloc(wantPs[i], MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
      if (p) {
        camSoftJpgWork = p;
        camSoftJpgWorkCap = wantPs[i];
        Serial.printf("CAM soft-JPG work buf=%u (PSRAM)\n", (unsigned)wantPs[i]);
        return true;
      }
    }
  }
  const size_t want[] = { CAM_SOFT_JPG_WORK_BYTES, 12288, 8192 };
  for (size_t i = 0; i < sizeof(want) / sizeof(want[0]); i++) {
    uint8_t* p =
      (uint8_t*)heap_caps_malloc(want[i], MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    if (!p) p = (uint8_t*)malloc(want[i]);
    if (p) {
      camSoftJpgWork = p;
      camSoftJpgWorkCap = want[i];
      Serial.printf("CAM soft-JPG work buf=%u\n", (unsigned)want[i]);
      return true;
    }
  }
  Serial.println("CAM soft-JPG work buf FAILED");
  return false;
}

static volatile bool camSoftJpgOverflow = false;

static size_t camSoftJpgCb(void* /*arg*/, size_t index, const void* data, size_t len) {
  if (!camSoftJpgWork || !data || len == 0) return 0;
  if (index + len > camSoftJpgWorkCap) {
    camSoftJpgOverflow = true;
    return 0;  // hard stop: prevent partial/truncated JPEG from publishing
  }
  memcpy(camSoftJpgWork + index, data, len);
  size_t endPos = index + len;
  if (endPos > camSoftJpgWorkLen) camSoftJpgWorkLen = endPos;
  return len;
}

// GC2145: never JPEG-encode YUV directly — wrong UV -> olive/mustard blotches.
// RGB565 encodes in-place via fmt2jpg_cb into a prealloc buffer (fmt2jpg's
// internal ~64KB malloc dies on DRAM-only boards -> jpg=0 forever).
// For M21-45 VGA (640x480 full wide FOV), 2x downsample to 320x240 before soft-JPEG
// so we keep the full unzoomed wide FOV while boosting encode speed ~5-6x (1.7 -> ~10 FPS).
static uint16_t* camSoftHalfBuf = nullptr;
static size_t camSoftHalfCap = 0;

static bool camSoftJpegRgb(camera_fb_t** fbPtr, uint8_t** outJpg, size_t* outLen) {
  camera_fb_t* fb = fbPtr ? *fbPtr : NULL;
  if (!fb || !fb->buf || fb->width < 16 || fb->height < 16 || !outJpg || !outLen) {
    return false;
  }
  *outJpg = NULL;
  *outLen = 0;
  const int softQ = camSoftJpegQNow();
  if (!camSoftJpgWorkEnsure()) return false;

  bool ok = false;
  camSoftJpgWorkLen = 0;
  camSoftJpgOverflow = false;
  if (fb->format == PIXFORMAT_RGB565) {
    const uint8_t* encSrc = fb->buf;
    size_t encLen = fb->len;
    int encW = fb->width;
    int encH = fb->height;
    bool fbReturnedEarly = false;
    if (fb->width >= 640 && fb->height >= 480) {
      // Fast 32-bit 2x downsample 640x480 -> 320x240, then immediately return the DMA
      // framebuffer so the sensor captures the next frame in parallel while CPU encodes JPEG.
      const int ow = fb->width >> 1;
      const int oh = fb->height >> 1;
      size_t needBytes = (size_t)ow * (size_t)oh * 2u;
      if (!camSoftHalfBuf || camSoftHalfCap < needBytes) {
        if (camSoftHalfBuf) free(camSoftHalfBuf);
        camSoftHalfBuf = (uint16_t*)heap_caps_malloc(needBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!camSoftHalfBuf) camSoftHalfBuf = (uint16_t*)malloc(needBytes);
        camSoftHalfCap = camSoftHalfBuf ? needBytes : 0;
      }
      if (camSoftHalfBuf) {
        const uint32_t* src32 = (const uint32_t*)fb->buf;
        const int srcW32 = fb->width >> 1;  // 2 pixels per uint32_t
        for (int y = 0; y < oh; y++) {
          const uint32_t* row32 = src32 + (size_t)(y << 1) * (size_t)srcW32;
          uint16_t* dst = camSoftHalfBuf + (size_t)y * (size_t)ow;
          for (int x = 0; x < ow; x++) {
            dst[x] = (uint16_t)(row32[x] & 0xFFFFu);
          }
        }
        encSrc = (const uint8_t*)camSoftHalfBuf;
        encLen = needBytes;
        encW = ow;
        encH = oh;
        // Release DMA buffer BEFORE slow software JPEG encode to pipeline capture + encode.
        esp_camera_fb_return(fb);
        *fbPtr = NULL;
        fb = NULL;
        fbReturnedEarly = true;
      }
    }
    (void)fbReturnedEarly;
    ok = fmt2jpg_cb((uint8_t*)encSrc, encLen, encW, encH, PIXFORMAT_RGB565,
                    softQ, camSoftJpgCb, nullptr);
  } else {
    size_t rgbLen = (size_t)fb->width * (size_t)fb->height * 3u;
    uint8_t* rgb =
      (uint8_t*)heap_caps_malloc(rgbLen, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!rgb) rgb = (uint8_t*)malloc(rgbLen);
    if (!rgb) return false;
    ok = fmt2rgb888(fb->buf, fb->len, fb->format, rgb);
    if (ok) {
      camSoftJpgWorkLen = 0;
      ok = fmt2jpg_cb(rgb, rgbLen, fb->width, fb->height, PIXFORMAT_RGB888,
                      softQ, camSoftJpgCb, nullptr);
    }
    free(rgb);
  }
  if (!ok || camSoftJpgOverflow || camSoftJpgWorkLen < 200 ||
      !jpegHasEoi(camSoftJpgWork, camSoftJpgWorkLen)) {
    if (camSoftJpgOverflow) {
      Serial.printf("CAM soft-JPG buffer overflow (>%u bytes) at Q=%d — stepping Q down\n",
                    (unsigned)camSoftJpgWorkCap, softQ);
      if (camSoftQDegrade < 16) camSoftQDegrade += 4;
    }
    return false;
  }
  uint8_t* copy =
    (uint8_t*)heap_caps_malloc(camSoftJpgWorkLen, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!copy) copy = (uint8_t*)malloc(camSoftJpgWorkLen);
  if (!copy) return false;
  memcpy(copy, camSoftJpgWork, camSoftJpgWorkLen);
  *outJpg = copy;
  *outLen = camSoftJpgWorkLen;
  return true;
}

static void camPublishTask(void*) {
  camState = 7;
  static int camFailStreak = 0;
  static uint32_t encCount = 0;
  static uint32_t encMsSum = 0;
  static uint32_t diagAt = 0;
  // Let the sensor produce a few frames before the first encode.
  vTaskDelay(pdMS_TO_TICKS(250));
  diagAt = millis();
  for (;;) {
    // NEVER skip encode while TLS is busy ï¿½ that froze the live picture.
    // Keep filling the JPEG ring; push task owns the socket.
    if (!cameraOn || camReiniting) {
      vTaskDelay(pdMS_TO_TICKS(40));
      continue;
    }
    int64_t t0 = esp_timer_get_time();
    camera_fb_t* fb = esp_camera_fb_get();
    if (!fb || !fb->buf || fb->len < 200 || fb->width < 16 || fb->height < 16) {
      if (fb) esp_camera_fb_return(fb);
      camState = 1;
      camFailStreak++;
      camStreamErrs++;
      camCaptureErr++;
      camSetLastError(fb ? "invalid/empty frame buffer" : "esp_camera_fb_get NULL");
      if (camFailStreak >= 40) {
        Serial.println("cam fb fail streak - request re-init");
        cameraOn = false;  // serviceCamKeepAlive will re-init
        camFailStreak = 0;
      }
      vTaskDelay(pdMS_TO_TICKS(15));
      continue;
    }
    camActualW = (uint16_t)fb->width;
    camActualH = (uint16_t)fb->height;
    // Reject truncated buffers (frame2jpg crashes / color-glitch JPEGs).
    const bool isHwJpeg = (fb->format == PIXFORMAT_JPEG);
    if (fb->format == PIXFORMAT_YUV422 || fb->format == PIXFORMAT_RGB565) {
      size_t need = (size_t)fb->width * (size_t)fb->height * 2u;
      if (fb->len < need) {
        esp_camera_fb_return(fb);
        camState = 3;
        camFailStreak++;
        camStreamErrs++;
        camCaptureErr++;
        camSetLastError("truncated raw frame");
        vTaskDelay(pdMS_TO_TICKS(15));
        continue;
      }
    }
    // Sample brightness now; apply AEC only AFTER fb_return (avoid SCCB during active DMA).
    const int adaptBright = camSampleBrightLuma(fb);

    uint8_t* outJpg = NULL;
    size_t outLen = 0;
    bool ok = false;

    if (isHwJpeg && fb->buf[0] == 0xFF && fb->buf[1] == 0xD8) {
      if (!jpegHasEoi(fb->buf, fb->len)) {
        // Truncated / glitch JPEG - do not push to laptop.
        esp_camera_fb_return(fb);
        camState = 4;
        camFailStreak++;
        camStreamErrs++;
        camCaptureErr++;
        camSetLastError("truncated JPEG (missing EOI)");
        vTaskDelay(pdMS_TO_TICKS(10));
        continue;
      }
      // Copy JPEG ring in PSRAM when possible - free the sensor buffer ASAP.
      outJpg = (uint8_t*)heap_caps_malloc(fb->len, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
      if (!outJpg) outJpg = (uint8_t*)malloc(fb->len);
      if (outJpg) {
        memcpy(outJpg, fb->buf, fb->len);
        outLen = fb->len;
        ok = true;
        camState = 0;
        camCaptureOk++;
      } else {
        camState = 2;
        camStreamErrs++;
        camCaptureErr++;
        camSetLastError("JPEG ring alloc OOM");
      }
    } else {
      // Soft JPEG fallback (legacy GC2145 only).
      ok = camSoftJpegRgb(&fb, &outJpg, &outLen);
      if (!ok) {
        if (outJpg) {
          free(outJpg);
          outJpg = NULL;
        }
        camState = 3;
        camHeap = ESP.getFreeHeap();
        camPsram = ESP.getFreePsram();
        camFailStreak++;
        camStreamErrs++;
        camCaptureErr++;
        camSetLastError("soft JPEG encode fail");
      } else {
        camState = 0;
        camCaptureOk++;
      }
    }
    // Always return the DMA buffer before SCCB / Wi‑Fi / ring swap (if not already returned early).
    if (fb) {
      esp_camera_fb_return(fb);
      fb = NULL;
    }
    camAdaptEggExposureFromBright(adaptBright);

    if (ok && outJpg && camJpgLock && xSemaphoreTake(camJpgLock, pdMS_TO_TICKS(30)) == pdTRUE) {
      uint8_t* old = camJpg;
      camJpg = outJpg;
      camJpgLen = outLen;
      camJpgSeq++;
      camJpgOkAt = millis();
      camFailStreak = 0;
      // Free previous ring under lock so push/stream never see a dangling ptr.
      if (old) free(old);
      xSemaphoreGive(camJpgLock);
      outJpg = NULL;
    }
    if (outJpg) free(outJpg);

#if !EGG_DEVKIT && CAM_PUSH_ENABLE
    // Fallback only if dedicated push task could not start â€” rare, slow, so
    // encode/:81 stay usable. Prefer camPushTask (started before camera init).
    if (!camPushRunning) {
      static uint32_t lastInlinePush = 0;
      if (!wifiSwitching && WiFi.status() == WL_CONNECTED && camJpgLen >= 200 && strlen(activeBackend) > 0 && camJpgSeq != camJpgPushed && millis() - lastInlinePush >= 2000UL) {
        lastInlinePush = millis();
        int pr = postFrame();
        if (pr == 0) { /* ok */
        } else if (pr != -2) camStreamErrs++;
        Serial.printf("CAM push fallback http=%d pushed=%u (no push task)\n",
                      pr, (unsigned)camJpgPushed);
      }
    }
#endif

    uint32_t encMs = (uint32_t)((esp_timer_get_time() - t0) / 1000LL);
    camLastEncMs = encMs;
    encCount++;
    encMsSum += encMs;
    if (millis() - diagAt >= CAM_DIAG_MS) {
      uint32_t span = millis() - diagAt;
      if (span < 1) span = 1;
      camEncFpsX10 = (encCount * 10000UL) / span;
      // Adaptive soft-JPEG safety valve: start sharp (Q20), but if three
      // consecutive 2s windows run below 3.5 FPS on LAN, relax to Q26 once.
      // This protects MJPEG smoothness without any fake sharpening or resizing.
      if (!isHwJpeg && !farmBackendIsHttps() && camSoftQDegrade == 0) {
        static uint8_t slowWindows = 0;
        if (camEncFpsX10 > 0 && camEncFpsX10 < 35 && camFailStreak == 0) {
          if (++slowWindows >= 3) {
            int drop = CAM_SOFT_JPEG_Q - CAM_SOFT_JPEG_Q_DEGRADE;
            camSoftQDegrade = (uint8_t)(drop > 0 ? drop : 0);
            slowWindows = 0;
            Serial.printf("CAM soft Q %d -> %d (keep Live smooth)\n",
                          (int)CAM_SOFT_JPEG_Q, camSoftJpegQNow());
          }
        } else if (camEncFpsX10 >= 60) {
          slowWindows = 0;
        }
      }
      uint32_t avgMs = encCount ? (encMsSum / encCount) : 0;
      Serial.printf(
        "CAM diag pid=0x%04x(%s) res=%s(%ux%u) q=%d enc_fps=%.1f mjpeg_fps=%.1f enc_ms=%u "
        "jpg=%u seq=%u ok=%u pushed=%u err=%u state=%d heap=%u psram=%u rssi=%d wifi_dc=%u\n",
        (unsigned)camSensorPid, camSensorName(), camProfileName(camLiveSize),
        (unsigned)camActualW, (unsigned)camActualH, (int)CAM_JPEG_QUALITY,
        camEncFpsX10 / 10.0f, camMjpegFpsX10 / 10.0f, (unsigned)avgMs, (unsigned)camJpgLen,
        (unsigned)camJpgSeq, (unsigned)camCaptureOk, (unsigned)camJpgPushed,
        (unsigned)camStreamErrs, camState,
        (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getFreePsram(),
        (int)WiFi.RSSI(), (unsigned)wifiDisconnectCount);
      encCount = 0;
      encMsSum = 0;
      diagAt = millis();
    }

    // OOM / soft-JPG fail: do NOT tear down the sensor ï¿½ re-init on DRAM-only
    // GC2145 fragments further and panics (InstrFetchProhibited). Back off instead.
    if (camFailStreak >= 50) {
      size_t largest =
        heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
      if (largest < 20480 || !psramFound()) {
        Serial.printf("cam encode fail streak ï¿½ hold (largest_int=%u)\n",
                      (unsigned)largest);
        camFailStreak = 0;
        vTaskDelay(pdMS_TO_TICKS(250));
      } else {
        Serial.println("cam encode fail streak ï¿½ request re-init");
        cameraOn = false;
        camFailStreak = 0;
      }
    }
    // Always yield at least 10ms on fb=1 high-res modes (5ms on fb=2) so Core 1
    // FreeRTOS Idle/WDT never resets during XGA/HD/SXGA/UXGA captures.
    {
      uint32_t targetGap = isHwJpeg ? CAM_PUBLISH_GAP_JPEG_MS : CAM_PUBLISH_GAP_MS;
      uint32_t minYield = (camFbCount <= 1) ? 12UL : 5UL;
      if (targetGap < minYield) targetGap = minYield;
      uint32_t waitMs = (encMs < targetGap) ? (targetGap - encMs) : minYield;
      if (waitMs < minYield) waitMs = minYield;
      vTaskDelay(pdMS_TO_TICKS(waitMs));
    }
  }
}

#if !EGG_DEVKIT && CAM_PUSH_ENABLE
static void camPushTask(void*) {
  camPushRunning = true;
  static uint32_t pushOk = 0;
  static uint32_t pushBusy = 0;
  static uint32_t pushDiagAt = 0;
  static int lastPr = 0;
  Serial.printf("CAM push task up core=%d stack_hwm=%u via=%s\n",
                xPortGetCoreID(), (unsigned)uxTaskGetStackHighWaterMark(NULL),
                farmBackendIsHttps() ? "tunnel" : "lan");
  pushDiagAt = millis();
  for (;;) {
    // CRITICAL: When the farm laptop is actively streaming :81/mjpeg or pulling :82/jpg
    // directly on LAN, pause redundant POST /api/frame uploads (both LAN and tunnel) so
    // the ESP32-CAM never transmits every SVGA frame twice over 2.4 GHz Wi-Fi.
    if (camLastLanServeAt != 0 &&
        (uint32_t)(millis() - camLastLanServeAt) < 3500UL) {
      vTaskDelay(pdMS_TO_TICKS(50));
      continue;
    }
    if (!wifiSwitching && cameraOn && WiFi.status() == WL_CONNECTED && camJpgLen >= 200 && strlen(activeBackend) > 0 && camJpgSeq != camJpgPushed) {
      int pr = postFrame();
      lastPr = pr;
      if (pr == 0) pushOk++;
      else if (pr == -2) pushBusy++;
      else camStreamErrs++;
      // Pace ~7 FPS on HTTPS tunnel (3 Mbps high-quality safe) and fast on LAN.
      uint32_t gap = farmBackendIsHttps() ? 140UL : (uint32_t)CAM_LIVE_PUSH_MS;
      if (pr == -2) gap = 1;
      else if (pr != 0) gap = farmBackendIsHttps() ? 220UL : (uint32_t)CAM_LIVE_PUSH_MAX_MS;
      if (millis() - pushDiagAt >= CAM_DIAG_MS) {
        uint32_t span = millis() - pushDiagAt;
        if (span < 1) span = 1;
        camPushFpsX10 = (pushOk * 10000UL) / span;
        Serial.printf(
          "CAM push_fps=%.1f http_last=%d jpg=%u pushed=%u busy=%u via=%s\n",
          camPushFpsX10 / 10.0f, lastPr, (unsigned)camJpgLen,
          (unsigned)camJpgPushed, (unsigned)pushBusy,
          farmBackendIsHttps() ? "tunnel" : "lan");
        pushOk = 0;
        pushBusy = 0;
        pushDiagAt = millis();
      }
      vTaskDelay(pdMS_TO_TICKS(gap));
      continue;
    }
    vTaskDelay(pdMS_TO_TICKS(CAM_LIVE_PUSH_MS));
  }
}

// Start AFTER camera DMA is claimed (call from camBootTask / keep-alive).
static void camPushStartEarly() {
  static bool started = false;
  static uint32_t lastFailLog = 0;
  if (started || camPushRunning) return;
  if (!camJpgLock) camJpgLock = xSemaphoreCreateMutex();
  // DRAM-only: LAN HTTP POST fits in ~6ï¿½8KB. Fat stacks steal the only
  // contiguous block and then soft-JPG / push both starve.
  const bool dramOnly = !(psramFound() && ESP.getPsramSize() >= 1024UL * 1024UL);
  const uint32_t stacksDram[CAM_PUSH_STACK_TRIES] = { 12288, 10240, 8192, 6144, 4096 };
  const uint32_t stacksPsram[CAM_PUSH_STACK_TRIES] = { 28672, 24576, 20480, 16384, 12288 };
  const uint32_t* stacks = dramOnly ? stacksDram : stacksPsram;
  size_t largest =
    heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  for (int i = 0; i < CAM_PUSH_STACK_TRIES; i++) {
    BaseType_t ok =
      xTaskCreatePinnedToCore(camPushTask, "campush", stacks[i], NULL, 2, NULL, 0);
    if (ok == pdPASS) {
      started = true;
      Serial.printf("CAM push task created stack=%u largest_int=%u\n",
                    (unsigned)stacks[i], (unsigned)largest);
      return;
    }
  }
  // Keep-alive retries this every ~1.5s ï¿½ log once per 10s, not a flood.
  if (millis() - lastFailLog >= 10000UL) {
    lastFailLog = millis();
    Serial.printf("CAM push task FAILED largest_int=%u free=%u\n",
                  (unsigned)largest, (unsigned)ESP.getFreeHeap());
  }
}
#endif

static void camPublishStart() {
  if (!camJpgLock) camJpgLock = xSemaphoreCreateMutex();
  static bool encStarted = false;
  if (encStarted) return;
  camSoftJpgWorkEnsure();
  // DRAM-only QQVGA soft encode: jpge via callback ï¿½ 12ï¿½16KB stack is enough.
  // Old 32ï¿½40KB stacks left largest_intï¿½3KB ? push dead + to_jpg malloc fail.
  const bool dramOnly = !(psramFound() && ESP.getPsramSize() >= 1024UL * 1024UL);
  const uint32_t stacksDram[] = { 16384, 12288, 10240, 8192 };
  const uint32_t stacksPsram[] = { 40960, 32768, 28672, 24576, 20480 };
  const uint32_t* stacks = dramOnly ? stacksDram : stacksPsram;
  const int nStacks = dramOnly ? 4 : 5;
  size_t largest =
    heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  for (int i = 0; i < nStacks; i++) {
    BaseType_t ok =
      xTaskCreatePinnedToCore(camPublishTask, "camjpg", stacks[i], NULL, 1, NULL, 1);
    if (ok == pdPASS) {
      encStarted = true;
      Serial.printf(
        "CAM encode task ok stack=%u (push separate) largest_int=%u\n",
        (unsigned)stacks[i], (unsigned)largest);
      return;
    }
  }
  Serial.printf("CAM encode task FAILED largest_int=%u free=%u\n",
                (unsigned)largest, (unsigned)ESP.getFreeHeap());
}

static esp_err_t index_handler(httpd_req_t* req) {
  httpd_resp_set_type(req, "text/html");
  return httpd_resp_send(req, INDEX_HTML, HTTPD_RESP_USE_STRLEN);
}

static esp_err_t jpg_handler(httpd_req_t* req) {
  uint8_t* copy = NULL;
  size_t len = 0;
  if (camJpgLock && xSemaphoreTake(camJpgLock, pdMS_TO_TICKS(80)) == pdTRUE) {
    if (camJpg && camJpgLen >= 200 && camJpg[0] == 0xFF && camJpg[1] == 0xD8) {
      // Prefer PSRAM so high-res UXGA/5MP snapshots never exhaust internal DRAM.
      copy = (uint8_t*)heap_caps_malloc(camJpgLen, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
      if (!copy) copy = (uint8_t*)malloc(camJpgLen);
      if (copy) {
        memcpy(copy, camJpg, camJpgLen);
        len = camJpgLen;
        camJpgTaken = camJpgSeq;
      }
    }
    xSemaphoreGive(camJpgLock);
  }
  if (!copy) {
    char msg[48];
    snprintf(msg, sizeof(msg), "nojpeg %d h=%u p=%u", camState, (unsigned)camHeap, (unsigned)camPsram);
    httpd_resp_set_type(req, "text/plain");
    httpd_resp_send(req, msg, HTTPD_RESP_USE_STRLEN);
    return ESP_OK;
  }
  httpd_resp_set_type(req, "image/jpeg");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  esp_err_t r = httpd_resp_send(req, (const char*)copy, len);
  free(copy);
  if (r == ESP_OK) camLastLanServeAt = millis();
  jpgServed++;
  lastJpgBytes = (uint32_t)len;
  return r;
}

static void camApplyEggExposure(sensor_t* s);

// One-shot 1024x768 XGA egg capture (OV5640 + PSRAM) while keeping live /mjpeg at SVGA.
// Lowered from UXGA (1600x1200) for faster capture & lower heat; falls back to SVGA if unavailable.
static esp_err_t capture_uxga_handler(httpd_req_t* req) {
  uint8_t* copy = NULL;
  size_t len = 0;
  bool usedHighRes = false;

  if (cameraOn && !camReiniting && !camInitBusy &&
      camSensorKind == CAM_SENSOR_OV5640 && !camSkipHwJpeg &&
      psramFound() && ESP.getPsramSize() >= 2UL * 1024UL * 1024UL) {
    sensor_t* s = esp_camera_sensor_get();
    if (s && s->set_framesize) {
      camReiniting = true;
      vTaskDelay(pdMS_TO_TICKS(60));  // let camPublishTask release any active fb
      framesize_t prevSize = camLiveSize;
      if (s->set_framesize(s, FRAMESIZE_XGA) == 0) {
        if (s->set_quality) s->set_quality(s, camHwQuality);
        camApplyEggExposure(s);
        // Drop 2 settle frames so exposure/AWB lock cleanly at 1024x768 before capturing.
        for (int i = 0; i < 2; i++) {
          camera_fb_t* drop = esp_camera_fb_get();
          if (drop) esp_camera_fb_return(drop);
          vTaskDelay(pdMS_TO_TICKS(25));
        }
        camera_fb_t* fb = esp_camera_fb_get();
        if (fb && fb->buf && fb->format == PIXFORMAT_JPEG &&
            fb->len >= 200 && fb->buf[0] == 0xFF && fb->buf[1] == 0xD8 &&
            jpegHasEoi(fb->buf, fb->len)) {
          copy = (uint8_t*)heap_caps_malloc(fb->len, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
          if (!copy) copy = (uint8_t*)malloc(fb->len);
          if (copy) {
            memcpy(copy, fb->buf, fb->len);
            len = fb->len;
            usedHighRes = true;
          }
        }
        if (fb) esp_camera_fb_return(fb);
        // Restore live SVGA stream and re-assert OV5640 exposure/metering registers.
        s->set_framesize(s, prevSize);
        if (s->set_quality) s->set_quality(s, camHwQuality);
        camApplyEggExposure(s);
      }
      camReiniting = false;
    }
  }

  if (!copy) {
    return jpg_handler(req);
  }
  httpd_resp_set_type(req, "image/jpeg");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  httpd_resp_set_hdr(req, "X-Egg-Capture-Res", usedHighRes ? "1024x768" : "800x600");
  esp_err_t r = httpd_resp_send(req, (const char*)copy, len);
  free(copy);
  if (r == ESP_OK) camLastLanServeAt = millis();
  jpgServed++;
  lastJpgBytes = (uint32_t)len;
  return r;
}

static esp_err_t stream_handler(httpd_req_t* req) {
  httpd_resp_set_type(req, STREAM_TYPE);
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  int sock = httpd_req_to_sockfd(req);
  if (sock >= 0) {
    int one = 1;
    setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
  }
  uint8_t* localCopy = NULL;
  size_t localCopyCap = 0;
  uint32_t seen = 0;
  uint32_t mjpegFrames = 0;
  uint32_t mjpegWinAt = millis();
  char hdr[80];
  while (true) {
    int fd = httpd_req_to_sockfd(req);
    if (fd >= 0) {
      fd_set fds;
      FD_ZERO(&fds);
      FD_SET(fd, &fds);
      struct timeval tv = { 0, 0 };
      if (select(fd + 1, &fds, NULL, NULL, &tv) > 0) {
        char peek;
        if (recv(fd, &peek, 1, MSG_DONTWAIT) == 0) break;
      }
    } else break;
    if (camReiniting) {
      vTaskDelay(pdMS_TO_TICKS(20));
      continue;
    }
    uint8_t* copy = NULL;
    size_t len = 0;
    if (camJpgLock && xSemaphoreTake(camJpgLock, pdMS_TO_TICKS(15)) == pdTRUE) {
      if (camJpg && camJpgLen >= 200 && camJpg[0] == 0xFF && camJpg[1] == 0xD8 && camJpgSeq != seen) {
        if (!localCopy || localCopyCap < camJpgLen) {
          if (localCopy) free(localCopy);
          size_t allocSz = camJpgLen + 4096;
          localCopy = (uint8_t*)heap_caps_malloc(allocSz, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
          if (!localCopy) localCopy = (uint8_t*)malloc(allocSz);
          localCopyCap = localCopy ? allocSz : 0;
        }
        if (localCopy) {
          memcpy(localCopy, camJpg, camJpgLen);
          copy = localCopy;
          len = camJpgLen;
          seen = camJpgSeq;
          camJpgTaken = seen;
        }
      }
      xSemaphoreGive(camJpgLock);
    }
    if (!copy) {
      vTaskDelay(pdMS_TO_TICKS(2));
      continue;
    }
    int n = snprintf(hdr, sizeof(hdr), STREAM_P, (unsigned)len);
    esp_err_t err = httpd_resp_send_chunk(req, STREAM_B, strlen(STREAM_B));
    if (err == ESP_OK) err = httpd_resp_send_chunk(req, hdr, n);
    if (err == ESP_OK) err = httpd_resp_send_chunk(req, (const char*)copy, len);
    if (err != ESP_OK) break;
    camLastLanServeAt = millis();
    mjpegFrames++;
    uint32_t nowMs = millis();
    if (nowMs - mjpegWinAt >= 2000UL) {
      uint32_t span = nowMs - mjpegWinAt;
      if (span < 1) span = 1;
      camMjpegFpsX10 = (mjpegFrames * 10000UL) / span;
      mjpegFrames = 0;
      mjpegWinAt = nowMs;
    }
    vTaskDelay(pdMS_TO_TICKS(1));  // feed FreeRTOS scheduler / prevent WDT starvation
  }
  if (localCopy) free(localCopy);
  camMjpegFpsX10 = 0;
  httpd_resp_send_chunk(req, NULL, 0);
  return ESP_OK;
}

static esp_err_t servo_handler(httpd_req_t* req) {
#if EGG_DEVKIT
  rejectSweep(true);
#endif
  httpd_resp_set_type(req, "text/plain");
  return httpd_resp_send(req, "SERVO", HTTPD_RESP_USE_STRLEN);
}

// Laptop egg-ROI brightness ? GET /aec?v=8..80 (bright egg = low, dark = high) or ?auto=1 or ?anti=60.
static esp_err_t aec_handler(httpd_req_t* req) {
  char q[64] = { 0 };
  char vbuf[16] = { 0 };
  int applied = camAecValue;
  if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK) {
    if (httpd_query_key_value(q, "anti", vbuf, sizeof(vbuf)) == ESP_OK ||
        httpd_query_key_value(q, "antibanding", vbuf, sizeof(vbuf)) == ESP_OK) {
      if (strcmp(vbuf, "60") == 0 || strcasecmp(vbuf, "60hz") == 0) camAntibanding = 2;
      else if (strcmp(vbuf, "50") == 0 || strcasecmp(vbuf, "50hz") == 0) camAntibanding = 1;
      else if (strcasecmp(vbuf, "auto") == 0 || strcmp(vbuf, "3") == 0) camAntibanding = 3;
      else if (strcasecmp(vbuf, "off") == 0 || strcmp(vbuf, "0") == 0) camAntibanding = 0;
      camApplyEggExposure(esp_camera_sensor_get());
    }
    if (httpd_query_key_value(q, "auto", vbuf, sizeof(vbuf)) == ESP_OK) {
      camManualExposure = false;
      camExposureUserLocked = true;
      camApplyEggExposure(esp_camera_sensor_get());
    } else if (httpd_query_key_value(q, "v", vbuf, sizeof(vbuf)) == ESP_OK) {
      if (strcasecmp(vbuf, "auto") == 0) {
        camManualExposure = false;
        camExposureUserLocked = true;
        camApplyEggExposure(esp_camera_sensor_get());
      } else {
        int v = atoi(vbuf);
        if (v < 0) {
          camManualExposure = false;
          camExposureUserLocked = true;
          camApplyEggExposure(esp_camera_sensor_get());
        } else {
          // Guard OV5640 against legacy GC2145 host /aec?v=2..14 loops that lock
          // manual near-zero exposure. Allow manual override only if &force=1.
          char fbuf[8] = { 0 };
          bool forced = (httpd_query_key_value(q, "force", fbuf, sizeof(fbuf)) == ESP_OK &&
                         strcmp(fbuf, "1") == 0);
          if (camSensorKind == CAM_SENSOR_OV5640 && !forced) {
            Serial.printf("CAM OV5640 ignored legacy /aec?v=%d (staying in auto AEC/AGC)\n", v);
          } else {
            camSetAecValue(v, true);
            applied = camAecValue;
          }
        }
      }
    }
  }
  char out[64];
  snprintf(out, sizeof(out), "aec=%d exposure=%s antibanding=%d",
           applied, camManualExposure ? "manual" : "auto", camAntibanding);
  httpd_resp_set_type(req, "text/plain");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  return httpd_resp_send(req, out, HTTPD_RESP_USE_STRLEN);
}

// GET /antibanding?v=60|50|auto|off -> dynamically adjust flicker filter without reboot.
static esp_err_t antibanding_handler(httpd_req_t* req) {
  char q[64] = { 0 };
  char vbuf[16] = { 0 };
  if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK) {
    if (httpd_query_key_value(q, "v", vbuf, sizeof(vbuf)) == ESP_OK ||
        httpd_query_key_value(q, "anti", vbuf, sizeof(vbuf)) == ESP_OK) {
      if (strcmp(vbuf, "60") == 0 || strcasecmp(vbuf, "60hz") == 0) camAntibanding = 2;
      else if (strcmp(vbuf, "50") == 0 || strcasecmp(vbuf, "50hz") == 0) camAntibanding = 1;
      else if (strcasecmp(vbuf, "auto") == 0 || strcmp(vbuf, "3") == 0) camAntibanding = 3;
      else if (strcasecmp(vbuf, "off") == 0 || strcmp(vbuf, "0") == 0) camAntibanding = 0;
      camApplyEggExposure(esp_camera_sensor_get());
    }
  }
  const char* str = (camAntibanding == 2) ? "60Hz" :
                    (camAntibanding == 1) ? "50Hz" :
                    (camAntibanding == 3) ? "auto" : "off";
  char out[96];
  int n = snprintf(out, sizeof(out),
                   "{\"antibanding\":\"%s\",\"val\":%d,\"status\":\"applied\"}",
                   str, camAntibanding);
  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  return httpd_resp_send(req, out, n > 0 ? n : 0);
}

// GET /res?v=vga|svga|xga|uxga|5mp -> switch OV5640 resolution profile safely at runtime.
static esp_err_t res_handler(httpd_req_t* req) {
  char q[64] = { 0 };
  char vbuf[16] = { 0 };
  char msg[128] = "current profile";
  bool ok = true;
  if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK &&
      httpd_query_key_value(q, "v", vbuf, sizeof(vbuf)) == ESP_OK) {
    ok = camSwitchResolutionProfile(vbuf, msg, sizeof(msg));
  }
  char out[320];
  int n = snprintf(out, sizeof(out),
    "{\"ok\":%s,\"profile\":\"%s\",\"frame\":\"%dx%d\",\"actualFrame\":\"%ux%u\","
    "\"fbCount\":%u,\"psramFree\":%u,\"msg\":\"%s\","
    "\"profiles\":[\"vga\",\"svga\",\"xga\",\"hd\",\"sxga\",\"uxga\",\"5mp\"]}",
    ok ? "true" : "false", camProfileName(camLiveSize),
    (int)resolution[camLiveSize].width, (int)resolution[camLiveSize].height,
    (unsigned)camActualW, (unsigned)camActualH,
    (unsigned)camFbCount, (unsigned)ESP.getFreePsram(), msg);
  if (n < 0 || (size_t)n >= sizeof(out)) n = sizeof(out) - 1;
  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  return httpd_resp_send(req, out, n > 0 ? n : 0);
}

// GET /sensor - full OV5640 diagnostics and verified image settings JSON.
// Expected PID: 0x5640 (OV5640). Mismatch is explicitly reported via pidMatch:false.
static esp_err_t sensor_handler(httpd_req_t* req) {
  const char* antiStr = (camAntibanding == 2) ? "60Hz" :
                        (camAntibanding == 1) ? "50Hz" :
                        (camAntibanding == 3) ? "auto" : "off";
  char out[1280];
  int n = snprintf(out, sizeof(out),
    "{\"pid\":\"0x%04x\",\"expectedPid\":\"0x%04x\",\"pidMatch\":%s,"
    "\"pidName\":\"%s\",\"ver\":\"0x%02x\","
    "\"mode\":\"%s\",\"hwJpeg\":%s,\"profile\":\"%s\","
    "\"frame\":\"%dx%d\",\"actualFrame\":\"%ux%u\","
    "\"fbCount\":%u,\"fbLoc\":\"%s\","
    "\"softQ\":%d,\"softQNow\":%d,\"hwQ\":%d,\"exposure\":\"%s\","
    "\"antibanding\":\"%s\",\"gainCeilingX\":%.1f,\"focusMode\":\"%s\","
    "\"encFps\":%.1f,\"pushFps\":%.1f,\"mjpegFps\":%.1f,"
    "\"encMs\":%u,\"captureOk\":%u,\"captureErr\":%u,"
    "\"xclk\":%u,\"psram\":%s,\"psramTotal\":%u,\"psramFree\":%u,\"heapFree\":%u,"
    "\"zoom\":%.2f,\"cameraOn\":%s,\"lastErr\":\"%s\","
    "\"applied\":{\"bright\":%d,\"contrast\":%d,\"sat\":%d,\"sharp\":%d,"
    "\"quality\":%d,\"wb\":%d,\"awbGain\":%d,\"aec\":%d,\"agc\":%d,"
    "\"aeLevel\":%d,\"gainCeil\":%d,\"lenc\":%d,\"bpc\":%d,\"wpc\":%d,\"gma\":%d,\"anti\":%d},"
    "\"profiles\":[\"vga\",\"svga\",\"xga\",\"hd\",\"sxga\",\"uxga\",\"5mp\"]}",
    (unsigned)camSensorPid, (unsigned)CAM_EXPECTED_PID, camPidMatched ? "true" : "false",
    camSensorName(), (unsigned)camSensorVer,
    camSensorTag, camSkipHwJpeg ? "false" : "true", camProfileName(camLiveSize),
    (int)resolution[camLiveSize].width, (int)resolution[camLiveSize].height,
    (unsigned)camActualW, (unsigned)camActualH,
    (unsigned)camFbCount, camFbInPsram ? "PSRAM" : "DRAM",
    (int)CAM_SOFT_JPEG_Q, camSoftJpegQNow(), (int)camHwQuality,
    camManualExposure ? "manual" : "auto",
    antiStr, camSettings.gainCeilRawApplied / 16.0f,
    (camSettings.afMcuStatus == 0x70 || camSettings.afMcuStatus == 0x00) ? "af-mcu" : "fixed-lens",
    camEncFpsX10 / 10.0f, camPushFpsX10 / 10.0f, camMjpegFpsX10 / 10.0f,
    (unsigned)camLastEncMs, (unsigned)camCaptureOk, (unsigned)camCaptureErr,
    (unsigned)camXclkHz, psramFound() ? "true" : "false",
    (unsigned)ESP.getPsramSize(), (unsigned)ESP.getFreePsram(), (unsigned)ESP.getFreeHeap(),
    camZoom, cameraOn ? "true" : "false", camLastError,
    (int)camSettings.brightness, (int)camSettings.contrast, (int)camSettings.saturation,
    (int)camSettings.sharpness, (int)camSettings.quality, (int)camSettings.whitebal,
    (int)camSettings.awbGain, (int)camSettings.exposureCtrl, (int)camSettings.gainCtrl,
    (int)camSettings.aeLevel, (int)camSettings.gainCeiling, (int)camSettings.lenc,
    (int)camSettings.bpc, (int)camSettings.wpc, (int)camSettings.rawGma, (int)camSettings.antibanding);
  if (n < 0 || (size_t)n >= sizeof(out)) n = sizeof(out) - 1;
  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  return httpd_resp_send(req, out, n > 0 ? n : 0);
}

static esp_err_t light_handler(httpd_req_t* req);

// GET /tune?ae=-2..2&bright=-2..2&contrast=-2..2&sharp=-2..2&denoise=0..8&gain=1..16&aec2=0|1&meter=center|full&q=4..20
// Live-adjust OV5640 exposure & metering without reflashing or rebooting.
static esp_err_t tune_handler(httpd_req_t* req) {
  char q[160] = { 0 };
  char vbuf[24] = { 0 };
  bool changed = false;
  if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK) {
    auto clampI = [](int v, int lo, int hi) -> int { return v < lo ? lo : (v > hi ? hi : v); };
    if (httpd_query_key_value(q, "ae", vbuf, sizeof(vbuf)) == ESP_OK) {
      camOvAeLevel = (int8_t)clampI(atoi(vbuf), -2, 2);
      changed = true;
    }
    if (httpd_query_key_value(q, "bright", vbuf, sizeof(vbuf)) == ESP_OK) {
      camOvBrightness = (int8_t)clampI(atoi(vbuf), -2, 2);
      changed = true;
    }
    if (httpd_query_key_value(q, "contrast", vbuf, sizeof(vbuf)) == ESP_OK) {
      camOvContrast = (int8_t)clampI(atoi(vbuf), -2, 2);
      changed = true;
    }
    if (httpd_query_key_value(q, "sat", vbuf, sizeof(vbuf)) == ESP_OK) {
      camOvSaturation = (int8_t)clampI(atoi(vbuf), -2, 2);
      changed = true;
    }
    if (httpd_query_key_value(q, "sharp", vbuf, sizeof(vbuf)) == ESP_OK) {
      camOvSharpness = (int8_t)clampI(atoi(vbuf), -2, 2);
      changed = true;
    }
    if (httpd_query_key_value(q, "denoise", vbuf, sizeof(vbuf)) == ESP_OK) {
      camOvDenoise = (int8_t)clampI(atoi(vbuf), 0, 8);
      changed = true;
    }
    if (httpd_query_key_value(q, "aec2", vbuf, sizeof(vbuf)) == ESP_OK) {
      camOvAec2 = (atoi(vbuf) != 0) ? 1 : 0;
      changed = true;
    }
    if (httpd_query_key_value(q, "gain", vbuf, sizeof(vbuf)) == ESP_OK) {
      float gx = atof(vbuf);
      if (gx < 1.0f) gx = 1.0f;
      if (gx > 15.5f) gx = 15.5f;
      camOvGainCeilRaw = (uint16_t)(gx * 16.0f + 0.5f);
      changed = true;
    }
    if (httpd_query_key_value(q, "meter", vbuf, sizeof(vbuf)) == ESP_OK) {
      camOvCenterMeter = (strcasecmp(vbuf, "full") == 0 || strcmp(vbuf, "0") == 0) ? 0 : 1;
      changed = true;
    }
    if (httpd_query_key_value(q, "q", vbuf, sizeof(vbuf)) == ESP_OK) {
      camHwQuality = (int8_t)clampI(atoi(vbuf), 4, 24);
      changed = true;
    }
    if (httpd_query_key_value(q, "wb", vbuf, sizeof(vbuf)) == ESP_OK) {
      camOvWbMode = (int8_t)clampI(atoi(vbuf), 0, 4);
      changed = true;
    }
    if (httpd_query_key_value(q, "anti", vbuf, sizeof(vbuf)) == ESP_OK) {
      if (strcmp(vbuf, "60") == 0 || strcasecmp(vbuf, "60hz") == 0) camAntibanding = 2;
      else if (strcmp(vbuf, "50") == 0 || strcasecmp(vbuf, "50hz") == 0) camAntibanding = 1;
      else if (strcasecmp(vbuf, "auto") == 0 || strcmp(vbuf, "3") == 0) camAntibanding = 3;
      else camAntibanding = 0;
      changed = true;
    }
    if (httpd_query_key_value(q, "aec", vbuf, sizeof(vbuf)) == ESP_OK) {
      if (strcasecmp(vbuf, "auto") == 0) {
        camManualExposure = false;
      } else {
        camOvManualAec = (int16_t)clampI(atoi(vbuf), 20, 1200);
        camManualExposure = true;
      }
      changed = true;
    }
    if (changed) {
      camApplyEggExposure(esp_camera_sensor_get());
    }
  }
  char out[352];
  int n = snprintf(out, sizeof(out),
    "{\"ok\":true,\"applied\":%s,\"ae\":%d,\"bright\":%d,\"contrast\":%d,"
    "\"sat\":%d,\"sharp\":%d,\"denoise\":%d,\"aec2\":%u,\"gainX\":%.1f,"
    "\"meter\":\"%s\",\"q\":%d,\"wb\":%d,\"anti\":%d}",
    changed ? "true" : "false", (int)camOvAeLevel, (int)camOvBrightness,
    (int)camOvContrast, (int)camOvSaturation, (int)camOvSharpness,
    (int)camOvDenoise, (unsigned)camOvAec2, camOvGainCeilRaw / 16.0f,
    camOvCenterMeter ? "center" : "full", (int)camHwQuality,
    (int)camOvWbMode, camAntibanding);
  if (n < 0 || (size_t)n >= sizeof(out)) n = sizeof(out) - 1;
  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  return httpd_resp_send(req, out, n > 0 ? n : 0);
}

static void camApplyFlashPct(int pct);

// GET /light?v=0..100 -> set onboard ESP32-CAM LED brightness (20kHz flicker-free PWM).
static esp_err_t light_handler(httpd_req_t* req) {
  char q[48] = { 0 };
  char vbuf[16] = { 0 };
  if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK &&
      httpd_query_key_value(q, "v", vbuf, sizeof(vbuf)) == ESP_OK) {
    camApplyFlashPct(atoi(vbuf));
  }
  char out[64];
  int n = snprintf(out, sizeof(out), "{\"ok\":true,\"lightPct\":%d}", camFlashPct);
  if (n < 0 || (size_t)n >= sizeof(out)) n = sizeof(out) - 1;
  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  return httpd_resp_send(req, out, n > 0 ? n : 0);
}

void startHttp() {
  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = 81;
  cfg.ctrl_port = 32769;
  cfg.stack_size = 10240;
  cfg.max_uri_handlers = 14;  // allow /res + /light + fallback handlers without ESP_ERR_HTTPD_HANDLERS_FULL
  // The live video keeps this server. Snapshots use port 82 so a grab
  // cannot freeze the picture while an egg is moving.
  cfg.max_open_sockets = 3;
  cfg.lru_purge_enable = true;
  cfg.recv_wait_timeout = 3;
  cfg.send_wait_timeout = 3;
  if (httpd_start(&httpd, &cfg) != ESP_OK) return;
  httpd_uri_t a = { .uri = "/", .method = HTTP_GET, .handler = index_handler, .user_ctx = NULL };
  httpd_uri_t c = { .uri = "/mjpeg", .method = HTTP_GET, .handler = stream_handler, .user_ctx = NULL };
  httpd_uri_t e = { .uri = "/stream", .method = HTTP_GET, .handler = index_handler, .user_ctx = NULL };
  httpd_uri_t d = { .uri = "/servo", .method = HTTP_GET, .handler = servo_handler, .user_ctx = NULL };
  httpd_uri_t aec = { .uri = "/aec", .method = HTTP_GET, .handler = aec_handler, .user_ctx = NULL };
  httpd_uri_t sensor = { .uri = "/sensor", .method = HTTP_GET, .handler = sensor_handler, .user_ctx = NULL };
  httpd_uri_t anti = { .uri = "/antibanding", .method = HTTP_GET, .handler = antibanding_handler, .user_ctx = NULL };
  httpd_uri_t res = { .uri = "/res", .method = HTTP_GET, .handler = res_handler, .user_ctx = NULL };
  httpd_uri_t light = { .uri = "/light", .method = HTTP_GET, .handler = light_handler, .user_ctx = NULL };
  httpd_uri_t tune = { .uri = "/tune", .method = HTTP_GET, .handler = tune_handler, .user_ctx = NULL };
  httpd_register_uri_handler(httpd, &a);
  httpd_register_uri_handler(httpd, &c);
  httpd_register_uri_handler(httpd, &d);
  httpd_register_uri_handler(httpd, &e);
  httpd_register_uri_handler(httpd, &aec);
  httpd_register_uri_handler(httpd, &sensor);
  httpd_register_uri_handler(httpd, &anti);
  httpd_register_uri_handler(httpd, &res);
  httpd_register_uri_handler(httpd, &light);
  httpd_register_uri_handler(httpd, &tune);

  httpd_handle_t snaps = NULL;
  httpd_config_t snap = HTTPD_DEFAULT_CONFIG();
  snap.server_port = 82;
  snap.ctrl_port = 32770;
  snap.stack_size = 8192;
  snap.max_uri_handlers = 10;
  snap.max_open_sockets = 2;
  snap.lru_purge_enable = true;
  snap.recv_wait_timeout = 2;
  snap.send_wait_timeout = 2;
  httpd_uri_t b = { .uri = "/jpg", .method = HTTP_GET, .handler = jpg_handler, .user_ctx = NULL };
  httpd_uri_t cap82 = { .uri = "/capture", .method = HTTP_GET, .handler = capture_uxga_handler, .user_ctx = NULL };
  httpd_uri_t aec82 = { .uri = "/aec", .method = HTTP_GET, .handler = aec_handler, .user_ctx = NULL };
  httpd_uri_t sensor82 = { .uri = "/sensor", .method = HTTP_GET, .handler = sensor_handler, .user_ctx = NULL };
  httpd_uri_t anti82 = { .uri = "/antibanding", .method = HTTP_GET, .handler = antibanding_handler, .user_ctx = NULL };
  httpd_uri_t res82 = { .uri = "/res", .method = HTTP_GET, .handler = res_handler, .user_ctx = NULL };
  httpd_uri_t light82 = { .uri = "/light", .method = HTTP_GET, .handler = light_handler, .user_ctx = NULL };
  httpd_uri_t tune82 = { .uri = "/tune", .method = HTTP_GET, .handler = tune_handler, .user_ctx = NULL };
  if (httpd_start(&snaps, &snap) == ESP_OK) {
    httpd_register_uri_handler(snaps, &b);
    httpd_register_uri_handler(snaps, &cap82);
    httpd_register_uri_handler(snaps, &aec82);
    httpd_register_uri_handler(snaps, &sensor82);
    httpd_register_uri_handler(snaps, &anti82);
    httpd_register_uri_handler(snaps, &res82);
    httpd_register_uri_handler(snaps, &light82);
    httpd_register_uri_handler(snaps, &tune82);
  } else {
    httpd_register_uri_handler(httpd, &b);
    httpd_register_uri_handler(httpd, &cap82);
    httpd_register_uri_handler(httpd, &sensor82);
    httpd_register_uri_handler(httpd, &anti82);
    httpd_register_uri_handler(httpd, &res82);
    httpd_register_uri_handler(httpd, &light82);
  }
  Serial.println("HTTP :81 /mjpeg /aec /sensor /antibanding /res /light /tune  :82 /jpg /capture(UXGA) /aec /sensor /antibanding /res /light /tune");
}

void applyCameraZoom(sensor_t* s) {
  camZoom = 1.0f;
  if (!s) return;
  if (s->set_quality) s->set_quality(s, CAM_JPEG_QUALITY);
  // Keep native OV2640 PCLK speed so hardware-JPEG SVGA streams smoothly at 12-15 FPS.
  if (s->set_framesize) s->set_framesize(s, camLiveSize);
  Serial.printf("Camera FOV %dx%d (before zoom-in)\n",
                resolution[camLiveSize].width, resolution[camLiveSize].height);
}

// OV5640 supports a real sensor window (crop) through set_res_raw(). Use it to
// make the egg bigger and remove unlit frame edges before JPEG encoding.
// Full 4:3 active window comes from esp32-camera ov5640_settings.h:
//   start (0,0), end (2623,1951), offset (32,16), total (2844,1968).
// With binning (SVGA/VGA/QVGA) the driver halves total/offset instead.
static bool zoomCameraIn(sensor_t* s) {
  camZoom = 1.0f;
  if (!s) return false;
  if (s->set_framesize) s->set_framesize(s, camLiveSize);
  if (s->set_quality) s->set_quality(s, CAM_JPEG_QUALITY);

  int w = (int)resolution[camLiveSize].width;
  int h = (int)resolution[camLiveSize].height;
  float z = CAM_OV5640_ZOOM;
  // Only apply OV5640 2x2-binned center crop on VGA (640x480) and SVGA (800x600).
  // XGA (1024x768), UXGA (1600x1200), and 5MP (2592x1944) keep full native FOV
  // so set_res_raw() can never trigger unbinned Bayer matrix corruption.
  if (camSensorKind != CAM_SENSOR_OV5640 || !s->set_res_raw ||
      z <= 1.01f || w <= 0 || h <= 0 || w * 3 != h * 4 || w > 800 || h > 600) {
    Serial.printf("CAM FOV=%dx%d (%s) - full native FOV (no sensor crop)\n",
                  w, h, camProfileName(camLiveSize));
    return true;
  }
  // IMPORTANT: OV5640 on esp32-camera ONLY produces clean colors in 2x2 binned mode
  // (binning=true, totalX=2060, totalY=984, offsetX=16, offsetY=8). Setting binning=false
  // corrupts the OV5640 Bayer/YUV matrix (neon green / purple comb bands).
  // Cap hardware sensor zoom so binned window always stays >= output w x h (~1.90x on VGA).
  const int fullSx = 0, fullSy = 0;
  const int fullEx = 2623, fullEy = 1951;
  const int activeW = fullEx - fullSx + 1;  // 2624
  const int activeH = fullEy - fullSy + 1;  // 1952
  const bool binning = true;
  const int totalX = 2060;
  const int totalY = 984;
  const int offsetX = 16;
  const int offsetY = 8;

  if (z > 2.0f) z = 2.0f;
  int cw = (int)((activeW / z) + 0.5f);
  int ch = (int)((activeH / z) + 0.5f);
  const int minCw = binning ? (w * 2 + offsetX * 2) : (w + offsetX * 2);
  const int minCh = binning ? (h * 2 + offsetY * 2) : (h + offsetY * 2);
  if (cw < minCw) cw = minCw;
  if (ch < minCh) ch = minCh;
  cw = (cw + 1) & ~1;  // Bayer window start/end must stay even/odd pairs
  ch = (ch + 1) & ~1;
  if (cw > activeW) cw = activeW;
  if (ch > activeH) ch = activeH;

  int cx = (fullSx + fullEx) / 2;
  int cy = (fullSy + fullEy) / 2;
  int sx = (cx - cw / 2) & ~1;
  int sy = (cy - ch / 2) & ~1;
  if (sx < fullSx) sx = fullSx;
  if (sy < fullSy) sy = fullSy;
  int ex = sx + cw - 1;
  int ey = sy + ch - 1;
  if (ex > fullEx) ex = fullEx;
  if (ey > fullEy) ey = fullEy;

  int rc = s->set_res_raw(s, sx, sy, ex, ey, offsetX, offsetY,
                          totalX, totalY, w, h, true, binning);
  if (rc != 0) {
    Serial.printf("CAM OV5640 crop failed (%d) - full FOV\n", rc);
    if (s->set_framesize) s->set_framesize(s, camLiveSize);
    if (s->set_quality) s->set_quality(s, CAM_JPEG_QUALITY);
    camZoom = 1.0f;
    return false;
  }
  if (s->set_quality) s->set_quality(s, CAM_JPEG_QUALITY);
  camZoom = (float)activeW / (float)(ex - sx + 1);
  Serial.printf("CAM OV5640 crop %.2fx out=%dx%d win=(%d,%d)-(%d,%d) "
                "FOV=full->%.0f%% heartbeat zoom=%.2f\n",
                z, w, h, sx, sy, ex, ey,
                100.0f * (ex - sx + 1) / (float)activeW, camZoom);
  return true;
}

static void camPowerCycle() {
  pinMode(PWDN_GPIO_NUM, OUTPUT);
  digitalWrite(PWDN_GPIO_NUM, HIGH);
  delay(20);
  digitalWrite(PWDN_GPIO_NUM, LOW);
  delay(80);
}

static void camApplyFlashPct(int pct) {
  if (pct < 0) pct = 0;
  if (pct > 100) pct = 100;
  camFlashPct = pct;
#if !EGG_DEVKIT
  if (pct <= 0) {
    if (camFlashPwmReady) {
      ledcWriteChannel(CAM_FLASH_LEDC_CH, 0);
    } else {
      pinMode(CAM_FLASH_GPIO, OUTPUT);
      digitalWrite(CAM_FLASH_GPIO, LOW);
    }
    return;
  }
  if (!camFlashPwmReady) {
    // Use LEDC channel 2 (separate from camera XCLK channel 0) at 20kHz (flicker-free).
    camFlashPwmReady = ledcAttachChannel(CAM_FLASH_GPIO, CAM_FLASH_PWM_HZ, 8, CAM_FLASH_LEDC_CH);
  }
  uint32_t duty = (uint32_t)((pct * 255 + 50) / 100);
  if (camFlashPwmReady) {
    ledcWriteChannel(CAM_FLASH_LEDC_CH, duty);
  } else {
    pinMode(CAM_FLASH_GPIO, OUTPUT);
    digitalWrite(CAM_FLASH_GPIO, pct >= 50 ? HIGH : LOW);
  }
#endif
}

static void camFlashOff() {
  // Re-apply configured camera LED brightness (default 40% PWM; 0% = OFF).
  camApplyFlashPct(camFlashPct);
}

static void camFillPins(camera_config_t* cfg) {
  *cfg = {};
  cfg->ledc_channel = LEDC_CHANNEL_0;
  cfg->ledc_timer = LEDC_TIMER_0;
  cfg->pin_d0 = Y2_GPIO_NUM;
  cfg->pin_d1 = Y3_GPIO_NUM;
  cfg->pin_d2 = Y4_GPIO_NUM;
  cfg->pin_d3 = Y5_GPIO_NUM;
  cfg->pin_d4 = Y6_GPIO_NUM;
  cfg->pin_d5 = Y7_GPIO_NUM;
  cfg->pin_d6 = Y8_GPIO_NUM;
  cfg->pin_d7 = Y9_GPIO_NUM;
  cfg->pin_xclk = XCLK_GPIO_NUM;
  cfg->pin_pclk = PCLK_GPIO_NUM;
  cfg->pin_vsync = VSYNC_GPIO_NUM;
  cfg->pin_href = HREF_GPIO_NUM;
  cfg->pin_sccb_sda = SIOD_GPIO_NUM;
  cfg->pin_sccb_scl = SIOC_GPIO_NUM;
  cfg->pin_pwdn = PWDN_GPIO_NUM;
  cfg->pin_reset = RESET_GPIO_NUM;
  cfg->xclk_freq_hz = camXclkHz ? camXclkHz : CAM_XCLK_HZ;
  cfg->jpeg_quality = CAM_JPEG_QUALITY;
  cfg->grab_mode = CAMERA_GRAB_LATEST;
}

static void camSafeDeinit() {
  camReiniting = true;
  delay(40);  // let camPublishTask drop any in-flight fb_get
  esp_camera_deinit();
  delay(120);
}

// Read the real sensor PID once using a cheap RGB565 QVGA init. This lets the
// init candidate list be sensor-specific instead of guessing from the board
// silkscreen. QVGA RGB565 works on OV2640/OV3660/OV5640 and GC2145 clones.
static void camDiscoverSensorOnce() {
  if (camSensorPid != 0) return;
  camXclkHz = CAM_XCLK_HZ;
  camera_config_t cfg;
  camFillPins(&cfg);
  cfg.pixel_format = PIXFORMAT_RGB565;
  cfg.frame_size = FRAMESIZE_QVGA;
  cfg.fb_location = CAMERA_FB_IN_DRAM;
  cfg.fb_count = 1;
  cfg.grab_mode = CAMERA_GRAB_WHEN_EMPTY;
  camSafeDeinit();
  esp_err_t err = esp_camera_init(&cfg);
  if (err == ESP_OK) {
    sensor_t* s = esp_camera_sensor_get();
    if (s) camIdentifySensor(s);
    camSafeDeinit();
  } else {
    Serial.printf("Sensor discovery init failed (%s) - using generic profile\n",
                  esp_err_to_name(err));
  }
}

// Per-sensor image profile implementation (lambda: avoids Arduino's
// auto-prototype generator inserting a CamImageProfile prototype too early).
static auto camImageProfile = []() -> CamImageProfile {
  switch (camSensorKind) {
    case CAM_SENSOR_OV2640:
      return CamImageProfile{ -2, 1, 0, 1, -2, 0, GAINCEILING_2X, 0 };
    case CAM_SENSOR_OV3660:
      return CamImageProfile{ -2, 1, 0, 1, -2, 1, GAINCEILING_2X, 0 };
    case CAM_SENSOR_OV5640:
      // Live-tunable OV5640 machine-vision profile (initialized from build_opt.h, tunable via /tune).
      return CamImageProfile{
        camOvBrightness,
        camOvContrast,
        camOvSaturation,
        camOvSharpness,
        camOvAeLevel,
        camOvDenoise,
        GAINCEILING_4X,
        0
      };
    case CAM_SENSOR_GC2145:
      // M21-45 (GC2145) balanced anti-glare profile: brightness 0, contrast +1,
      // saturation 0, sharpness +1 (avoids white-shell highlight clipping under
      // diffused LEDs while keeping cracks crisp), gainCeiling 4X, manualAgcGain 2.
      return CamImageProfile{ 0, 1, 0, 1, 0, 0, GAINCEILING_4X, 2 };
    default:
      // Unknown silicon: follow the active pixel path, stay conservative.
      return camSkipHwJpeg ? CamImageProfile{ 0, 1, 0, 0, 0, 0, GAINCEILING_8X, 4 }
                           : CamImageProfile{ -2, 1, 0, 0, -2, 0, GAINCEILING_2X, 0 };
  }
};

static int8_t camApplySetter(int (*fn)(sensor_t*, int), sensor_t* s, int val) {
  if (!fn) return 0;  // unsupported by driver
  return (fn(s, val) == 0) ? 1 : -1;  // 1=applied, -1=driver returned error
}

static void camApplyEggExposure(sensor_t* s) {
  if (!s) return;
  const CamImageProfile p = camImageProfile();
  camSettings = {};
  // EVERY setter is null-checked and its return status recorded in camSettings so
  // Serial diagnostics and GET /sensor verify what the driver actually applied.
  camSettings.brightness = camApplySetter(s->set_brightness, s, p.brightness);
  camSettings.contrast   = camApplySetter(s->set_contrast, s, p.contrast);
  camSettings.saturation = camApplySetter(s->set_saturation, s, p.saturation);
  camSettings.sharpness  = camApplySetter(s->set_sharpness, s, p.sharpness);
  camSettings.quality    = camApplySetter(s->set_quality, s, camHwQuality);
  if (s->set_denoise) s->set_denoise(s, p.denoise);
  if (s->set_special_effect) s->set_special_effect(s, 0);  // no colour effects
  // White balance & automatic white balance gain: enabled.
  camSettings.whitebal = camApplySetter(s->set_whitebal, s, 1);
  camSettings.awbGain  = camApplySetter(s->set_awb_gain, s, 1);
  if (s->set_wb_mode) {
    s->set_wb_mode(s, camSensorKind == CAM_SENSOR_OV5640 ? (int)camOvWbMode : 0);
  }
  // Controlled LED inspection: keep night-mode AEC2 off (0) to prevent white-egg blowout on dark belt.
  if (s->set_aec2) {
    s->set_aec2(s, camSensorKind == CAM_SENSOR_OV5640 ? (int)camOvAec2 : 0);
  }
  camSettings.aeLevel = camApplySetter(s->set_ae_level, s, p.aeLevel);
  if (camSensorKind == CAM_SENSOR_OV5640) {
    // OV5640 Datasheet Hardware Antibanding (60Hz/50Hz flicker elimination):
    //   0x3C00 bit[2]: 0 = 60Hz, 1 = 50Hz
    //   0x3C01 bit[7]: 1 = Manual 50/60Hz lock, 0 = Auto 50/60Hz detect
    //   0x3A00 bit[5]: 1 = Banding filter ENABLE, bit[2]: Night mode (camOvAec2)
    uint8_t aec2Bit = camOvAec2 ? 0x04 : 0x00;
    uint8_t bVal = (camAntibanding > 0 ? 0x20 : 0x00) | aec2Bit;
    if (s->set_reg) {
      if (camAntibanding == 2) {
        // Manual 60Hz lock (Philippines mains) — eliminates moving horizontal flicker lines.
        s->set_reg(s, 0x3C00, 0x04, 0x00);
        s->set_reg(s, 0x3C01, 0x80, 0x80);
      } else if (camAntibanding == 1) {
        // Manual 50Hz lock.
        s->set_reg(s, 0x3C00, 0x04, 0x04);
        s->set_reg(s, 0x3C01, 0x80, 0x80);
      } else if (camAntibanding == 3) {
        // Auto 50/60Hz detection (60Hz default base).
        s->set_reg(s, 0x3C00, 0x04, 0x00);
        s->set_reg(s, 0x3C01, 0x80, 0x00);
      }
      int rc3a = s->set_reg(s, 0x3A00, 0x24, bVal);
      int r3a = s->get_reg ? s->get_reg(s, 0x3A00, 0xFF) : -1;
      camSettings.antibanding = (rc3a == 0) ? 1 : -1;
      camSettings.reg3a00Readback = r3a;
      Serial.printf("CAM OV5640 antibanding=%d (0x3A00=0x%02X, 0x3C00/0x3C01 locked=%s)\n",
                    camAntibanding, r3a,
                    camAntibanding == 2 ? "60Hz-manual" : (camAntibanding == 1 ? "50Hz-manual" : (camAntibanding == 3 ? "auto" : "off")));
    }
    // OV5640 Datasheet Hardware 4x4 AE Weighting Matrix (0x5688..0x568F):
    //   White egg sits in the center 2x2 zones (W11,W12,W21,W22) surrounded by black belt.
    //   Center-spot weighting (93.75% center egg, 0% outer belt corners/sides) stops AEC
    //   from overexposing the white egg to brighten the dark conveyor background.
    if (s->set_reg) {
      const uint8_t centerWeights[8] = { 0x10, 0x01, 0xF0, 0x0F, 0xF0, 0x0F, 0x10, 0x01 };
      const uint8_t fullWeights[8]   = { 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11 };
      const uint8_t* wt = camOvCenterMeter ? centerWeights : fullWeights;
      for (int i = 0; i < 8; i++) {
        s->set_reg(s, 0x5688 + i, 0xFF, wt[i]);
      }
      Serial.printf("CAM OV5640 AE metering=%s (0x5688..0x568F)\n",
                    camOvCenterMeter ? "center-spot" : "full-frame");
    }
    // ESP32-CAMERA DRIVER BUG (ov5640.c): set_gainceiling() writes the
    // gainceiling_t enum ordinal (0..6) straight into 10-bit register 0x3A18/19.
    // Write the real 10-bit 6.4-bit fixed-point value directly:
    //   4.0X = 0x040 | 8.0X = 0x080 | 12.0X = 0x0C0 | 15.5X = 0x0F8 (stock).
    uint16_t gainCeilRaw = camOvGainCeilRaw;
    if (gainCeilRaw > 0x03FF || gainCeilRaw < 0x0010) gainCeilRaw = 0x0040;
    if (s->set_reg) {
      int rcHi = s->set_reg(s, 0x3A18, 0x03, (gainCeilRaw >> 8) & 0x03);
      int rcLo = s->set_reg(s, 0x3A19, 0xFF, gainCeilRaw & 0xFF);
      int hi = s->get_reg ? s->get_reg(s, 0x3A18, 0x03) : -1;
      int lo = s->get_reg ? s->get_reg(s, 0x3A19, 0xFF) : -1;
      camSettings.gainCeiling = (rcHi == 0 && rcLo == 0) ? 1 : -1;
      camSettings.gainCeilRawApplied = (hi >= 0 && lo >= 0) ? (uint16_t)(((hi & 0x03) << 8) | (lo & 0xFF)) : gainCeilRaw;
      Serial.printf("CAM OV5640 gain ceiling 0x%03X=%.1fX nightAEC2=%d "
                    "(readback 0x3A18=%d 0x3A19=%d)\n",
                    (unsigned)gainCeilRaw, gainCeilRaw / 16.0f,
                    (int)camOvAec2, hi, lo);
    }
    // Read-only OV5640 AF MCU status (0x3029): standard esp32-camera does not load
    // VCM AF firmware, so fixed-focus modules stay safe and report manual 20 cm focus.
    camSettings.afMcuStatus = s->get_reg ? s->get_reg(s, 0x3029, 0xFF) : -1;
    Serial.printf("CAM OV5640 focus=%s (0x3029=0x%02X)\n",
                  (camSettings.afMcuStatus == 0x70 || camSettings.afMcuStatus == 0x00) ? "af-mcu" : "fixed-lens(manual-20cm)",
                  (unsigned)(camSettings.afMcuStatus & 0xFF));
  } else if (camSensorKind == CAM_SENSOR_OV2640 && s->set_reg) {
    s->set_reg(s, 0xFF, 0xFF, 0x01);  // Bank 1 DSP
    uint8_t b22 = 0x00;
    if (camAntibanding == 2) b22 = 0x0C;      // 60Hz (0x08 enable | 0x04 60Hz)
    else if (camAntibanding == 1) b22 = 0x08; // 50Hz (0x08 enable | 0x00 50Hz)
    else if (camAntibanding == 3) b22 = 0x0A; // Auto (0x08 enable | 0x02 auto)
    camSettings.antibanding = (s->set_reg(s, 0x22, 0x0F, b22) == 0) ? 1 : -1;
    if (s->set_gainceiling) camSettings.gainCeiling = (s->set_gainceiling(s, p.gainCeiling) == 0) ? 1 : -1;
  } else if (s->set_gainceiling) {
    camSettings.gainCeiling = (s->set_gainceiling(s, p.gainCeiling) == 0) ? 1 : -1;
  }
  // Defect correction & optical compensation: BPC, WPC, raw gamma, DCW scaling.
  // Keep lenc OFF on OV5640: proven in A/B test to add purple/magenta tint in shadows & corners.
  if (s->set_dcw) s->set_dcw(s, 1);
  camSettings.bpc    = camApplySetter(s->set_bpc, s, 1);
  camSettings.wpc    = camApplySetter(s->set_wpc, s, 1);
  camSettings.rawGma = camApplySetter(s->set_raw_gma, s, 1);
  camSettings.lenc   = camApplySetter(s->set_lenc, s, (camSensorKind == CAM_SENSOR_OV5640) ? 0 : 1);
  if (camManualExposure) {
    camSettings.exposureCtrl = camApplySetter(s->set_exposure_ctrl, s, 0);
    if (camSensorKind == CAM_SENSOR_OV5640) {
      int ovAec = camOvManualAec;
      if (ovAec < 20) ovAec = 20;
      if (ovAec > 1200) ovAec = 1200;
      camOvManualAec = (int16_t)ovAec;
      if (s->set_aec_value) s->set_aec_value(s, ovAec);
      // Lock OV5640 manual gain to 2 (matches M21-45 manualAgcGain=2).
      camSettings.gainCtrl = camApplySetter(s->set_gain_ctrl, s, 0);
      if (s->set_agc_gain) s->set_agc_gain(s, 2);
    } else {
      int v = camAecValue;
      if (v < CAM_AEC_MIN) v = CAM_AEC_MIN;
      if (v > CAM_AEC_MAX) v = CAM_AEC_MAX;
      camAecValue = v;
      if (s->set_aec_value) s->set_aec_value(s, camAecValue);
      camSettings.gainCtrl = camApplySetter(s->set_gain_ctrl, s, 0);
      if (s->set_agc_gain) s->set_agc_gain(s, p.manualAgcGain);
    }
  } else {
    // Automatic exposure and gain enabled, bounded by the 4X ceiling on OV5640.
    camSettings.exposureCtrl = camApplySetter(s->set_exposure_ctrl, s, 1);
    camSettings.gainCtrl     = camApplySetter(s->set_gain_ctrl, s, 1);
  }
  Serial.printf("CAM profile %s bright=%+d(%d) contrast=%+d(%d) sat=%d(%d) sharp=%+d(%d) "
                "q=%d(%d) AE=%+d(%d) wb=%d awbG=%d aec=%d agc=%d lenc=%d bpc=%d wpc=%d gma=%d "
                "gainCap=%.1fX(%d) exposure=%s\n",
                camSensorName(),
                (int)p.brightness, (int)camSettings.brightness,
                (int)p.contrast, (int)camSettings.contrast,
                (int)p.saturation, (int)camSettings.saturation,
                (int)p.sharpness, (int)camSettings.sharpness,
                (int)CAM_JPEG_QUALITY, (int)camSettings.quality,
                (int)p.aeLevel, (int)camSettings.aeLevel,
                (int)camSettings.whitebal, (int)camSettings.awbGain,
                (int)camSettings.exposureCtrl, (int)camSettings.gainCtrl,
                (int)camSettings.lenc, (int)camSettings.bpc,
                (int)camSettings.wpc, (int)camSettings.rawGma,
                (camSensorKind == CAM_SENSOR_OV5640) ? (camSettings.gainCeilRawApplied / 16.0f) : (float)(2 << (int)p.gainCeiling),
                (int)camSettings.gainCeiling,
                camManualExposure ? "manual" : "auto");
}

// Live AEC nudge ï¿½ ONLY touch aec_value. Full camApplyEggExposure during
// streaming races GC2145 DMA and panics (PC=0) even with null checks.
static void camApplyAecValueOnly(sensor_t* s, int v) {
  if (!s || !s->set_aec_value) return;
  if (v < CAM_AEC_MIN) v = CAM_AEC_MIN;
  if (v > CAM_AEC_MAX) v = CAM_AEC_MAX;
  camAecValue = v;
  if (s->set_exposure_ctrl) s->set_exposure_ctrl(s, 0);
  s->set_aec_value(s, camAecValue);
  // Lock OV5640 gain at low fixed level (~2X) during live manual /aec so AGC never
  // cranks gain back up to 15X and washes out the egg.
  if (camSensorKind == CAM_SENSOR_OV5640) {
    if (s->set_gain_ctrl) s->set_gain_ctrl(s, 0);
    if (s->set_agc_gain) s->set_agc_gain(s, 2);
  }
}

static void camSetAecValue(int v, bool fromHost) {
  if (v < CAM_AEC_MIN) v = CAM_AEC_MIN;
  if (v > CAM_AEC_MAX) v = CAM_AEC_MAX;
  camManualExposure = true;
  if (v == camAecValue) {
    if (fromHost) camAecHostUntil = millis() + 3000UL;
    return;
  }
  if (fromHost) camAecHostUntil = millis() + 3000UL;
  sensor_t* s = esp_camera_sensor_get();
  // While Live is running, only poke aec_value ï¿½ full apply panics GC2145.
  if (cameraOn && !camReiniting) camApplyAecValueOnly(s, v);
  else {
    camAecValue = v;
    camApplyEggExposure(s);
  }
}

// Mean luma of pale/bright pixels (egg shell on dark belt). -1 = can't sample, -2 = empty.
static int camSampleBrightLuma(camera_fb_t* fb) {
  if (!fb || !fb->buf || fb->width < 16 || fb->height < 16) return -1;
  uint32_t sum = 0;
  uint32_t n = 0;
  const int step = 8;
  if (fb->format == PIXFORMAT_RGB565) {
    size_t need = (size_t)fb->width * (size_t)fb->height * 2u;
    if (fb->len < need) return -1;
    const uint16_t* p = (const uint16_t*)fb->buf;
    size_t pixels = (size_t)fb->width * (size_t)fb->height;
    for (size_t i = 0; i < pixels; i += (size_t)step) {
      uint16_t v = p[i];
      int r = ((v >> 11) & 31) * 255 / 31;
      int g = ((v >> 5) & 63) * 255 / 63;
      int b = (v & 31) * 255 / 31;
      int y = (r * 77 + g * 150 + b * 29) >> 8;
      if (y >= 75) {
        sum += (uint32_t)y;
        n++;
      }
    }
  } else if (fb->format == PIXFORMAT_YUV422) {
    size_t need = (size_t)fb->width * (size_t)fb->height * 2u;
    if (fb->len < need) return -1;
    const uint8_t* p = fb->buf;
    for (size_t i = 0; i + 1 < need; i += (size_t)step * 2u) {
      int y = p[i];
      if (y >= 75) {
        sum += (uint32_t)y;
        n++;
      }
    }
  } else {
    return -1;  // hardware JPEG ï¿½ laptop egg-ROI AEC drives exposure
  }
  if (n < 50) return -2;
  return (int)(sum / n);
}

// Apply AEC from a previously sampled luma. Call ONLY after esp_camera_fb_return.
static void camAdaptEggExposureFromBright(int bright) {
  if (!camManualExposure) return;
  if (camReiniting || !cameraOn) return;
  // Host /aec or HB owns the value briefly ï¿½ don't fight it.
  if ((int32_t)(millis() - camAecHostUntil) < 0) return;
  if (millis() - camAecAdaptAt < 800UL) return;  // was 220 ï¿½ SCCB spam crashed GC2145
  camAecAdaptAt = millis();
  int want = camAecValue;
  if (bright == -1) {
    return;  // JPEG path ï¿½ laptop HB "aec" drives exposure
  }
  if (bright == -2) {
    // Empty pad ï¿½ drift back to dark baseline.
    if (want > CAM_AEC_VALUE) want--;
    else if (want < CAM_AEC_VALUE) want++;
  } else if (bright >= 190) {
    // Smooth fast pullback — prevents white-shell washout without dark/bright pumping.
    want -= 4;
  } else if (bright >= 170) {
    want -= 2;
  } else if (bright >= 156) {
    want -= 1;
  } else if (bright <= 105) {
    want += 2;  // dim shell -> lift smoothly into crisp non-washed sweet spot
  } else if (bright <= 124) {
    want += 1;
  }
  // else 125..155 = crisp real-shell sweet spot (zero white washout, hairline cracks pop)
  if (want < CAM_AEC_MIN) want = CAM_AEC_MIN;
  if (want > CAM_AEC_MAX) want = CAM_AEC_MAX;
  if (want != camAecValue) {
    sensor_t* s = esp_camera_sensor_get();
    if (!s || !s->set_aec_value) return;
    camApplyAecValueOnly(s, want);
    static uint32_t lastLog = 0;
    if (millis() - lastLog > 1500UL) {
      lastLog = millis();
      Serial.printf("CAM adapt aec=%d bright=%d\n", camAecValue, bright);
    }
  }
}

static void camAdaptEggExposureFromFb(camera_fb_t* fb) {
  if (!fb) return;
  camAdaptEggExposureFromBright(camSampleBrightLuma(fb));
}

static void camApplyAecFromJson(const char* body) {
  if (!body || !body[0]) return;
  // rebootCam from the laptop is ignored ï¿½ that watchdog restarted the CAM
  // even when the tunnel/internet path was fine.
  const char* p = strstr(body, "\"aec\"");
  if (!p) return;
  p = strchr(p, ':');
  if (!p) return;
  p++;
  while (*p == ' ' || *p == '\t') p++;
  int v = atoi(p);
  // Accept 0..MAX only for the old GC2145 soft-JPEG closed loop. OV5640 and
  // other OmniVision sensors use their own AEC/AGC + AE bias profile here;
  // the backend aec value must not force them into manual exposure.
  // IMPORTANT: do not fail open when PID discovery failed. An unknown sensor
  // that still accepts HW JPEG must stay on sensor AEC, otherwise a low "aec"
  // from the laptop turns the OV5640 feed black. Allow unknown only when the
  // active path is soft JPEG (the known no-HW-JPEG GC2145 clone case).
  // Explicit Serial "aecNN" and HTTP GET /aec?v=NN remain available overrides.
  const bool softOnlySensor = camSensorKind == CAM_SENSOR_GC2145 ||
                              (camSensorKind == CAM_SENSOR_UNKNOWN && camSkipHwJpeg);
  if (v >= 0 && v <= CAM_AEC_MAX && softOnlySensor) {
    camSetAecValue(v, true);
  }
}

static void camTuneSensor(sensor_t* s) {
  if (!s) return;
  camIdentifySensor(s);  // profile depends on real PID, not the board label
  // A re-init after a failed/partial discovery must not inherit a stale manual
  // exposure from the old (wrong) profile. Serial "auto"/"aecNN" is explicit and
  // still wins via camExposureUserLocked.
  if (!camExposureUserLocked) {
    camManualExposure = (camSensorKind == CAM_SENSOR_GC2145) ||
                        (camSensorKind == CAM_SENSOR_OV5640 && !CAM_OV5640_AEC_ENABLE) ||
                        (camSensorKind == CAM_SENSOR_UNKNOWN && camSkipHwJpeg);
  }
  // Sensor register tables are reloaded by set_framesize/set_res_raw. Apply
  // zoom/window FIRST, then exposure so the OV5640 AE target, night AEC2 and
  // raw gain ceiling are the last values written before streaming starts.
  if (s->set_framesize) s->set_framesize(s, camLiveSize);
  if (s->set_quality) s->set_quality(s, CAM_JPEG_QUALITY);
  if (s->set_hmirror) s->set_hmirror(s, 0);
  if (s->set_vflip) s->set_vflip(s, 0);
  if (s->set_colorbar) s->set_colorbar(s, 0);
  applyCameraZoom(s);
  camAecValue = CAM_AEC_VALUE;
  camApplyEggExposure(s);
  Serial.printf("CAM TUNED %s %dx%d q=%d aec=%d exposure=%s (Serial auto | aec2..aec80)\n",
                camSensorName(), (int)resolution[camLiveSize].width,
                (int)resolution[camLiveSize].height, (int)CAM_JPEG_QUALITY,
                camAecValue, camManualExposure ? "manual" : "auto");
}

// Init-time resolution stability probe. Only called while camReiniting is true.
// Verifies actual frame capture dimensions and minimum FPS for the chosen profile.
static bool camFrameRateProbe(const char* tag, int minFps = CAM_MIN_PROBE_FPS) {
  delay(120);  // let the sensor settle after framesize/quality change
  const int kProbeFrames = (minFps <= 2) ? 3 : 5;
  uint32_t t0 = millis();
  int got = 0;
  for (int i = 0; i < kProbeFrames; i++) {
    camera_fb_t* f = esp_camera_fb_get();
    if (!f || !f->buf || f->len < 200 || f->width < 16 || f->height < 16) {
      if (f) esp_camera_fb_return(f);
      Serial.printf("CAM probe %s: bad frame %d\n", tag, i);
      camSetLastError("probe bad frame");
      return false;
    }
    camActualW = (uint16_t)f->width;
    camActualH = (uint16_t)f->height;
    esp_camera_fb_return(f);
    got++;
  }
  uint32_t ms = millis() - t0;
  if (ms < 1) ms = 1;
  float fps = (got * 1000.0f) / (float)ms;
  Serial.printf("CAM probe %s: %d frames/%ums = %.1f FPS (min %d) actual=%ux%u\n",
                tag, got, (unsigned)ms, fps, minFps,
                (unsigned)camActualW, (unsigned)camActualH);
  return fps >= (float)minFps;
}

// Print comprehensive Section 7 Serial Monitor Camera Diagnostics report.
static void camPrintDiagnostics() {
  const char* antiStr = (camAntibanding == 2) ? "60Hz" :
                        (camAntibanding == 1) ? "50Hz" :
                        (camAntibanding == 3) ? "auto" : "off";
  Serial.println("================ SMARTSORT OV5640 DIAGNOSTICS ================");
  Serial.printf("Sensor PID      : 0x%04X (VER=0x%02X, name=%s, expected=0x%04X -> %s)\n",
                (unsigned)camSensorPid, (unsigned)camSensorVer, camSensorName(),
                (unsigned)CAM_EXPECTED_PID, camPidMatched ? "OK MATCH" : "MISMATCH!");
  Serial.printf("Camera Init     : %s (mode=%s, hwJpeg=%s, xclk=%u Hz)\n",
                cameraOn ? "ONLINE" : "OFFLINE", camSensorTag,
                camSkipHwJpeg ? "false" : "true", (unsigned)camXclkHz);
  Serial.printf("PSRAM & Memory  : psram=%s total=%u free=%u | heap_free=%u largest_int=%u\n",
                psramFound() ? "YES" : "NO",
                (unsigned)ESP.getPsramSize(), (unsigned)ESP.getFreePsram(),
                (unsigned)ESP.getFreeHeap(),
                (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
  Serial.printf("Resolution      : profile=%s (%dx%d) | actual_fb=%ux%u | zoom=%.2fx\n",
                camProfileName(camLiveSize),
                (int)resolution[camLiveSize].width, (int)resolution[camLiveSize].height,
                (unsigned)camActualW, (unsigned)camActualH, camZoom);
  Serial.printf("Buffers & JPEG  : quality=%d | fb_count=%u | fb_loc=%s | grab=LATEST\n",
                (int)CAM_JPEG_QUALITY, (unsigned)camFbCount,
                camFbInPsram ? "PSRAM" : "DRAM");
  Serial.printf("Capture & FPS   : ok=%u err=%u | enc_fps=%.1f push_fps=%.1f mjpeg_fps=%.1f\n",
                (unsigned)camCaptureOk, (unsigned)camCaptureErr,
                camEncFpsX10 / 10.0f, camPushFpsX10 / 10.0f, camMjpegFpsX10 / 10.0f);
  Serial.printf("Image Applied   : bright=%d contrast=%d sat=%d sharp=%d ae=%d gainCap=%.1fX(%d)\n",
                (int)camSettings.brightness, (int)camSettings.contrast,
                (int)camSettings.saturation, (int)camSettings.sharpness,
                (int)camSettings.aeLevel, camSettings.gainCeilRawApplied / 16.0f,
                (int)camSettings.gainCeiling);
  Serial.printf("ISP Controls    : wb=%d awbG=%d aec=%d agc=%d lenc=%d bpc=%d wpc=%d gma=%d anti=%s(%d)\n",
                (int)camSettings.whitebal, (int)camSettings.awbGain,
                (int)camSettings.exposureCtrl, (int)camSettings.gainCtrl,
                (int)camSettings.lenc, (int)camSettings.bpc,
                (int)camSettings.wpc, (int)camSettings.rawGma,
                antiStr, (int)camSettings.antibanding);
  Serial.printf("Last Error      : %s\n", camLastError);
  Serial.println("==============================================================");
}

bool initCamera(bool force = false) {
  if (camInitBusy) {
    Serial.println("Camera init already running - skip nested call");
    return false;
  }
  if (camInitStarted && !force) {
    Serial.println("Camera already started");
    return cameraOn;
  }
  camInitBusy = true;
  if (force) {
    Serial.println("Camera force re-init...");
    camSafeDeinit();
    camInitStarted = false;
    cameraOn = false;
    camJpgOkAt = 0;
  }
  camReiniting = true;
  camSetLastError("none");
  // Board must be "AI Thinker ESP32-CAM" with PSRAM Enabled.
  psramInit();
  delay(50);
  size_t psramBytes = ESP.getPsramSize();
  bool havePsram = psramFound() && psramBytes >= 1024UL * 1024UL;
  Serial.printf("PSRAM: found=%d size=%u free=%u heap=%u free=%u\n",
                (int)psramFound(), (unsigned)psramBytes, (unsigned)ESP.getFreePsram(),
                (unsigned)ESP.getHeapSize(), (unsigned)ESP.getFreeHeap());
  if (!havePsram) {
    camSetLastError("PSRAM missing/disabled");
    Serial.println("*** PSRAM missing/disabled ***");
    Serial.println("Arduino IDE -> Tools: Board=AI Thinker ESP32-CAM | PSRAM=Enabled");
    Serial.println("Port: CAM USB (not DevKit). Still trying JPEG-in-DRAM (VGA cap)...");
  }

  // Hardware JPEG is primary for OV5640 (PID 0x5640). Legacy GC2145 soft RGB/YUV
  // is ONLY reached if a non-JPEG sensor is physically connected.
  struct CamTry {
    pixformat_t fmt;
    framesize_t size;
    camera_fb_location_t loc;
    uint8_t fbCount;
    uint8_t minFps;
    const char* tag;
  };
  camSensorUnsupported = false;
  bool sawJpegRejected = false;
  bool sawProbeFail = false;
  camFlashOff();
  camDiscoverSensorOnce();  // Read real PID first (OV5640 vs M21-45/GC2145 vs OV2640)

  // M21-45 / GC2145 fast XCLK (20 MHz first, 16 MHz fallback).
  uint32_t xclkList[2] = { 20000000UL, 16000000UL };
  const int nXclk = 2;
  Serial.println("Camera profile: M21-45 / GC2145 primary (20MHz XCLK, 240MHz CPU, 19.5dBm WiFi)");

  for (int xi = 0; xi < nXclk; xi++) {
    if (sawProbeFail && xi > 0) {
      Serial.println("Skip 2nd XCLK - SCCB already dead");
      break;
    }
    camXclkHz = xclkList[xi];
    Serial.printf("Camera XCLK=%u Hz\n", (unsigned)camXclkHz);

    CamTry tries[16];
    int nTry = 0;
    // Candidate order:
    //   1) User-requested OV5640 profile (default SVGA 800x600; or VGA/XGA/UXGA/5MP via /res)
    //   2) Safe fallback ladder: SVGA -> VGA -> CIF -> QVGA so streaming never dies.
    if (havePsram) {
      if (!camSkipHwJpeg) {
        if (camSensorKind == CAM_SENSOR_OV5640) {
          // Always honor the requested OV5640 resolution (even when tunnel HTTPS is configured).
          if (camRequestedSize == FRAMESIZE_5MP && psramBytes >= 3UL * 1024UL * 1024UL) {
            tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_5MP, CAMERA_FB_IN_PSRAM, 1, 1, "JPEG-5MP-PSRAM" };
          } else if (camRequestedSize == FRAMESIZE_UXGA) {
            tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_UXGA, CAMERA_FB_IN_PSRAM, 1, 1, "JPEG-UXGA-PSRAM" };
          } else if (camRequestedSize == FRAMESIZE_SXGA) {
            tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_SXGA, CAMERA_FB_IN_PSRAM, 1, 2, "JPEG-SXGA-PSRAM" };
          } else if (camRequestedSize == FRAMESIZE_HD) {
            tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_HD, CAMERA_FB_IN_PSRAM, 1, 2, "JPEG-HD-PSRAM" };
          } else if (camRequestedSize == FRAMESIZE_XGA) {
            tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_XGA, CAMERA_FB_IN_PSRAM, 2, 2, "JPEG-XGA-PSRAM-FB2" };
            tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_XGA, CAMERA_FB_IN_PSRAM, 1, 2, "JPEG-XGA-PSRAM-FB1" };
          } else if (camRequestedSize == FRAMESIZE_VGA) {
            tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_VGA, CAMERA_FB_IN_PSRAM, 2, 4, "JPEG-VGA-PSRAM" };
          }
          // Fallback ladder: XGA -> SVGA -> VGA so high-res works reliably without locking down to low-res.
          if (camRequestedSize != FRAMESIZE_XGA && camRequestedSize != FRAMESIZE_SVGA && camRequestedSize != FRAMESIZE_VGA) {
            tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_XGA, CAMERA_FB_IN_PSRAM, 1, 2, "JPEG-XGA-PSRAM" };
          }
        } else if (camSensorKind == CAM_SENSOR_OV3660) {
          tries[nTry++] = { PIXFORMAT_JPEG, CAM_HW_FRAME_SIZE_OV3660, CAMERA_FB_IN_PSRAM, 2, 4, "JPEG-SXGA-PSRAM" };
        }
        tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_SVGA, CAMERA_FB_IN_PSRAM, 2, 4, "JPEG-SVGA-PSRAM" };
        tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_VGA, CAMERA_FB_IN_PSRAM, 2, 4, "JPEG-VGA-PSRAM" };
        tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_CIF, CAMERA_FB_IN_PSRAM, 1, 4, "JPEG-CIF-PSRAM" };
        tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_QVGA, CAMERA_FB_IN_PSRAM, 1, 4, "JPEG-QVGA-PSRAM" };
      }
      // M21-45 / GC2145 soft-JPEG path in PSRAM: 2 frame buffers (CAMERA_GRAB_LATEST) lets DMA
      // capture the next frame while CPU encodes the current one (nearly 2x smoother moving-egg FPS),
      // with FB1 and QVGA automatic fallbacks.
      tries[nTry++] = { PIXFORMAT_RGB565, FRAMESIZE_VGA, CAMERA_FB_IN_PSRAM, 2, 1, "RGB-VGA-PSRAM-FB2" };
      tries[nTry++] = { PIXFORMAT_RGB565, FRAMESIZE_VGA, CAMERA_FB_IN_PSRAM, 1, 1, "RGB-VGA-PSRAM-FB1" };
      tries[nTry++] = { PIXFORMAT_RGB565, FRAMESIZE_QVGA, CAMERA_FB_IN_PSRAM, 1, 1, "RGB-QVGA-PSRAM" };
      tries[nTry++] = { PIXFORMAT_YUV422, FRAMESIZE_QVGA, CAMERA_FB_IN_PSRAM, 1, 1, "YUV-QVGA-PSRAM" };
    }
    if (!camSkipHwJpeg) {
      tries[nTry++] = { PIXFORMAT_JPEG, CAM_HW_FRAME_SIZE_NOPSRAM, CAMERA_FB_IN_DRAM, 1, CAM_MIN_PROBE_FPS, "JPEG-VGA-DRAM" };
      tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_CIF, CAMERA_FB_IN_DRAM, 1, CAM_MIN_PROBE_FPS, "JPEG-CIF-DRAM" };
      tries[nTry++] = { PIXFORMAT_JPEG, FRAMESIZE_QVGA, CAMERA_FB_IN_DRAM, 1, CAM_MIN_PROBE_FPS, "JPEG-QVGA-DRAM" };
    }
    if (havePsram) {
      tries[nTry++] = { PIXFORMAT_RGB565, FRAMESIZE_QVGA, CAMERA_FB_IN_DRAM, 1, 1, "RGB-QVGA-DRAM" };
    }
    tries[nTry++] = { PIXFORMAT_RGB565, FRAMESIZE_QQVGA, CAMERA_FB_IN_DRAM, 1, 1, "RGB-QQVGA-DRAM" };
    tries[nTry++] = { PIXFORMAT_YUV422, FRAMESIZE_QQVGA, CAMERA_FB_IN_DRAM, 1, 1, "YUV-QQVGA-DRAM" };

    for (int ti = 0; ti < nTry; ti++) {
      // After first JPEG 0x106, skip the rest of the JPEG attempts this pass.
      if (camSkipHwJpeg && tries[ti].fmt == PIXFORMAT_JPEG) continue;
      // Soft RGB/YUV at VGA panics DRAM-only boards - allow VGA only when in PSRAM.
      if (tries[ti].fmt != PIXFORMAT_JPEG && tries[ti].loc == CAMERA_FB_IN_DRAM &&
          tries[ti].size >= FRAMESIZE_VGA) {
        continue;
      }
      camLiveSize = tries[ti].size;
      camSafeDeinit();
      camPowerCycle();
      camFlashOff();

      camera_config_t cfg;
      camFillPins(&cfg);
      cfg.pixel_format = tries[ti].fmt;
      cfg.frame_size = tries[ti].size;
      cfg.fb_count = tries[ti].fbCount;
      cfg.fb_location = tries[ti].loc;
      // esp32-camera requires CAMERA_GRAB_WHEN_EMPTY when fb_count == 1;
      // CAMERA_GRAB_LATEST is only valid with fb_count >= 2.
      cfg.grab_mode = (cfg.fb_count > 1) ? CAMERA_GRAB_LATEST : CAMERA_GRAB_WHEN_EMPTY;
      if (tries[ti].fmt == PIXFORMAT_JPEG) {
        cfg.jpeg_quality = CAM_JPEG_QUALITY;
      }

      esp_err_t err = esp_camera_init(&cfg);
      if (err != ESP_OK) {
        char ebuf[64];
        snprintf(ebuf, sizeof(ebuf), "%s init err: %s", tries[ti].tag, esp_err_to_name(err));
        camSetLastError(ebuf);
        Serial.printf("cam %s fail (%s)\n", tries[ti].tag, esp_err_to_name(err));
        camSafeDeinit();
        if (err == ESP_ERR_NOT_SUPPORTED) {
          if (tries[ti].fmt == PIXFORMAT_JPEG) {
            sawJpegRejected = true;
            camSkipHwJpeg = true;
            Serial.println("JPEG 0x106 - non-HW-JPEG sensor; legacy soft RGB-QVGA next");
          } else {
            sawProbeFail = true;
            camSensorUnsupported = true;
            Serial.println("Sensor SCCB/I2C dead - stop format storm (check FPC + 5V)");
            break;
          }
        }
        continue;
      }

      digitalWrite(PWDN_GPIO_NUM, LOW);
      camFbCount = (uint8_t)cfg.fb_count;
      camFbInPsram = (cfg.fb_location == CAMERA_FB_IN_PSRAM);
      sensor_t* s = esp_camera_sensor_get();
      if (s) {
        camSensorTag = tries[ti].tag;
        camIdentifySensor(s);  // real PID -> verify 0x5640; report mismatch if different
        if (camSensorKind == CAM_SENSOR_GC2145) {
          if (tries[ti].fmt != PIXFORMAT_JPEG && tries[ti].size > CAM_SOFT_FRAME_SIZE) {
            Serial.println("GC2145 soft >QVGA - skip (keep Live responsive)");
            camSafeDeinit();
            continue;
          }
        }
      }
      camTuneSensor(s);
      Serial.printf("Camera init %s - waiting for frame...\n", tries[ti].tag);

      camera_fb_t* test = NULL;
      for (int attempt = 0; attempt < 8 && !test; attempt++) {
        delay(attempt == 0 ? 250 : 120);
        test = esp_camera_fb_get();
      }
      if (!test) {
        camSetLastError("no first frame");
        Serial.printf("No first frame (%s) - next mode\n", tries[ti].tag);
        camSafeDeinit();
        continue;
      }
      camActualW = (uint16_t)test->width;
      camActualH = (uint16_t)test->height;
      bool firstJpgOk = (test->format != PIXFORMAT_JPEG) ||
                        (test->len >= 200 && test->buf[0] == 0xFF && test->buf[1] == 0xD8 &&
                         jpegHasEoi(test->buf, test->len));
      Serial.printf("First frame %dx%d fmt=%u len=%u pid=0x%04X jpeg=%s (%s)\n",
                    test->width, test->height, (unsigned)test->format,
                    (unsigned)test->len, (unsigned)camSensorPid,
                    (test->format == PIXFORMAT_JPEG) ? (firstJpgOk ? "OK(SOI+EOI)" : "CORRUPT") : "RAW",
                    tries[ti].tag);
      esp_camera_fb_return(test);
      if (!firstJpgOk) {
        camCaptureErr++;
        camSetLastError("first JPEG failed SOI/EOI check");
        Serial.printf("Corrupt first JPEG (%s) - next mode\n", tries[ti].tag);
        camSafeDeinit();
        continue;
      }
      // Reject a resolution that cannot sustain its stability floor.
      if (tries[ti].fmt == PIXFORMAT_JPEG && !camFrameRateProbe(tries[ti].tag, tries[ti].minFps)) {
        Serial.printf("CAM %s below %u FPS - try smaller frame\n",
                      tries[ti].tag, (unsigned)tries[ti].minFps);
        camSafeDeinit();
        continue;
      }
      // OV5640 2x2-binned sensor crop (VGA/SVGA only; XGA/UXGA/5MP stay full native FOV).
      if (s && s->set_res_raw) {
        zoomCameraIn(s);
        if (camZoom > 1.01f && !camFrameRateProbe("ZOOM", tries[ti].minFps)) {
          Serial.println("Zoom FPS too low - restore full FOV");
          if (s->set_framesize) s->set_framesize(s, camLiveSize);
          if (s->set_quality) s->set_quality(s, CAM_JPEG_QUALITY);
          camZoom = 1.0f;
        }
        delay(120);
        camera_fb_t* check = esp_camera_fb_get();
        if (!check || !check->buf || check->len < 200) {
          if (check) esp_camera_fb_return(check);
          Serial.println("Zoom-in killed frames - fall back to plain FOV");
          if (s->set_framesize) s->set_framesize(s, camLiveSize);
          if (s->set_quality) s->set_quality(s, CAM_JPEG_QUALITY);
          camZoom = 1.0f;
          check = esp_camera_fb_get();
        }
        if (!check || !check->buf || check->len < 200) {
          if (check) esp_camera_fb_return(check);
          camSetLastError("post-init frame failed");
          Serial.printf("Post-init frame dead (%s) - next mode\n", tries[ti].tag);
          camSafeDeinit();
          continue;
        }
        camActualW = (uint16_t)check->width;
        camActualH = (uint16_t)check->height;
        Serial.printf("Post-zoom frame %dx%d len=%u zoom=%.2f\n",
                      check->width, check->height, (unsigned)check->len, camZoom);
        esp_camera_fb_return(check);
      } else {
        Serial.println("Stable FOV locked - no sensor crop available");
        camZoom = 1.0f;
      }
      // set_res_raw()/set_framesize() reload OV5640 register tables. Re-assert
      // the full OV5640 image profile LAST so crop/fallback cannot undo settings.
      if (s) {
        camApplyEggExposure(s);
        if (camSensorKind == CAM_SENSOR_OV5640) {
          Serial.println("CAM OV5640 exposure re-applied after sensor window");
        }
      }
      if (camPidMatched) camSetLastError("none");
      Serial.printf("Camera OK %s (%ux%u) zoom=%.2f xclk=%u q=%d fb=%u grab=LATEST\n",
                    tries[ti].tag, (unsigned)camActualW, (unsigned)camActualH,
                    camZoom, (unsigned)camXclkHz, CAM_JPEG_QUALITY, (unsigned)cfg.fb_count);
      camFlashOff();
      camJpgOkAt = millis();
      camProbeFailStreak = 0;
      camSensorUnsupported = false;
      camPublishStart();
      camInitStarted = true;
      cameraOn = true;
      camReiniting = false;
      camInitBusy = false;
      camPwmLive = false;
      camPrintDiagnostics();
#if EGG_DEVKIT
      servoReattach();
#endif
      return true;
    }
  }

  camXclkHz = CAM_XCLK_HZ;
  if (camProbeFailStreak < 250) camProbeFailStreak++;
  if (strcmp(camLastError, "none") == 0) camSetLastError("no working camera mode");
  Serial.println("Camera FAIL - no working mode (will retry slowly)");
  if (sawJpegRejected && !sawProbeFail) {
    Serial.println("Sensor answered but JPEG mode refused - YUV/RGB DRAM also failed.");
    Serial.println("Enable PSRAM (Tools) or check 5V / FPC seating.");
  } else if (camSensorUnsupported || sawProbeFail) {
    Serial.println("Sensor probe failed. Check:");
    Serial.println("  1) FPC ribbon fully seated (contacts toward board)");
    Serial.println("  2) Regulated 5V (>=2A) supply + GND (not weak USB/3V3 alone)");
    Serial.println("  3) Tools: AI Thinker ESP32-CAM + PSRAM Enabled, flash CAM USB");
  } else if (!havePsram) {
    Serial.println("Also: Board=AI Thinker ESP32-CAM | PSRAM=Enabled | USB=CAM");
  }
  camInitStarted = false;
  cameraOn = false;
  camReiniting = false;
  camInitBusy = false;
  camPrintDiagnostics();
  return false;
}

// Safely switch between configured OV5640 resolution profiles (VGA/SVGA/XGA/UXGA/5MP).
// Validates PSRAM availability and falls back to SVGA if a high-res mode fails.
static bool camSwitchResolutionProfile(const char* profileArg, char* msgOut, size_t msgCap) {
  auto setMsg = [&](const char* m) {
    if (msgOut && msgCap > 0) {
      strncpy(msgOut, m, msgCap - 1);
      msgOut[msgCap - 1] = '\0';
    }
  };
  if (!profileArg || !profileArg[0]) {
    setMsg("empty profile name");
    return false;
  }
  const CamResProfile* target = nullptr;
  for (size_t i = 0; i < kOv5640ProfileCount; i++) {
    if (strcasecmp(profileArg, kOv5640Profiles[i].name) == 0) {
      target = &kOv5640Profiles[i];
      break;
    }
  }
  if (!target && (strcasecmp(profileArg, "qsxga") == 0 || strcasecmp(profileArg, "max") == 0)) {
    target = &kOv5640Profiles[kOv5640ProfileCount - 1];  // 5MP 2592x1944
  }
  if (!target) {
    setMsg("unknown profile (use vga, svga, xga, uxga, 5mp)");
    return false;
  }
  if (target->ov5640Only && camSensorKind != CAM_SENSOR_OV5640) {
    setMsg("5MP profile requires OV5640 (PID 0x5640)");
    return false;
  }
  size_t psramBytes = ESP.getPsramSize();
  if (target->requiresPsram && (!psramFound() || psramBytes < 1024UL * 1024UL)) {
    setMsg("profile requires PSRAM");
    return false;
  }
  if (target->size == FRAMESIZE_5MP && psramBytes < 3UL * 1024UL * 1024UL) {
    setMsg("5MP requires >=3MB PSRAM");
    return false;
  }
  if (camInitBusy) {
    setMsg("camera init busy");
    return false;
  }
  framesize_t prev = camRequestedSize;
  camRequestedSize = target->size;
  bool ok = initCamera(true);
  if (!ok || camLiveSize != target->size) {
    // Roll back to safe SVGA default if requested high-res mode could not hold.
    camRequestedSize = (prev == target->size) ? FRAMESIZE_SVGA : prev;
    if (!ok) initCamera(true);
    char buf[96];
    snprintf(buf, sizeof(buf), "requested %s failed; running %s (%dx%d)",
             target->name, camProfileName(camLiveSize),
             (int)resolution[camLiveSize].width, (int)resolution[camLiveSize].height);
    setMsg(buf);
    return false;
  }
  char buf[96];
  snprintf(buf, sizeof(buf), "switched to %s (%ux%u, fb=%u)",
           target->name, (unsigned)camActualW, (unsigned)camActualH, (unsigned)camFbCount);
  setMsg(buf);
  return true;
}

#if !EGG_DEVKIT
// Keep CAM online forever: Wiâ€‘Fi reconnect, laptop URL restore, JPEG/camera revive.
void serviceCamKeepAlive() {
  // 1) Wiâ€‘Fi â€” reconnect fast, rotate SSIDs, never give up.
  if (WiFi.status() == WL_CONNECTED) {
    if (wifiLostAt != 0) {
      wifiReconnectCount++;
      Serial.printf("WiFi RECOVERED rssi=%d reconnects=%u\n",
                    (int)WiFi.RSSI(), (unsigned)wifiReconnectCount);
    }
    wifiLostAt = 0;
    wifiSwitching = false;
  } else {
    if (wifiLostAt == 0) {
      wifiLostAt = millis();
      wifiDisconnectCount++;
      Serial.printf("WiFi LOST rssi=%d disconnects=%u â€” will retry\n",
                    (int)WiFi.RSSI(), (unsigned)wifiDisconnectCount);
    }
    unsigned long lostMs = millis() - wifiLostAt;
    // Kick sooner ï¿½ extender drops were leaving Live black too long.
    if (millis() - lastWifiKickAt >= 2000UL) {
      lastWifiKickAt = millis();
      Serial.printf("WiFi DOWN %lus ï¿½ reconnect (always-on)\n", lostMs / 1000UL);
      wifiSwitching = true;
      WiFi.setSleep(false);
      connectSavedWifi();
    }
    // No radio-off bounce and no esp_restart here ï¿½ those watchdogs
    // crashed the CAM while internet was still up. Reconnect only.
  }

  // 2) Laptop URL — if stuck on slow tunnel, probe LAN every 10s so CAM jumps back
  // to fast 25 FPS LAN push as soon as the farm PC is reachable (e.g. after backend restart).
  if (WiFi.status() == WL_CONNECTED && farmBackendIsHttps() && farmPreferLan()) {
    static unsigned long lastLanProbe = 0;
    if (millis() - lastLanProbe >= 10000UL) {
      lastLanProbe = millis();
      int a = 0, b = 0, c = 0, d = 0;
      const char* p = strstr(FARM_BACKEND_URL, "://");
      p = p ? p + 3 : FARM_BACKEND_URL;
      if (sscanf(p, "%d.%d.%d.%d", &a, &b, &c, &d) == 4 && probeLaptop(IPAddress(a, b, c, d))) {
        Serial.println("LAN recovered — switching from tunnel back to fast LAN push");
        lanPushFailStreak = 0;
        hbFails = 0;
        applyBackend(FARM_BACKEND_URL);
      }
    }
  } else if (WiFi.status() == WL_CONNECTED && !farmBackendIsHttps() && hbFails >= 3 && strlen(FARM_BACKEND_URL) > 0) {
    static unsigned long lastUrlFix = 0;
    if (millis() - lastUrlFix >= 20000UL) {
      lastUrlFix = millis();
      farmUseTunnel("keep-alive HB fails");
    }
  }

  // 3) Camera sensor â€” must produce JPEG or /watch stays blank forever.
  // Fast 8s re-init storms (esp. 0x106) fragment the heap â†’ lwIP pbuf_free assert.
  // Never nest force re-init while camboot/initCamera is still running (crash loop).
  static unsigned long jpgZeroSince = 0;
  if (camInitBusy || camReiniting) {
    return;
  }
  if (!cameraOn) {
    // Backoff: 15s â†’ 45s â†’ 90s â†’ 180s (cap). Sensor missing won't heal by hammering.
    unsigned long gapMs = 15000UL;
    if (camProbeFailStreak >= 6) gapMs = 180000UL;
    else if (camProbeFailStreak >= 4) gapMs = 90000UL;
    else if (camProbeFailStreak >= 2) gapMs = 45000UL;
    if (camSensorUnsupported && camProbeFailStreak >= 2) {
      if (gapMs < 60000UL) gapMs = 60000UL;
    }
    if (camReinitAt == 0) camReinitAt = millis() + 20000UL;  // let boot finish first
    if ((long)(millis() - camReinitAt) >= 0) {
      camReinitAt = millis() + gapMs;
      Serial.printf("Camera offline â€” re-init (streak=%u next=%lus)\n",
                    (unsigned)camProbeFailStreak, gapMs / 1000UL);
      if (initCamera(true)) {
        Serial.println("Camera back ONLINE");
      }
    }
  } else if (camJpgLen < 200) {
    if (jpgZeroSince == 0) jpgZeroSince = millis();
    // Encode/push may have failed on first try ï¿½ retry before tearing down sensor.
    if (millis() - jpgZeroSince > 1500UL) {
      camSoftJpgWorkEnsure();
#if CAM_PUSH_ENABLE
      camPushStartEarly();
#endif
      camPublishStart();
    }
    // DRAM-only GC2145: force re-init while soft-JPG is OOM ? InstrFetch panic.
    // Prefer wait/retry; only re-init when PSRAM exists (or after a long wait).
    const bool dramOnly = !(psramFound() && ESP.getPsramSize() >= 1024UL * 1024UL);
    const uint32_t reinitAfter = dramOnly ? 45000UL : 8000UL;
    if (millis() - jpgZeroSince > reinitAfter) {
      jpgZeroSince = millis();
      Serial.printf("jpg=0 for %us ï¿½ force camera re-init\n",
                    (unsigned)(reinitAfter / 1000UL));
      if (!initCamera(true)) {
        // Do not ESP.restart() on probe fail â€” that caused reboot loops + pbuf assert.
        Serial.println("Re-init failed â€” keep Wiâ€‘Fi, retry later");
        camReinitAt = millis() + 30000UL;
      } else {
        camSoftJpgWorkEnsure();
#if CAM_PUSH_ENABLE
        camPushStartEarly();
#endif
        camPublishStart();
      }
    }
    // No soft reboot on jpg=0 ï¿½ re-init only. A restart loop killed Live
    // while the tunnel was still reachable.
  } else if (camTlsBusy) {
    // Encode pauses during HTTPS â€” do not treat that as a dead camera.
    jpgZeroSince = 0;
    if (camJpgOkAt > 0) camJpgOkAt = millis();
  } else if (camJpgOkAt > 0 && millis() - camJpgOkAt > 20000UL) {
    jpgZeroSince = 0;
    Serial.println("JPEG stall 20s â€” re-init camera");
    if (!initCamera(true)) {
      Serial.println("Re-init failed â€” keep Wiâ€‘Fi, retry later");
      camReinitAt = millis() + 30000UL;
    }
  } else if (camJpgOkAt > 0 && millis() - camJpgOkAt > 10000UL) {
    jpgZeroSince = 0;
    camPublishStart();
  } else {
    jpgZeroSince = 0;  // healthy encode - next jpg=0 stall waits a full 8s
  }

  // Encode keeps making JPEGs but laptop never receives them -> black Live Camera.
  // Soft-reboot recovers without a USB cable (was wedged ~18min until DTR reset).
  static uint32_t lastPushedSeen = 0;
  static unsigned long pushStallSince = 0;
  const bool lanStreamActive =
    (camLastLanServeAt != 0 && (uint32_t)(millis() - camLastLanServeAt) < 6000UL);
  if (cameraOn && camJpgSeq > 0 && WiFi.status() == WL_CONNECTED) {
    if (camJpgPushed != lastPushedSeen || lanStreamActive) {
      lastPushedSeen = camJpgPushed;
      pushStallSince = 0;
    } else if (camJpgSeq > camJpgPushed + 2) {
      if (pushStallSince == 0) {
        pushStallSince = millis();
      } else if (millis() - pushStallSince > 12000UL) {
        if (!farmBackendIsHttps() && FARM_PUBLIC_URL[0]) {
          Serial.println("PUSH stall ï¿½ switch to tunnel (no reboot)");
          lanPushFailStreak = 8;
          farmUseTunnel("push stall");
          pushStallSince = millis();
        }
      }
    }
  } else {
    pushStallSince = 0;
  }
}
#endif

static void camBootTask(void*) {
  size_t before =
    heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  Serial.printf("CAM boot largest_int=%u (need ~30720 DMA)\n", (unsigned)before);
  cameraOn = initCamera();
  // Never start encode/push on a dead sensor ï¿½ races HB and asserts lwIP pbuf_free.
  if (cameraOn) {
    // Order matters on DRAM-only GC2145:
    // 1) soft-JPG work buf  2) push (small)  3) encode (medium)
    // Old order (encode 32K first) left largest_intï¿½3KB ? push + to_jpg both dead.
    camSoftJpgWorkEnsure();
#if !EGG_DEVKIT && CAM_PUSH_ENABLE
    camPushStartEarly();
#endif
    camPublishStart();
  } else {
    Serial.println("Camera offline ï¿½ encode/push deferred until sensor answers");
    camReinitAt = millis() + 30000UL;
  }
  vTaskDelete(NULL);
}

void applyBackend(const char* base) {
  if (!base || !base[0]) return;
  if (strcmp(activeBackend, base) == 0 && urlStatus.length()) return;
  strncpy(activeBackend, base, sizeof(activeBackend) - 1);
  activeBackend[sizeof(activeBackend) - 1] = 0;
  urlStatus = String(activeBackend) + "/api/status";
  urlFrame = String(activeBackend) + "/api/frame";
  urlFrameAlt = String(activeBackend) + "/frame";
  urlInspect = String(activeBackend) + "/api/inspect";
  urlWeight = String(activeBackend) + "/weight";
#if !SIMPLE_CELL_UI
  Serial.printf("Laptop backend %s\n", activeBackend);
#endif
}

void refreshStreamUrl() {
  IPAddress ip = cameraAp ? WiFi.softAPIP() : WiFi.localIP();
  streamUrl = String("http://") + ip.toString() + ":81/mjpeg";
}

bool probeLaptop(const IPAddress& ip) {
  // Extender needs a longer TCP probe than 120â€“900 ms.
  if (!takeHttpOut(50)) return false;
  WiFiClient cli;
  bool ok = false;
  for (int i = 0; i < 3 && !ok; i++) {
    if (i) delay(80);
    ok = cli.connect(ip, 8000, 2000);
  }
  if (ok) cli.stop();
  giveHttpOut();
  return ok;
}

void startLaptopSearch() {
  if (cameraAp || WiFi.status() != WL_CONNECTED) return;
  findOctet = 2;
  Serial.printf("Looking for the laptop on WiFi %s\n", WiFi.SSID().c_str());
}

// Extender names end in -ext and often hide the laptop. The router name is the same without -ext.
bool mainWifiName(char* out, size_t n) {
  const char* s = WIFI_SSID;
  size_t len = strlen(s);
  if (len < 5 || strcmp(s + len - 4, "-ext") != 0 || n <= len - 4) return false;
  memcpy(out, s, len - 4);
  out[len - 4] = 0;
  return true;
}

void beginMainWifi() {
  // Disabled: auto-roam off a working extender caused wifi=6 / rssi=0 dropouts.
  // Keep STA on secrets.h WIFI_SSID. Switch SSID only by reflashing secrets.
  (void)triedMainWifi;
  Serial.println("Stay on current WiFi (auto main-router roam disabled)");
}

void findLaptopStep() {
  // Tunnel-sticky: do NOT yank Live back to LAN on a lucky probe.
  // Extender isolation often answers TCP once then black-screens Live again.
  if (farmBackendIsHttps()) {
    static unsigned long lastLanRetry = 0;
    // Only retry LAN when secrets still prefer LAN (http://ï¿½). Tunnel-first
    // secrets never leave HTTPS ï¿½ that was the black Live loop.
    if (farmPreferLan() && millis() - lastLanRetry > 60000UL && WiFi.status() == WL_CONNECTED && !wifiSwitching) {
      lastLanRetry = millis();
      int a = 0, b = 0, c = 0, d = 0;
      const char* p = strstr(FARM_BACKEND_URL, "://");
      p = p ? p + 3 : FARM_BACKEND_URL;
      if (sscanf(p, "%d.%d.%d.%d", &a, &b, &c, &d) == 4 && probeLaptop(IPAddress(a, b, c, d))) {
        // Probe alone is not enough ï¿½ stay on tunnel unless secrets are LAN.
        Serial.println("LAN probe ok ï¿½ stay on tunnel (extender safe)");
      }
    }
    return;
  }
  if (laptopSweepDone || cameraAp || wifiSwitching || WiFi.status() != WL_CONNECTED) return;
  if (findOctet < 2) {
    // With a fixed secrets.h URL, keep using it â€” IP sweep races heartbeat â†’ http=-1.
    if (hbFails >= 2 && millis() >= findPauseUntil) {
      if (strlen(FARM_PUBLIC_URL) > 0) {
        farmUseTunnel("findLaptop HB fails");
        findPauseUntil = millis() + 30000UL;
      } else if (strlen(FARM_BACKEND_URL) > 0) {
        applyBackend(FARM_BACKEND_URL);
        findPauseUntil = millis() + 15000UL;
      } else {
        startLaptopSearch();
      }
    }
    return;
  }
  IPAddress me = WiFi.localIP();
  IPAddress gw = WiFi.gatewayIP();
  int mine = (int)me[3];
  int gate = (int)gw[3];
  while (findOctet == mine || findOctet == gate) findOctet++;
  if (findOctet > 254) {
    // Keep using secrets.h URL even if the TCP probe raced Wiâ€‘Fi startup.
    if (strlen(FARM_BACKEND_URL) > 0) {
      applyBackend(FARM_BACKEND_URL);
      Serial.println("Using saved laptop URL â€” keep backend open on :8000");
    } else if (hbFails == 0 && strlen(activeBackend) > 0) {
      Serial.println("Laptop OK (saved backend) â€” skip WiFi sweep");
    } else {
      Serial.println("Laptop not on this WiFi.");
    }
    laptopSweepDone = true;
    findOctet = 0;
    return;
  }
  IPAddress ip(me[0], me[1], me[2], (uint8_t)findOctet);
  findOctet++;
  if (!probeLaptop(ip)) return;
  char url[40];
  snprintf(url, sizeof(url), "http://%u.%u.%u.%u:8000", ip[0], ip[1], ip[2], ip[3]);
  applyBackend(url);
  findOctet = 0;
  laptopSweepDone = true;
  hbFails = 0;
#if !SERIAL_WEIGHT_ONLY
  Serial.println("Laptop found");
#endif
}

void goOnline() {
  if (stationOn) return;
  stationOn = true;

#if EGG_DEVKIT
  cameraOn = false;
  loadFactor();
  if (factor < FACTOR_MIN || factor > FACTOR_MAX) {
    factor = FACTOR_DEFAULT;
    saveFactor();
  }
  bool cellOk = openLoadCell();
  scale.set_scale(factor);
#if !SCALE_ONLY
  // Quiet servo bring-up ï¿½ NO entrance/gate bursts before HX711 tare.
  if (!servoDriverOk) servoDriverInit();
  servoWriteUs(SERVO_SIZE_PIN, PUSH_HOME_US);
  servoWriteUs(SERVO_REJECT_PIN, SORT_MID_US);
  gatePwmUs = GATE_CENTER_US;
  gateTargetUs = GATE_CENTER_US;
  digitalWrite(ENTRANCE_PIN, LOW);
  entranceAt = 0;
  entranceOpen = false;
  gateAngle = 0;
  camGateDown = true;
  beltSlowForScan = false;
  beltOn = true;
  startBelt();
  gateAngle = 0;
  gateLatchedSide = 0;
#else
  entranceOpen = false;
  beltOn = false;
  stopBelt();
#endif
  needIdlePrint = false;
  announceEggRemoved = false;
  eggSession = false;
  eggSeenHits = 0;
#if GATE_FROM_FARM
  awaitNextEgg = true;
#else
  awaitNextEgg = false;
#endif
  mustSeeEmpty = false;
  clearSinceAt = 0;
  eggResultPrinted = false;
  weightShown = false;
  idleShownOk = false;
  sessionDone = false;
  weighCooldownUntil = millis() + 800UL;
  eggCount = 0;
  settleN = 0;
  lastAutoZeroAt = millis();
  // Fast boot ï¿½ no settle delay before tare.
  bool hxOk = cellOk;
#if GATE_FROM_FARM
  applyBackend(FARM_BACKEND_URL);
  // WiFi already begun in setup (or will retry in loop) ï¿½ do not block here.
  WiFi.setSleep(false);
#endif
#if !SCALE_ONLY && !SIMPLE_CELL_UI
  delay(50);
#endif
#if SCALE_ONLY
  // ---- Boot: wiring map ? prove empty is quiet ? ZERO ? ready ----
  // 4658 g / -55000 g in your log = raw mode-hop (loose E+/E-/A+/A- or pad rub),
  // not an egg. Refuse "ready" until empty span is small.
  scaleBenchReady = false;
  pinMode(ENTRANCE_PIN, OUTPUT);
  pinMode(SERVO_GATE_PIN, OUTPUT);
  pinMode(SERVO_PUSH_PIN, OUTPUT);
  pinMode(SERVO_SORT_PIN, OUTPUT);
  pinMode(SERVO_QUALITY_PIN, OUTPUT);
  digitalWrite(ENTRANCE_PIN, LOW);
  digitalWrite(SERVO_GATE_PIN, LOW);
  digitalWrite(SERVO_PUSH_PIN, LOW);
  digitalWrite(SERVO_SORT_PIN, LOW);
  digitalWrite(SERVO_QUALITY_PIN, LOW);

  calIsSoftAuto = false;
  factor = 4.0f;
  gPerCount = 0.25f;
  calRestD = 0;
  calKnownG = 50.0f;
  scale.set_scale(factor);

  long restRaw = 0;
  bool quietOk = false;
  for (int attempt = 1; attempt <= 8 && !quietOk; attempt++) {
    long buf[24];
    int n = 0;
    unsigned long t0 = millis();
    while (n < 24 && (millis() - t0) < 4000UL) {
      long a = 0;
      if (hxReadOnce(&a) && hxRawOk(a) && !hxStuck(a)) {
        buf[n++] = a;
      }
      delay(5);
      yield();
    }
    if (n < 12) {
      delay(500);
      continue;
    }
    long lo = buf[0], hi = buf[0], sum = 0;
    for (int i = 0; i < n; i++) {
      if (buf[i] < lo) lo = buf[i];
      if (buf[i] > hi) hi = buf[i];
      sum += buf[i];
    }
    long span = hi - lo;
    restRaw = sum / n;
    if (span <= 80L) quietOk = true;
  }

  if (!quietOk) {
    scaleBenchReady = false;
  } else {
    applyEmptyZero(restRaw, "boot resting zero");
    idleAdc = restRaw;
    emptyAdc = restRaw;
    haveIdle = true;
    scale.set_offset(restRaw);
    hxLastRaw = restRaw;
    forceResetDEma = true;
    dEmaAbs = 0;
    serialLastD = 0;
    padEmptyLatched = true;
    sawEmptySinceWeigh = true;
    mustSeeEmpty = false;
    needForceRezero = false;
    padEmptyBaseD = 0;
    nextEggArmAfter = 0;
    eggResultPrinted = false;
    hxOk = true;
    scaleBenchReady = true;
    Serial.println("current weight: 0.00 g");
  }
#else
  // Quiet tare ï¿½ HX711 only.
#if !SIMPLE_CELL_UI
  Serial.println("HX711 quiet tare ï¿½ wood EMPTY");
  delay(800);
#endif
  bool tare2 = tareMedianNow("boot");
#if !SIMPLE_CELL_UI
  bootComponentCheck(tare2);
#endif
  hxOk = tare2 && haveIdle;
  if (tare2) {
    saveFactor();
#if !SIMPLE_CELL_UI
    Serial.printf("[OK]   HX711 idle=%ld factor=%.2f tareSpan=%ld%s\n",
                  idleAdc, factor, lastTareSpan, tareSuspect ? " WEAK" : "");
    if (tareSuspect || lastTareSpan > 120) {
      Serial.println("*** Soft tare ï¿½ IoT will keep auto-zeroing empty pad ***");
    }
#endif
  } else {
#if !SIMPLE_CELL_UI
    Serial.println("*** HX711 weak ï¿½ keep pad empty; type t ***");
#endif
#if AUTO_TARE_C50
    autoSoftC50IfNeeded();
#endif
  }

#if SIMPLE_CELL_UI
  // Instant ready ï¿½ one quick sample then UI (no multi-second wait).
  {
    long a = 0;
    if (readAdc(&a) && hxRawOk(a) && !hxStuck(a)) hxLastRaw = a;
    else if (hxReadOnce(&a) && hxRawOk(a)) hxLastRaw = a;
    long z0 = emptyAdc != 0 ? emptyAdc : idleAdc;
    long d0 = 0;
    if (hxRawOk(hxLastRaw) && hxRawOk(z0)) {
      d0 = hxLastRaw - z0;
      if (d0 < 0) d0 = -d0;
    }
    float preG = cellGramsFromD(d0);
    if (preG > LIVE_MAX_G) preG = LIVE_MAX_G;
    if (hxRawOk(hxLastRaw)) {
      applyEmptyZero(hxLastRaw, "boot zero");
      idleAdc = hxLastRaw;
      emptyAdc = hxLastRaw;
      bootTareAdc = hxLastRaw;
      scale.set_offset(hxLastRaw);
    }
    padEmptyLatched = true;
    sawEmptySinceWeigh = true;
    mustSeeEmpty = false;
    needForceRezero = false;
    padEmptyBaseD = 0;
    forceResetDEma = true;
    dEmaAbs = 0;
    weighCooldownUntil = 0;
    nextEggArmAfter = 0;
    entranceScaleQuietUntil = 0;
    scaleUiPhase = 0;
    scaleUiBoot(preG);
    lastWt = millis();  // boot tare succeeded ï¿½ allow live poll
  }
#else
  {
    unsigned long t0 = millis();
    int good = 0;
    Serial.println();
    Serial.println("HX711 ready checkï¿½");
    EGG_FLUSH();
    while (millis() - t0 < 10000UL && good < 6) {
      long a = 0;
      if (readAdc(&a) && hxRawOk(a) && !hxStuck(a)) {
        good++;
        hxLastRaw = a;
        if (!haveIdle) applyEmptyZero(a, "ready-wait");
      } else {
        good = 0;
      }
      delay(120);
    }
    Serial.println();
    if (haveIdle && good >= 4) {
      Serial.println("========== HX711 READY ==========");
      Serial.printf("idle=%ld  raw=%ld  factor=%.4f\n", idleAdc, hxLastRaw, factor);
      Serial.println("Put egg on CELL ? ARRIVE ? WEIGH ? RESULT");
      Serial.println("=================================");
    } else {
      Serial.println("========== HX711 READY (weak) ==========");
      Serial.printf("lastRaw=%ld ï¿½ auto-zero will keep trying\n", hxLastRaw);
      Serial.println("========================================");
#if AUTO_TARE_C50
      autoSoftC50IfNeeded();
#endif
    }
    if (hxRawOk(hxLastRaw)) {
      applyEmptyZero(hxLastRaw, "pre-health zero");
      idleAdc = hxLastRaw;
      emptyAdc = hxLastRaw;
      bootTareAdc = hxLastRaw;
      scale.set_offset(hxLastRaw);
    }
    delay(200);
    int hxGrade = hxStabilityCheck("boot");
    if (hxGrade == 0 && lastTareSpan > 120) {
      Serial.println("*** Fix HX711 mount/wiring before trusting Weight ***");
    } else if (hxGrade >= 1 && lastTareSpan <= 80) {
      Serial.printf("Wiring OK (tare iqr=%ld) ï¿½ ready to weigh\n", lastTareSpan);
    }
    padEmptyLatched = true;
    sawEmptySinceWeigh = true;
    mustSeeEmpty = false;
    needForceRezero = false;
    padEmptyBaseD = 0;
    forceResetDEma = true;
    dEmaAbs = 0;
    Serial.println("EMPTY armed (boot) ï¿½ put egg on CELL to weigh");
    EGG_FLUSH();
    delay(600);
  }
#endif

  digitalWrite(ENTRANCE_PIN, LOW);
  entranceOpen = false;
  entranceMovingUp = false;
  // Arm first stroke ~0.8s after READY (was full 10ï¿½60s wait).
  entranceAt = millis() - ENTRANCE_EVERY_MS + ENTRANCE_BOOT_DELAY_MS;
  entranceScaleQuietUntil = millis() + (SIMPLE_CELL_UI ? 0UL : 800UL);
#if !SIMPLE_CELL_UI
  Serial.println("ENTRANCE armed ï¿½ first stroke in <1s (paused only while CELL weighs)");
  Serial.println();
  Serial.println("========== STATION READY ==========");
  Serial.println("Serial Monitor 115200 ï¿½ AUTO RUN");
  Serial.println("1) Leave pad EMPTY at boot");
  Serial.println("2) Put egg on CELL (no typing)");
  Serial.println("3) Put egg ? fast settle ? Weight ? SORT ? PUSH");
  Serial.printf("Scale factor=%.6f\n", factor);
  Serial.printf("Tare span=%ld %s ï¿½ egg need d>=~150\n",
                lastTareSpan, tareSuspect ? "WEAK" : "OK");
#if GATE_FROM_FARM
  Serial.printf("Farm URL %s\n", FARM_BACKEND_URL);
#endif
  Serial.println("===================================");
  EGG_FLUSH();
  delay(400);
  printIdleScale(0);
  Serial.println(">>> System running ï¿½ watch for Egg Detected <<<");
  EGG_FLUSH();
#endif
#endif
#if SCALE_ONLY
  digitalWrite(ENTRANCE_PIN, LOW);
  entranceOpen = false;
  entranceAt = millis() - ENTRANCE_EVERY_MS + ENTRANCE_BOOT_DELAY_MS;
#endif
#else
  IPAddress ip = cameraAp ? WiFi.softAPIP() : WiFi.localIP();
  const char* backend = cameraAp ? "http://192.168.4.2:8000" : FARM_BACKEND_URL;
  applyBackend(backend);
  // Tunnel HTTPS needs DRAM for mbedTLS â€” local :81/:82 httpd would steal it,
  // and the laptop cannot reach CAM LAN ports through extender isolation anyway.
  if (farmBackendIsHttps()) {
    Serial.println("Tunnel mode â€” skip local :81/:82 (save DRAM for TLS)");
    streamUrl = "";
  } else {
    startHttp();
    streamUrl = String("http://") + ip.toString() + ":81/mjpeg";
    Serial.println("Camera view " + streamUrl);
  }
  Serial.print("WiFi ");
  Serial.print(cameraAp ? CAMERA_AP_SSID : WiFi.SSID());
  Serial.print(" IP ");
  Serial.println(ip);
  // HTTPS secrets URL = tunnel direct (skip LAN probe â€” extender isolation).
  if (!cameraAp && WiFi.status() == WL_CONNECTED && strlen(FARM_BACKEND_URL) > 0) {
    if (strncmp(FARM_BACKEND_URL, "https://", 8) == 0) {
      Serial.println("Tunnel direct (secrets) â€” skip LAN probe");
      Serial.println("Keep cloudflared open on laptop â†’ :8000");
      laptopSweepDone = true;
      findOctet = 0;
      lastHb = millis();  // defer HB so first LIVE pushes own TLS
    } else {
      delay(500);
      int a = 0, b = 0, c = 0, d = 0;
      const char* p = strstr(FARM_BACKEND_URL, "://");
      p = p ? p + 3 : FARM_BACKEND_URL;
      bool answered = false;
      if (sscanf(p, "%d.%d.%d.%d", &a, &b, &c, &d) == 4) {
        for (int tryN = 0; tryN < 4 && !answered; tryN++) {
          answered = probeLaptop(IPAddress(a, b, c, d));
          if (!answered) delay(300);
        }
      }
      if (answered) {
        applyBackend(FARM_BACKEND_URL);
        Serial.println("Laptop answered on LAN - live does not need internet");
        laptopSweepDone = true;
        findOctet = 0;
        hbFails = 0;
        hbEverOk = true;
      } else if (FARM_PUBLIC_URL[0]) {
        // Extender AP isolation ï¿½ LAN probe fails but tunnel still works.
        // Black camera forever is worse than tunnel lag.
        Serial.println("LAN quiet - using Cloudflare tunnel for live (will retry LAN)");
        applyBackend(FARM_PUBLIC_URL);
        lanPushFailStreak = 6;  // allow farmUseTunnel to stick on HTTPS
        laptopSweepDone = true;
        findOctet = 0;
      } else {
        Serial.println("LAN quiet - no tunnel URL; keeping secrets LAN");
        applyBackend(FARM_BACKEND_URL);
        laptopSweepDone = true;
        findOctet = 0;
      }
    }
  }
#if !EGG_DEVKIT
  // TLS object only before camera. Do NOT create push/encode stacks yet ï¿½
  // DMA needs a contiguous ~30720B internal block; 32k+28k stacks left 30708
  // and every YUV mode failed (FW 2026-11-05c).
  tunnelTlsPrepareEarly();
#endif
  Serial.println("Starting camera (DMA first; encode/push after)â€¦");
  delay(200);
  // Small boot stack ï¿½ frees as soon as camera + worker tasks are up.
  xTaskCreatePinnedToCore(camBootTask, "camboot", 10240, NULL, 1, NULL, 1);
#endif
}

void loadPrefWifi() {
  havePrefWifi = false;
  prefSsid[0] = 0;
  prefPass[0] = 0;
  if (!prefs.begin("eggwifi", true)) return;
  String ssid = prefs.getString("ssid", "");
  String pass = prefs.getString("pass", "");
  prefs.end();
  if (!ssid.length() || ssid.length() > 32 || pass.length() > 64) return;
  ssid.toCharArray(prefSsid, sizeof(prefSsid));
  pass.toCharArray(prefPass, sizeof(prefPass));
  havePrefWifi = true;
}

// Multi-WiFi auto-failover: tries saved NVS Wi-Fi first, then WIFI_SSID, then WIFI_SSID_2.
// Works on any configured Wi-Fi automatically without reflashing.
bool pickWifi(const char** ssid, const char** pass) {
  const char* candSsid[4];
  const char* candPass[4];
  int n = 0;
  auto addCand = [&](const char* s, const char* p) {
    if (!s || !s[0] || n >= 4) return;
    for (int i = 0; i < n; i++) {
      if (strcmp(candSsid[i], s) == 0) return;
    }
    candSsid[n] = s;
    candPass[n] = p ? p : "";
    n++;
  };
  if (havePrefWifi && prefSsid[0]) addCand(prefSsid, prefPass);
  addCand(WIFI_SSID, WIFI_PASSWORD);
  addCand(WIFI_SSID_2, WIFI_PASSWORD_2);
  if (n <= 0) {
    *ssid = WIFI_SSID;
    *pass = WIFI_PASSWORD;
    return true;
  }
  int idx = (int)(wifiTry % (unsigned int)n);
  wifiTry++;
  *ssid = candSsid[idx];
  *pass = candPass[idx];
  return true;
}

void connectSavedWifi() {
  // Never re-begin while association is in progress (freezes HX711 / egg detect).
  // Calling begin() mid-connect ? "wifi:sta is connecting, cannot set config".
  static unsigned long wifiBeginAt = 0;
  wl_status_t st = WiFi.status();
  if (st == WL_CONNECTED) {
    wifiAt = millis();
    wifiBeginAt = 0;
    // Remember whichever Wi-Fi connected so reboot reconnects here first.
    String curSsid = WiFi.SSID();
    if (curSsid.length()) {
      const char* curPass = NULL;
      if (havePrefWifi && curSsid == prefSsid) curPass = prefPass;
      else if (WIFI_SSID && curSsid == WIFI_SSID) curPass = WIFI_PASSWORD;
      else if (WIFI_SSID_2 && curSsid == WIFI_SSID_2) curPass = WIFI_PASSWORD_2;
      if (curPass && (!havePrefWifi || strcmp(prefSsid, curSsid.c_str()) != 0)) {
        if (prefs.begin("eggwifi", false)) {
          prefs.putString("ssid", curSsid);
          prefs.putString("pass", curPass);
          prefs.end();
          curSsid.toCharArray(prefSsid, sizeof(prefSsid));
          strncpy(prefPass, curPass, sizeof(prefPass) - 1);
          prefPass[sizeof(prefPass) - 1] = 0;
          havePrefWifi = true;
        }
      }
    }
    return;
  }
  // Hold off while STA is still associating (IDLE often means "connecting").
  // If AP is unreachable (NO_SSID_AVAIL or CONNECT_FAILED), fail over faster (5s).
  unsigned long waitLimit = (st == WL_NO_SSID_AVAIL || st == WL_CONNECT_FAILED) ? 5000UL : 10000UL;
  if (wifiBeginAt != 0 && (millis() - wifiBeginAt) < waitLimit) {
    wifiAt = millis();
    return;  // still trying previous begin
  }
  const char* ssid = WIFI_SSID;
  const char* pass = WIFI_PASSWORD;
  pickWifi(&ssid, &pass);
#if EGG_DEVKIT
  latchSckLow();
#endif
  // Clear in-flight associate before a new begin ï¿½ avoids sta-is-connecting errors.
  if (wifiBeginAt != 0 || st == WL_IDLE_STATUS || st == WL_DISCONNECTED) {
    WiFi.disconnect(false /*wifioff*/, false /*eraseap*/);
    delay(80);
    yield();
  }
  WiFi.persistent(false);
  WiFi.setAutoReconnect(true);
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  hxRadioOn = true;
#if !SERIAL_WEIGHT_ONLY
  Serial.printf("Trying WiFi %s\n", ssid);
#endif
  WiFi.begin(ssid, pass);
  wifiBeginAt = millis();
#if !EGG_DEVKIT
  // Full 19.5dBm Wi-Fi TX power for strong RSSI and zero lag on M21-45.
  WiFi.setTxPower(WIFI_POWER_19_5dBm);
#endif
  wifiAt = millis();
}

void setup() {
  // Serial FIRST ï¿½ prove firmware alive immediately (was stuck at ROM boot).
  Serial.begin(115200);
  Serial.setDebugOutput(false);
  Serial.setTimeout(10);
#if !EGG_DEVKIT
  // Full 240 MHz CPU so M21-45 (GC2145) VGA soft-JPEG encoding runs 50% faster with minimal lag.
  setCpuFrequencyMhz(240);
#endif
  delay(50);
  EGG_FLUSH();
#if SCALE_ONLY
  // Weight-only bench ï¿½ no boot banner.
#elif SIMPLE_CELL_UI
  Serial.println("boot ok");
#else
  Serial.println();
  Serial.println("========================================");
  Serial.println(" SMARTSORT station ï¿½ Serial OK");
  Serial.println(" Baud 115200 | AUTO (no typing)");
  Serial.println("========================================");
  Serial.println("boot ok");
#if EGG_DEVKIT
  Serial.println("FW 2026-11-23lan ONLINE ï¿½ fast CELL boot (DevKit HX711)");
#else
  Serial.println("FW 2026-11-24cam ONLINE - sensor-aware quality profile (no load cell)");
#endif
#endif
#if EGG_DEVKIT
  // Do NOT call heap_caps_malloc_extmem_enable(0xFFFFFFFF) ï¿½ can hang DevKit w/o PSRAM.
#endif
#if !SIMPLE_CELL_UI
  eggEnableTlsPsram();
#endif
  EGG_FLUSH();
#if EGG_DEVKIT
  holdSckLow();
  pinMode(MOTOR_PIN, OUTPUT);
  pinMode(MOTOR_IN2_PIN, OUTPUT);
  pinMode(MOTOR_ENA_PIN, OUTPUT);
  digitalWrite(MOTOR_PIN, LOW);
  digitalWrite(MOTOR_IN2_PIN, LOW);
  digitalWrite(MOTOR_ENA_PIN, LOW);
  pinMode(HX711_DT, INPUT_PULLUP);
  irEgg = false;
  eggLatched = false;
  hxGain = 128;
  hxArm(HX711_DT, HX711_SCK);
#if !SIMPLE_CELL_UI
  delay(50);
#endif
#else
  WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, 0);
#endif
  esp_err_t nvsErr = nvs_flash_init();
  if (nvsErr == ESP_ERR_NVS_NO_FREE_PAGES || nvsErr == ESP_ERR_NVS_NEW_VERSION_FOUND) {
    nvs_flash_erase();
    nvs_flash_init();
  }
#if EGG_DEVKIT && !SCALE_ONLY
  // Park servos quiet — actively seat PUSH P25 at 45° rest on boot.
  if (servoDriverInit()) {
    pushPulsePos(PUSH_HOME_US, 20);
    servoWriteUs(SERVO_SIZE_PIN, PUSH_HOME_US);
    servoWriteUs(SERVO_REJECT_PIN, SORT_MID_US);
    gatePwmUs = GATE_CENTER_US;
    gateTargetUs = GATE_CENTER_US;
    digitalWrite(ENTRANCE_PIN, LOW);
    gateAngle = 0;
    entranceAt = 0;
    entranceOpen = false;
  }
#endif
#if (ARDUINO_LOCAL && !GATE_FROM_FARM) || (EGG_DEVKIT && SCALE_ONLY)
  WiFi.persistent(false);
  WiFi.disconnect(true, true);
  WiFi.mode(WIFI_OFF);
  hxRadioOn = false;
#else
  // Start WiFi in background AFTER scale is ready (was blocking goOnline forever).
  wifiAt = millis();
  wifiDot = millis();
#endif
#if EGG_DEVKIT
  // CRITICAL: do not wait for WiFi ï¿½ that left Serial stuck after ROM boot.
  goOnline();
#if !SCALE_ONLY && !((ARDUINO_LOCAL && !GATE_FROM_FARM) || (EGG_DEVKIT && SCALE_ONLY))
  connectSavedWifi();  // non-blocking begin; HB later when linked
#endif
#elif ARDUINO_LOCAL
  goOnline();
#endif
}

void serviceLatchedEgg() {
#if !ARDUINO_LOCAL
  static unsigned long scaleWaitStart = 0;
  static unsigned long scaleWaitMsg = 0;
  static bool weakInspectOnce = false;
  static bool saidGateFollow = false;
#endif

  // Clear only when egg left and we are idle â€” weight may already be posted.
  if (!irEgg && !eggLatched && postedEgg && inspect == I_IDLE) {
    postedEgg = false;
    inspectedEgg = false;
    sizeDone = false;
#if !ARDUINO_LOCAL
    scaleWaitStart = 0;
    scaleWaitMsg = 0;
    weakInspectOnce = false;
    saidGateFollow = false;
#endif
    return;
  }
  if (!eggLatched) {
#if !ARDUINO_LOCAL
    scaleWaitStart = 0;
    scaleWaitMsg = 0;
    weakInspectOnce = false;
#endif
    return;
  }
  float nowG = gramsFrom(hxLastRaw);
  if (nowG >= EGG_G) {
    liveG = nowG;
    scaleG = nowG;
    if (lastStableG < EGG_G) {
      lastStableG = nowG;
      stableAt = millis();
    }
  }
  if (!irEgg && liveG < EGG_G && millis() - eggLatchAt > 8000) {
    eggLatched = false;
    return;
  }
  // DevKit already prints + SORT in commitEggResult â€” do not print again here (ghost egg 2).
#if !EGG_DEVKIT
  if (!postedEgg && weightShown && liveG >= EGG_G) {
    float g = lastStableG >= EGG_G ? lastStableG : liveG;
    String sc = sizeClassOf(g);
    pendingSize = sc;
    lastStableG = g;
    postedEgg = true;
    printEggResult(g);
    postWeight(displayGrams(g));
  }
#endif

#if !ARDUINO_LOCAL
  if (!inspectedEgg && inspect == I_IDLE) {
    bool haveWeight = liveG >= EGG_G && (weightShown || gramsStable());
    if (scaleWaitStart == 0) scaleWaitStart = millis();
    if (!haveWeight) {
      if (millis() - scaleWaitStart < 4000) {
        if (millis() - scaleWaitMsg > 5000) {
          scaleWaitMsg = millis();
#if !SERIAL_WEIGHT_ONLY
          Serial.println("EGG IN â€” waiting scale (d must rise; wood on weighing end only)");
#endif
        }
        return;
      }
      if (millis() - scaleWaitMsg > 10000) {
        scaleWaitMsg = millis();
#if !SERIAL_WEIGHT_ONLY
        Serial.println("EGG IN â€” weak scale (d low). Fix wood mount â€” camera waits for real grams");
#endif
      }
      return;
    }
    scaleWaitStart = 0;
    scaleWaitMsg = 0;
    weakInspectOnce = false;
    beginInspect();
    return;
  }
  if (inspect != I_DONE && inspect != I_IDLE) return;
  if (!saidGateFollow) {
    saidGateFollow = true;
#if !SERIAL_WEIGHT_ONLY
    Serial.println("Gate follows camera only â€” sort and push stay");
#endif
  }
#endif
}

// Live scale status. SIMPLE_CELL_UI streams grams from serviceCellFsm ? scaleUiLive.
void reportLive() {
#if SIMPLE_CELL_UI
  return;  // weight lines come from CELL FSM (scaleUiLive)
#endif
  static unsigned long lastFaultAt = 0;
  unsigned long now = millis();
  long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
  long delta = 0;
  if (hxRawOk(hxLastRaw) && !hxStuck(hxLastRaw)) {
    delta = hxLastRaw - zero;
    if (delta < 0) delta = -delta;
    if (delta <= HX_MAX_DELTA && delta > peakDelta) peakDelta = delta;
    if (delta < EMPTY_NOISE_COUNTS && holdPeakD < FORCE_COUNTS && (holdPeakAt == 0 || millis() - holdPeakAt > PEAK_HOLD_MS)) {
      peakDelta = delta;
    }
  } else {
    delta = 0;
  }

#if SERIAL_WEIGHT_ONLY
  if (hxStuck(hxLastRaw) && now - lastFaultAt > 15000) {
    lastFaultAt = now;
    Serial.println("HX711 fault â€” check DT=P32 SCK=P33");
  }
  // Backup EMPTY print if main path missed it (never clear needIdlePrint without printing).
  if (needIdlePrint && !eggResultPrinted && !announceEggRemoved && !eggSession && !mustSeeEmpty && !weightShown && delta < EGG_ADC_MIN) {
    printIdleScale(delta);
    return;
  }
  (void)now;
  return;
#else
  float shown = 0;
  long showNeed = FORCE_COUNTS;
  bool still = eggStill();
  bool rawOk = hxRawOk(hxLastRaw) && !hxStuck(hxLastRaw);
  int beam = irEgg ? 1 : 0;
  long dShow = holdPeakD;
  if ((long)(smoothD + 0.5f) > dShow) dShow = (long)(smoothD + 0.5f);
  if (rawOk && delta > dShow && delta <= HX_MAX_DELTA) dShow = delta;
  if (rawOk && millis() >= hxGlitchUntil && dShow >= showNeed && dShow <= HX_MAX_DELTA) {
    if (liveG >= EGG_G) shown = liveG;
    else {
      float g = gramsFromDelta(dShow);
      if (g >= EGG_G) shown = g;
    }
  }

  if (hxStuck(hxLastRaw) && now - lastFaultAt > 8000) {
    lastFaultAt = now;
    Serial.println("HX711 raw stuck â€” check DT=P32 SCK=P33 and cell wires");
  }

  // Always convert raw delta ? grams for live line (was stuck at 0.0g empty).
  bool afterResult = weightShown || eggResultPrinted;
#if EGG_DEVKIT
  bool padIdle = !eggSession && !padArrivalSeen && !weightShown && !eggResultPrinted;
#if USE_CELL_FSM
  {
    long showD = delta;
    if (keepEggD > showD) showD = keepEggD;
    if (bootTareAdc != 0 && hxRawOk(hxLastRaw)) {
      long fb = hxLastRaw - bootTareAdc;
      if (fb < 0) fb = -fb;
      // Hop/EMI plateau ï¿½ show hop size so you see why grams look huge.
      if (fb > 12000L) showD = fb;
    }
    shown = gramsFromDelta(showD);
    liveG = shown;
    scaleG = shown;
  }
  if (afterResult) {
    holdPeakD = 0;
    peakDelta = 0;
  }
#else
  if (padIdle || afterResult) {
    shown = 0;
    liveG = 0;
    if (afterResult) {
      holdPeakD = 0;
      peakDelta = 0;
    }
  } else if (padArrivalSeen || eggSession) {
    long showD = (keepEggD >= EGG_GOOD_D_MIN) ? keepEggD : 0;
    if (delta >= EGG_GOOD_D_MIN && delta <= EGG_GOOD_D_MAX) showD = delta;
    if (showD >= EGG_GOOD_D_MIN) {
      float gNow = gramsFromDelta(showD);
      if (gNow > LIVE_MAX_G) gNow = LIVE_MAX_G;
      shown = gNow;
    } else {
      shown = 0;
    }
  }
#endif
#else
  bool padIdle = !eggSession && !weightShown && !eggResultPrinted;
  if (padIdle || afterResult) {
    shown = 0;
    liveG = 0;
    if (afterResult) {
      holdPeakD = 0;
      peakDelta = 0;
    }
  }
#endif

  bool waitingCell = !padIdle && !afterResult && holdPeakD >= showNeed && !weightShown;
  bool busy = waitingCell || (!padIdle && !afterResult && liveG >= EGG_G) || beam;
  unsigned long liveGap = afterResult ? 2500UL
                                      : (waitingCell ? 1200UL
                                                     : (busy ? 800UL : (rawOk ? 2000UL : 3000UL)));
  if (now - lastLive < liveGap) return;
  lastLive = now;
  const char* beamWord = beam ? "egg" : "clear";
  const char* moveWord = still ? "still" : "moving";
  if (afterResult) {
    Serial.printf("RESULT hold ï¿½ lift egg (d=%ld) then next\n", delta);
  } else {
#if USE_CELL_FSM
    // Always print grams from raw ï¿½ never "0.0g empty" while d is high.
    String cls = sizeClassOf(shown);
    Serial.printf("scale %.1fg %s  d=%ld beam %s %s\n",
                  shown, cls.length() ? cls.c_str() : "(no class)", delta,
                  beamWord, moveWord);
#else
    if (waitingCell) {
      String preview = (shown >= EGG_G) ? sizeClassOf(shown) : String("ï¿½");
      Serial.printf("weighingï¿½ %.1fg ? %s  (hold still)  d=%ld span=%ld beam %s\n",
                    shown, preview.c_str(), holdPeakD, motionSpan(), beamWord);
    } else if (!padIdle && shown >= EGG_G) {
      Serial.printf("scale %.1fg (%s) beam %s %s\n",
                    shown, sizeClassOf(shown).c_str(), beamWord, moveWord);
    } else {
      Serial.printf("scale 0.0g empty  d=%ld beam %s %s\n", delta, beamWord,
                    moveWord);
    }
#endif
  }
#endif
}

#if USE_CELL_FSM
// Last 8 raw samples flat and not trending = egg resting on the pad.
static bool cellPadResting(const long* buf, int n, float factor, float* outG) {
  if (!buf || !outG || n < 6 || factor < 0.5f) return false;
#if SIMPLE_CELL_UI
  const int need = (n >= 8) ? 8 : 6;
  const float maxSpanG = 3.5f;   // soft wood + belt noise
  const float maxTrendG = 1.2f;
#else
  const int need = 8;
  const float maxSpanG = 1.6f;
  const float maxTrendG = 0.8f;
#endif
  if (n < need) return false;
  int i0 = n - need;
  long mn = buf[i0], mx = buf[i0];
  long sum = 0, older = 0, newer = 0;
  int half = need / 2;
  for (int i = 0; i < need; i++) {
    long v = buf[i0 + i];
    if (v < mn) mn = v;
    if (v > mx) mx = v;
    sum += v;
    if (i < half) older += v;
    else newer += v;
  }
  float spanG = (float)(mx - mn) / factor;
  float trendG = (float)(older - newer) / ((float)half * factor);
  if (trendG < 0) trendG = -trendG;
  // Reject bounce AND rising mass (hand still pressing).
  if (spanG > maxSpanG) return false;
  if (trendG > maxTrendG) return false;
  *outG = ((float)sum / (float)need) / factor;
  return true;
}

static float cellTailGrams(const long* buf, int n, float factor) {
  if (!buf || n < 1 || factor < 0.5f) return 0;
  int k = (n < 6) ? n : 6;
  long sum = 0;
  for (int i = n - k; i < n; i++) sum += buf[i];
  return ((float)sum / (float)k) / factor;
}

// =============================================================================
// SMART CELL FSM ï¿½ IoT-grade HX711 egg weigh (DevKit station)
// States: EMPTY ? DETECT ? SETTLE ? SAMPLE ? RESULT ? (lift) ? EMPTY
// One line only: the grams while the egg is sitting still. Never tare the egg.
// =============================================================================
bool serviceCellFsm(long adc) {
  enum {
    SC_EMPTY = 0,
    SC_DETECT,
    SC_SETTLE,
    SC_SAMPLE,
    SC_RESULT
  };
  static int st = SC_EMPTY;
  static unsigned long stAt = 0;
  static unsigned long pulseAt = 0;
  static int emptyHits = 0;
  static int eggHits = 0;
  static int goneHits = 0;
  static long keepD = 0;
  static long sampleD[24];  // digital-scale ring for trimmed mean
  static int sampleN = 0;
  static unsigned long armAfter = 0;
  static unsigned long lastHopAt = 0;

  if (!hxRawOk(adc) || hxStuck(adc)) return true;

  bool pushBusy = pushArmed || pushReturn;

  // Skip samples while ENTRANCE motor is spinning (EMI ? wrong grams).
  if (entranceDownBusy || entranceMovingUp || entranceStrokeActive) {
    return true;
  }
  // Short post-move quiet ï¿½ do not block DETECT forever, only weigh states.
  if (millis() < entranceScaleQuietUntil && (st == SC_SETTLE || st == SC_SAMPLE || st == SC_RESULT)) {
    return true;
  }

  // Far from boot tare: either transient EMI OR a stable WiFi/power baseline hop.
  // SIMPLE weigh UI: NEVER hop-re-tare ï¿½ a real egg can look like a "hop" and
  // get absorbed into zero (weight keeps changing, no RESULT).
#if SIMPLE_CELL_UI
  if (false && bootTareAdc != 0) {
#else
  if (bootTareAdc != 0) {
#endif
    long fromBoot = adc - bootTareAdc;
    if (fromBoot < 0) fromBoot = -fromBoot;
    if (fromBoot > 12000L) {
      static long hopBuf[20];
      static int hopN = 0;
      static unsigned long hopAt = 0;
      static unsigned long lastEmiAt = 0;
      cellEmiQuietUntil = millis() + 4000UL;
      servoPausePulses();
      if (entranceOpen || entranceMovingUp || entrancePwmActive) {
        entranceOpen = false;
        entranceMovingUp = false;
        entrancePwmActive = false;
        digitalWrite(ENTRANCE_PIN, LOW);
        int slot = servoSlot(ENTRANCE_PIN);
        if (slot >= 0) servoTargetUs[slot] = ENTRANCE_STOP_US;
        entrancePwmUs = ENTRANCE_STOP_US;
      }
      if (hopAt == 0) hopAt = millis();
      if (hopN < 20) {
        hopBuf[hopN++] = adc;
      } else {
        for (int i = 1; i < 20; i++) hopBuf[i - 1] = hopBuf[i];
        hopBuf[19] = adc;
      }
      if (hopN >= 12 && (millis() - hopAt) >= 1200UL) {
        long mn = hopBuf[0], mx = hopBuf[0];
        long sum = 0;
        for (int i = 0; i < hopN; i++) {
          if (hopBuf[i] < mn) mn = hopBuf[i];
          if (hopBuf[i] > mx) mx = hopBuf[i];
          sum += hopBuf[i];
        }
        long span = mx - mn;
        if (span < 0) span = -span;
        // Stable plateau (not wild EMI) ? this IS the new empty baseline.
        if (span <= 900L) {
          long med = sum / hopN;
          bootTareAdc = med;
          emptyAdc = med;
          idleAdc = med;
          haveIdle = true;
          scale.set_offset(med);
          hopN = 0;
          hopAt = 0;
          cellEmiQuietUntil = millis() + 1500UL;
#if !SIMPLE_CELL_UI
          Serial.printf("CELL hop re-tare ? idle=%ld span=%ld (WiFi/power) ï¿½ put egg\n",
                        med, span);
#endif
          // SIMPLE UI: silent hop re-tare (do not spam zero/ready)
          // Fall through with new zero ï¿½ do not return.
          fromBoot = 0;
        } else {
          // Noisy ï¿½ reset window and keep waiting.
          if (span > 5000L) {
            hopN = 0;
            hopAt = millis();
          }
          if (millis() - lastEmiAt > 3000UL) {
            lastEmiAt = millis();
#if !SIMPLE_CELL_UI
            Serial.printf("CELL wait quiet d~%ld span=%ld\n", fromBoot, span);
#endif
          }
          return true;
        }
      } else {
        if (millis() - lastEmiAt > 3000UL) {
          lastEmiAt = millis();
#if !SIMPLE_CELL_UI
          Serial.printf("CELL wait hop settle d~%ld\n", fromBoot);
#endif
        }
        return true;
      }
      if (fromBoot > 12000L) return true;
    } else {
      // Near boot ï¿½ clear hop collector.
      // (static hop state left as-is until next spike)
    }
  }

  long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
  if (zero == 0 && bootTareAdc != 0) zero = bootTareAdc;
  // Use |d| for grams ï¿½ soft 1kg pads can read either side of tare.
  long dSigned = adc - zero;
  long d = (dSigned < 0) ? -dSigned : dSigned;

  // Grams via shared factor (prefs c50 or CELL_COUNTS_PER_GRAM).
  float g = cellGramsFromD(d);
  (void)lastHopAt;

  // Egg band from grams?counts so factor changes stay consistent.
  const float fNow = scaleFactorNow();
  const long D_LO = (long)(WEIGH_ACCEPT_MIN_G * fNow + 0.5f);  // ~30g
  const long D_HI = (long)(WEIGH_ACCEPT_MAX_G * fNow + 0.5f);  // ~85g
  // 1kg soft pad: never treat a real egg bend as EMI (wrong/small factor used to
  // set EMI_D ~25k and swallow ~45k egg deltas ? Serial stuck at 0.00 g).
#if LOAD_CELL_KG == 1
  long emiNeed = D_HI + (long)(40.0f * fNow);
  if (emiNeed < 120000L) emiNeed = 120000L;
  const long EMI_D = emiNeed;
#else
  const long EMI_D = D_HI + (long)(40.0f * fNow);
#endif
  bool emiSpike = (d >= EMI_D);
  bool eggPresent = (!emiSpike && d >= D_LO && d <= D_HI);
#if LOAD_CELL_KG == 1
  // Also accept by grams when count band is wrong (bad NVS factor).
  if (!emiSpike && !eggPresent && g >= WEIGH_ACCEPT_MIN_G && g <= WEIGH_ACCEPT_MAX_G) {
    eggPresent = true;
  }
  if (!eggPresent && !emiSpike && d >= EGG_D_LO && d <= REST_D_MAX && g >= 20.0f && g <= LIVE_MAX_G) {
    eggPresent = true;
  }
#endif
  bool looksEmpty = (d < (long)(8.0f * fNow));  // <~8g
#if LOAD_CELL_KG == 1
  if (d < EGG_D_LO && g < 8.0f) looksEmpty = true;
  if (g >= 12.0f) looksEmpty = false;
#endif
  bool looksGone = !eggPresent && (d < (long)(10.0f * fNow) || d > EMI_D);
  long span = motionSpan();

  unsigned long now = millis();
  if (stAt == 0) stAt = now;
  static int commitRefuseN = 0;
  static long stableD = 0;
  static int stableHits = 0;
  static unsigned long eggHoldAt = 0;
  static unsigned long emiQuietUntil = 0;
  static float emaD = 0;      // heavy smooth (soft wood)
  static float emaLockG = 0;  // last EMA grams while locking
  static unsigned long emaStableAt = 0;

#if SIMPLE_CELL_UI
  // Live weight BEFORE EMI bail ï¿½ otherwise egg samples never print.
  {
    float liveShow = g;
    if (liveShow > LIVE_MAX_G) liveShow = LIVE_MAX_G;
    static unsigned long weighArmAt = 0;
    static unsigned long emptyArmAt = 0;
    if (st != SC_RESULT && liveShow >= 20.0f) {
      emptyArmAt = 0;
      if (scaleUiPhase == 1) {
        if (weighArmAt == 0) weighArmAt = now;
        if (now - weighArmAt >= 250UL) {
          weighArmAt = 0;
          scaleUiWeighingEgg();
        }
      }
    } else if (st != SC_RESULT && liveShow < 8.0f) {
      weighArmAt = 0;
      if (scaleUiPhase == 2) {
        if (emptyArmAt == 0) emptyArmAt = now;
        if (now - emptyArmAt >= 900UL) {
          emptyArmAt = 0;
          scaleUiBackToReady();
        }
      }
    } else {
      weighArmAt = 0;
      emptyArmAt = 0;
    }
    if (scaleUiPhase == 1 || scaleUiPhase == 2) {
      scaleUiLive(liveShow);
    }
  }
#endif

  // EMI: pause detect/sample until pad is quiet again.
  if (emiSpike) {
    emiQuietUntil = now + 1500UL;
    stableHits = 0;
    stableD = 0;
    eggHoldAt = 0;
    if (st == SC_SETTLE || st == SC_SAMPLE) {
      sampleN = 0;
      keepD = 0;
      keepEggD = 0;
      padArrivalSeen = false;
      eggSession = false;
      st = SC_DETECT;
      stAt = now;
      armAfter = now + 800UL;
#if SIMPLE_CELL_UI
      if (scaleUiPhase == 2) scaleUiPhase = 1;
#endif
    }
    return true;
  }
  if (now < emiQuietUntil) return true;

  // Quiet servos while egg is on / settling / sampling (EMI ? wrong grams).
  if (eggPresent || st == SC_SETTLE || st == SC_SAMPLE || st == SC_DETECT) {
    servoPausePulses();
  }

  switch (st) {
    case SC_EMPTY:
      {
        padArrivalSeen = false;
        eggSession = false;
        commitRefuseN = 0;
        if (looksEmpty) {
          keepEggD = 0;
          keepD = 0;
          stableHits = 0;
          stableD = 0;
          eggHoldAt = 0;
          if (++emptyHits >= (SIMPLE_CELL_UI ? 2 : 5)) {
            emptyHits = 0;
            eggHits = 0;
            emptyAdc = adc;
            idleAdc = adc;
            bootTareAdc = adc;
            haveIdle = true;
            scale.set_offset(adc);
            padEmptyLatched = true;
            sawEmptySinceWeigh = true;
            mustSeeEmpty = false;
            eggResultPrinted = false;
            weightShown = false;
            announceEggRemoved = false;
            needForceRezero = false;
            armAfter = now + (SIMPLE_CELL_UI ? 100UL : 600UL);
            st = SC_DETECT;
            stAt = now;
#if !SIMPLE_CELL_UI
            Serial.println("CELL EMPTY ok ï¿½ put egg on pad");
#endif
          }
        } else if (eggPresent) {
          emptyHits = 0;
          long dd = (stableD > 0) ? (d - stableD) : 0;
          if (dd < 0) dd = -dd;
          // Soft wood wobbles ~ï¿½50 counts (your 150?198) ï¿½ allow that.
          if (stableD == 0 || dd <= 80) {
            stableD = (stableD == 0) ? d : (stableD * 3 + d) / 4;
            stableHits++;
            if (eggHoldAt == 0) eggHoldAt = now;
          } else {
            stableD = d;
            stableHits = 1;
            eggHoldAt = now;
          }
          keepD = stableD;
          if (stableHits >= 6 && (now - eggHoldAt) >= 600UL) {
            eggHits = 0;
            stableHits = 0;
            eggHoldAt = 0;
            keepEggD = keepD;
            padEmptyLatched = true;
            sawEmptySinceWeigh = true;
            mustSeeEmpty = false;
            padArrivalSeen = true;
            padArrivalAt = now;
            emaD = (float)keepD;
            emaLockG = cellGramsFromD(keepD);
            emaStableAt = 0;
            st = SC_SETTLE;
            stAt = now;
            sampleN = 0;
#if SIMPLE_CELL_UI
            scaleUiWeighingEgg();
#else
            Serial.printf("CELL egg on pad d=%ld ï¿½ settlingï¿½\n", keepD);
#endif
          }
        } else {
          emptyHits = 0;
          eggHits = 0;
          stableHits = 0;
          stableD = 0;
          eggHoldAt = 0;
        }
        if (now - pulseAt > 2500UL) {
          pulseAt = now;
#if !SIMPLE_CELL_UI
          Serial.printf("CELL EMPTY/arm  d=%ld span=%ld\n", d, span);
#endif
        }
        break;
      }
    case SC_DETECT:
      {
        if (now < armAfter) break;
#if EGG_DEVKIT && GATE_FROM_FARM
        // Crack/Dirty path must never enter weigh/SORT.
        if (rejectedEgg || farmSortResult[0] == 'R' || !strncmp(farmCamResult, "Crack", 5) || !strncmp(farmCamResult, "Dirty", 5)) {
          eggHits = 0;
          stableHits = 0;
          stableD = 0;
          eggHoldAt = 0;
          keepD = 0;
          break;
        }
#endif
        if (looksEmpty) {
          // Soft pad / EMI briefly reads 0g ï¿½ do not wipe a half-built egg detect.
          if (stableHits >= 3 || (eggHoldAt > 0 && now - eggHoldAt < 1500UL)) {
            if (++goneHits < 12) break;
          }
          goneHits = 0;
          eggHits = 0;
          keepD = 0;
          stableHits = 0;
          stableD = 0;
          eggHoldAt = 0;
          break;
        }
        if (eggPresent) {
          goneHits = 0;
          long dd = (stableD > 0) ? (d - stableD) : 0;
          if (dd < 0) dd = -dd;
          if (stableD == 0 || dd <= 80) {
            stableD = (stableD == 0) ? d : (stableD * 3 + d) / 4;
            stableHits++;
            if (eggHoldAt == 0) eggHoldAt = now;
          } else {
            stableD = d;
            stableHits = 1;
            eggHoldAt = now;
          }
          keepD = stableD;
          keepEggD = keepD;
          unsigned long holdNeed = SIMPLE_CELL_UI ? 280UL : 600UL;
          int hitsNeed = SIMPLE_CELL_UI ? 3 : 6;
          bool held = (eggHoldAt > 0) && (now - eggHoldAt >= holdNeed);
          bool enough = (stableHits >= hitsNeed) && held;
          if (enough) {
            eggHits = 0;
            stableHits = 0;
            eggHoldAt = 0;
            goneHits = 0;
            padArrivalSeen = true;
            padArrivalAt = now;
            commitRefuseN = 0;
            emaD = (float)keepD;
            emaLockG = cellGramsFromD(keepD);
            emaStableAt = 0;
            st = SC_SETTLE;
            stAt = now;
            sampleN = 0;
#if SIMPLE_CELL_UI
            scaleUiWeighingEgg();
#else
            Serial.printf("CELL egg YES d=%ld ï¿½ settlingï¿½\n", keepD);
#endif
          }
        } else if (!(stableHits >= 3 || (eggHoldAt > 0 && now - eggHoldAt < 1200UL))) {
          eggHits = 0;
          stableHits = 0;
          stableD = 0;
          eggHoldAt = 0;
        }
        if (now - pulseAt > 2000UL) {
          pulseAt = now;
#if !SIMPLE_CELL_UI
          Serial.printf("CELL detectï¿½ d=%ld stable=%ld hits=%d (need %ldï¿½%ld)\n",
                        d, stableD, stableHits, D_LO, D_HI);
#endif
        }
        break;
      }
    case SC_SETTLE:
      {
        if (eggPresent) {
          // Heavy EMA ï¿½ soft wood raw jumps 10ï¿½20g; average like a kitchen scale.
          if (emaD < 1.0f) emaD = (float)d;
          else emaD = emaD * 0.88f + (float)d * 0.12f;
          keepD = d;
          keepEggD = d;
          goneHits = 0;
        } else if (looksEmpty) {
          if (++goneHits >= 8) {
            goneHits = 0;
            keepD = 0;
            emaD = 0;
            padArrivalSeen = false;
            st = SC_EMPTY;
            stAt = now;
#if SIMPLE_CELL_UI
            if (scaleUiPhase == 2) scaleUiPhase = 1;
#endif
#if !SERIAL_WEIGHT_ONLY
            Serial.println("CELL false start ï¿½ back to EMPTY");
#endif
            break;
          }
        } else if (now - stAt >= 6000UL) {
          // Out-of-band forever ï¿½ abort settle (was stuck with no advance).
          keepD = 0;
          emaD = 0;
          padArrivalSeen = false;
          eggSession = false;
          st = SC_DETECT;
          stAt = now;
          armAfter = now + 500UL;
          break;
        }
        (void)looksGone;
        // Fast cell: short settle then sample. Advance on eggPresent (grams),
        // not only raw d in D_LO..D_HI (wrong factor used to block forever).
        {
          unsigned long settleNeed = SIMPLE_CELL_UI ? 350UL : 1000UL;
          bool bandOk = (keepD >= D_LO && keepD <= D_HI);
          bool gramsOk = eggPresent && keepD >= (D_LO / 3);
          if (now - stAt >= settleNeed && (bandOk || gramsOk)) {
            sampleN = 0;
            emaStableAt = 0;
            emaLockG = cellGramsFromD(keepD);
            eggSession = true;
            eggSessionAt = now;
            commitRefuseN = 0;
            st = SC_SAMPLE;
            stAt = now;
#if !SERIAL_WEIGHT_ONLY
            Serial.printf("CELL WEIGH settle d=%ld\n", keepD);
#endif
          } else if (now - pulseAt > 700UL) {
            pulseAt = now;
#if !SERIAL_WEIGHT_ONLY
            Serial.printf("CELL settlingï¿½ d=%ld keep=%ld\n", d, keepD);
#endif
          }
        }
        break;
      }
    case SC_SAMPLE:
      {
        if (pushBusy) break;
        if (eggPresent) {
          // Raw pad readings only. Averaging the landing hit with the sag locked the wrong grams.
          if (sampleN < 24) {
            sampleD[sampleN++] = d;
          } else {
            for (int i = 1; i < 24; i++) sampleD[i - 1] = sampleD[i];
            sampleD[23] = d;
          }
          keepD = d;
          keepEggD = d;
          goneHits = 0;
        } else if (looksEmpty) {
          if (++goneHits >= 10) {
            goneHits = 0;
            eggSession = false;
            padArrivalSeen = false;
            keepD = 0;
            emaD = 0;
            commitRefuseN = 0;
            st = SC_EMPTY;
            stAt = now;
#if SIMPLE_CELL_UI
            if (scaleUiPhase == 2) scaleUiPhase = 1;
#endif
#if !SIMPLE_CELL_UI
            Serial.println("CELL egg left before RESULT");
#endif
            break;
          }
        }
        float restG = 0;
#if SIMPLE_CELL_UI
        const int flatNeedN = 6;
        const unsigned long flatNeedMs = 700UL;
        const unsigned long giveUpMs = 3500UL;
        const unsigned long unstableMs = 7000UL;
        const float tailQuietG = 3.0f;
#else
        const int flatNeedN = 10;
        const unsigned long flatNeedMs = 1800UL;
        const unsigned long giveUpMs = 8000UL;
        const unsigned long unstableMs = 14000UL;
        const float tailQuietG = 1.8f;
#endif
        bool flat = (sampleN >= flatNeedN) && (now - stAt >= flatNeedMs) &&
                    cellPadResting(sampleD, sampleN, fNow, &restG);
        // Soft pad sags for several seconds after the landing hit. Do not average that fall.
        bool tailQuiet = false;
        if (sampleN >= flatNeedN && fNow >= 0.5f) {
          int k = (sampleN < 8) ? sampleN : 8;
          long mn = sampleD[sampleN - k], mx = mn;
          for (int i = sampleN - k; i < sampleN; i++) {
            if (sampleD[i] < mn) mn = sampleD[i];
            if (sampleD[i] > mx) mx = sampleD[i];
          }
          tailQuiet = ((float)(mx - mn) / fNow) <= tailQuietG;
        }
        // Only lock when quiet ï¿½ never SORT an unstable force-lock.
        bool giveUp = (sampleN >= flatNeedN) && (now - stAt) >= giveUpMs && tailQuiet;
        bool timedOutUnstable =
          (sampleN >= flatNeedN) && (now - stAt) >= unstableMs && !flat && !tailQuiet;
        if (timedOutUnstable) {
          eggSession = false;
          padArrivalSeen = false;
          keepD = 0;
          keepEggD = 0;
          emaD = 0;
          sampleN = 0;
          commitRefuseN = 0;
          st = SC_DETECT;
          stAt = now;
          armAfter = now + 800UL;
          emptyHits = 0;
#if SIMPLE_CELL_UI
          if (scaleUiPhase == 2) scaleUiPhase = 1;
#endif
#if !SERIAL_WEIGHT_ONLY
          Serial.println("CELL unstable ï¿½ no SORT (hold egg still)");
#endif
          break;
        }
        if (flat || giveUp) {
          // True pad mass = resting ?raw / calibration factor (kitchen-scale style).
          float lockG = flat ? restG : cellTailGrams(sampleD, sampleN, fNow);
          long med = (long)(lockG * fNow + 0.5f);
          if (med < 1) med = keepD;
          lastEggLockD = med;
          keepEggD = med;
          if (lockG < WEIGH_ACCEPT_MIN_G || lockG > WEIGH_ACCEPT_MAX_G) {
            eggSession = false;
            padArrivalSeen = false;
            keepD = 0;
            keepEggD = 0;
            emaD = 0;
            sampleN = 0;
            commitRefuseN = 0;
            st = SC_DETECT;
            stAt = now;
            armAfter = now + 500UL;
            emptyHits = 0;
#if SIMPLE_CELL_UI
            if (scaleUiPhase == 2) scaleUiPhase = 1;
#endif
            break;
          }
#if !SIMPLE_CELL_UI
          // Non-simple UI may quarter-round for display; SIMPLE keeps exact grams.
          float classG = lockG;
          lockG = ((float)((int)(lockG * 4.0f + 0.5f))) / 4.0f;
          if (sizeClassOf(classG).length() && !sizeClassOf(lockG).length()) {
            lockG = classG;
          }
#endif
          calIsSoftAuto = false;
          eggSession = false;
          if (commitEggResult(lockG)) {
            commitRefuseN = 0;
            st = SC_RESULT;
            stAt = now;
            goneHits = 0;
            padArrivalSeen = false;
            emaD = 0;
#if !SIMPLE_CELL_UI
            Serial.printf("CELL RESULT %.2fg  d=%ld  factor=%.3f\n", lockG, med,
                          fNow);
#endif
          } else if (++commitRefuseN >= 2) {
            eggResultPrinted = false;
            weightShown = false;
            pendingSize = sizeClassOf(lockG);
            if (!pendingSize.length()) {
              if (lockG < MEDIUM_MIN_G) pendingSize = "small";
              else if (lockG < LARGE_MIN_G) pendingSize = "medium";
              else if (lockG < JUMBO_MIN_G) pendingSize = "large";
              else pendingSize = "jumbo";
            }
            liveG = lockG;
            scaleG = lockG;
            lastStableG = lockG;
            printEggResult(lockG);
#if EGG_DEVKIT && !SCALE_ONLY
            sizeDone = false;
            pushArmed = false;
            pushReturn = false;
            sizeSweep(pendingSize, true);
            postWeightEx(displayGrams(lockG), pendingSize.c_str(), "measured", true);
#endif
            commitRefuseN = 0;
            st = SC_RESULT;
            stAt = now;
            goneHits = 0;
            padArrivalSeen = false;
            emaD = 0;
          } else {
            sampleN = 6;
            stAt = now - 300UL;
          }
        } else if (now - pulseAt > 600UL) {
          pulseAt = now;
#if !SIMPLE_CELL_UI
          Serial.printf("CELL samplingï¿½ n=%d d=%ld\n", sampleN, d);
#endif
        }
        break;
      }
    case SC_RESULT:
      {
        // Hold the resting weight until the pad is really empty.
        // A 3.5s timer used to tare the egg itself, print 0.00 g, then the
        // leftover sag showed up as a second egg (~36 g).
        if (d < (long)(8.0f * fNow)) {
          if (++goneHits >= 5) {
            goneHits = 0;
            if (hxRawOk(adc) && !hxStuck(adc)) {
              emptyAdc = adc;
              idleAdc = adc;
              bootTareAdc = adc;
              haveIdle = true;
              scale.set_offset(adc);
            } else if (bootTareAdc != 0) {
              emptyAdc = bootTareAdc;
              idleAdc = bootTareAdc;
              scale.set_offset(bootTareAdc);
            }
            keepD = 0;
            keepEggD = 0;
            sampleN = 0;
            commitRefuseN = 0;
            eggSession = false;
            padArrivalSeen = false;
            announceEggRemoved = true;
            printEggRemoved(0);
            st = SC_EMPTY;
            stAt = now;
            emptyHits = 0;
            eggHits = 0;
            stableHits = 0;
            stableD = 0;
            eggHoldAt = 0;
            armAfter = now + 600UL;
#if !SERIAL_WEIGHT_ONLY
            Serial.println("CELL ready ï¿½ confirm EMPTY for next egg");
#endif
          }
        } else if (now - stAt >= 20000UL && !sortCycleBusy && !pushArmed && !pushReturn) {
          // Residual stuck high after PUSH ï¿½ force re-arm empty (was forever).
          goneHits = 0;
          keepD = 0;
          keepEggD = 0;
          sampleN = 0;
          eggSession = false;
          padArrivalSeen = false;
          announceEggRemoved = true;
          printEggRemoved(0);
          st = SC_EMPTY;
          stAt = now;
          armAfter = now + 800UL;
          needForceRezero = true;
          forceRezeroAfter = now + 400UL;
#if !SERIAL_WEIGHT_ONLY
          Serial.println("CELL RESULT timeout ï¿½ re-arm EMPTY");
#endif
        } else {
          goneHits = 0;
          if (now - pulseAt > 2000UL) {
            pulseAt = now;
#if !SERIAL_WEIGHT_ONLY
            Serial.printf("CELL RESULT hold ï¿½ lift egg (d=%ld)\n", d);
#endif
          }
        }
        break;
      }
  }

  // Always mirror raw ? grams (never force 0g while d is live).
  serialLastD = (keepD > 0) ? keepD : d;
  {
    long useD = (keepD > 0) ? keepD : d;
    liveG = cellGramsFromD(useD);
    if (liveG > LIVE_MAX_G) liveG = LIVE_MAX_G;
    if (st != SC_RESULT) scaleG = liveG;
  }
  dEmaAbs = (float)((keepD > 0) ? keepD : d);
#if USE_CELL_FSM
  cellFsmState = st;
  // Only pause ENTRANCE while weighing / holding result ï¿½ NEVER sticky-true forever
  // ENTRANCE pause: settle/sample/result, or SIMPLE UI "weighing egg".
  // (live grams =15 g also pauses in serviceEntrance ï¿½ covers DETECT-with-egg)
  cellFsmBusy = (st == SC_SETTLE || st == SC_SAMPLE || st == SC_RESULT ||
                 eggSession || padArrivalSeen)
#if SIMPLE_CELL_UI
                || (scaleUiPhase >= 2)
#endif
    ;
  // Quiet GATE/PUSH soft-PWM while settling / sampling only.
  if (st == SC_SETTLE || st == SC_SAMPLE) {
    static unsigned long lastServoQuiet = 0;
    if (millis() - lastServoQuiet > 500UL) {
      lastServoQuiet = millis();
      servoPausePulses();
    }
  }
#endif
  return true;
}
#endif  // USE_CELL_FSM

#if EGG_DEVKIT && SCALE_ONLY
// Quiet until empty is stable, then start weight-only prints.
static void scaleWiringHunt() {
  static long ring[16];
  static int rn = 0;
  static int ri = 0;

  long a = 0;
  if (hxReadOnce(&a) && hxRawOk(a) && !hxStuck(a)) {
    ring[ri] = a;
    ri = (ri + 1) & 15;
    if (rn < 16) rn++;
  }
  if (rn < 8) return;

  long lo = ring[0], hi = ring[0], sum = 0;
  for (int i = 0; i < rn; i++) {
    long v = ring[i];
    if (v < lo) lo = v;
    if (v > hi) hi = v;
    sum += v;
  }
  if ((hi - lo) > 80L) return;

  long mid = sum / rn;
  applyEmptyZero(mid, "wiring lock zero");
  idleAdc = mid;
  emptyAdc = mid;
  haveIdle = true;
  scale.set_offset(mid);
  hxLastRaw = mid;
  factor = CELL_COUNTS_PER_GRAM;
  scale.set_scale(factor);
  scaleBenchReady = true;
  Serial.println("current weight: 0.00 g");
}

// SCALE_ONLY: grams = raw_d / factor. Factor from kitchen-scale cXX.X (or ~705.5 default).
static void scaleAccuracyTest() {
  static unsigned long lastPrint = 0;
  static long histD[4];
  static int histN = 0;

  long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
  // Use learned factor from c70.4 / prefs; reject old first-egg=50 junk (~1010+).
  float f = CELL_COUNTS_PER_GRAM;
  if (!calIsSoftAuto && factor >= 400.0f && factor <= 950.0f) f = factor;

  unsigned long now = millis();
  if (lastPrint != 0 && (now - lastPrint) < 3000UL) return;

  long buf[9];
  int n = 0;
  for (int i = 0; i < 9; i++) {
    long a = 0;
    if (hxReadOnce(&a) && hxRawOk(a) && !hxStuck(a)) {
      long dd = a - zero;
      if (dd < 0) dd = -dd;
      buf[n++] = dd;
    }
    delay(20);
    yield();
  }
  if (n < 5) return;
  lastPrint = now;

  for (int i = 1; i < n; i++) {
    long v = buf[i];
    int j = i;
    while (j > 0 && buf[j - 1] > v) {
      buf[j] = buf[j - 1];
      j--;
    }
    buf[j] = v;
  }
  long d = buf[n / 2];

  if (d < 500L) {
    histN = 0;
    scaleBenchLastD = 0;
    Serial.println("current weight: 0.00 g");
    return;
  }

  if (histN < 4) {
    histD[histN++] = d;
  } else {
    histD[0] = histD[1];
    histD[1] = histD[2];
    histD[2] = histD[3];
    histD[3] = d;
  }

  long mn = histD[0], mx = histD[0];
  for (int i = 0; i < histN; i++) {
    if (histD[i] < mn) mn = histD[i];
    if (histD[i] > mx) mx = histD[i];
  }
  long span = mx - mn;
  bool stable = (histN >= 3 && span <= 1500L && mn >= 8000L);
  if (stable) scaleBenchLastD = (mn + mx) / 2;

  float g = (float)d / f;
  g = ((float)((int)(g * 4.0f + 0.5f))) / 4.0f;

  if (!stable && d >= 8000L) {
    Serial.printf("current weight: %.2f g  (settling)\n", g);
    return;
  }

  // Class directly from grams (bench UI) — same 6 bands as sizeClassOf.
  const char* label = nullptr;
  if (g >= JUMBO_MAX_G) label = "not weight";
  else if (g >= JUMBO_MIN_G) label = "JUMBO";
  else if (g >= XL_MIN_G) label = "EXTRA LARGE";
  else if (g >= LARGE_MIN_G) label = "LARGE";
  else if (g >= MEDIUM_MIN_G) label = "MEDIUM";
  else if (g >= SMALL_MIN_G) label = "SMALL";
  else if (g >= PEWEE_MIN_G) label = "PEWEE";

  if (g < EMPTY_THRESHOLD_G) {
    Serial.printf("current weight: %.2f g\n", g);
  } else if (label) {
    Serial.printf("current weight: %.2f g  ? %s\n", g, label);
  } else {
    Serial.printf("current weight: %.2f g\n", g);  // < 47: grams only
  }
}
#endif

void loop() {
  handleSerial();
#if EGG_DEVKIT
#if SCALE_ONLY
  // Feed the task WDT ï¿½ a long HX711 wait must not TG0WDT_SYS_RESET the chip.
  yield();
  if (stationOn && scaleBenchReady) {
    scaleAccuracyTest();
    return;
  }
  if (stationOn && !scaleBenchReady) {
    scaleWiringHunt();
    return;
  }
  // Old bench state machine is not used for the accuracy test.
  if (false && stationOn && scaleBenchReady) {
    enum { ST_EMPTY = 0,
           ST_SETTLE = 1,
           ST_RESULT = 2 };
    static int st = ST_EMPTY;
    static unsigned long settleStart = 0;
    static unsigned long pulseAt = 0;
    static unsigned long resultAt = 0;
    static float resultG = 0;
    static int emptyHits = 0;
    static long keepD = 0;  // locked egg raw delta
    static float settleW[24];
    static long settleD[24];
    static int settleN = 0;
    static int settleMsgSec = -1;

    auto scaleF = [&]() -> float {
      float f = factor;
      if (f < 1.5f || f > 25.0f) f = 4.0f;
      return f;
    };

    // Prefer samples whose delta is in egg band (skip HX711 mode-hop outliers).
    auto readEggPrefer = [&](long* outRaw, long* outD, float* outW) -> bool {
      long buf[20];
      int n = 0;
      for (int i = 0; i < 30 && n < 18; i++) {
        long a = 0;
        if (scale.is_ready()) {
          a = scale.read();
          if (!hxStuck(a) && hxRawOk(a)) buf[n++] = a;
        } else if (hxReadOnce(&a) && !hxStuck(a) && hxRawOk(a)) {
          buf[n++] = a;
        }
        delay(3);
      }
      if (n < 5) return false;
      long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
      float f = scaleF();
      long eggRaw[20];
      long eggD[20];
      int eggN = 0;
      for (int i = 0; i < n; i++) {
        long sd = buf[i] - zero;
        long ad = sd < 0 ? -sd : sd;
        float gw = (float)ad / f;
        if (ad >= 100 && ad <= 550 && gw >= 25.0f && gw <= 120.0f) {
          eggRaw[eggN] = buf[i];
          eggD[eggN] = ad;
          eggN++;
        }
      }
      long raw, d;
      if (eggN >= 3) {
        for (int i = 0; i < eggN; i++) {
          for (int j = i + 1; j < eggN; j++) {
            if (eggD[j] < eggD[i]) {
              long td = eggD[i];
              eggD[i] = eggD[j];
              eggD[j] = td;
              long tr = eggRaw[i];
              eggRaw[i] = eggRaw[j];
              eggRaw[j] = tr;
            }
          }
        }
        raw = eggRaw[eggN / 2];
        d = eggD[eggN / 2];
      } else {
        for (int i = 0; i < n; i++) {
          for (int j = i + 1; j < n; j++) {
            if (buf[j] < buf[i]) {
              long t = buf[i];
              buf[i] = buf[j];
              buf[j] = t;
            }
          }
        }
        raw = buf[n / 2];
        long sd = raw - zero;
        d = sd < 0 ? -sd : sd;
      }
      float w = (float)d / f;
      if (w < 0) w = 0;
      hxLastRaw = raw;
      *outRaw = raw;
      *outD = d;
      *outW = w;
      return true;
    };

    long raw = 0, d = 0;
    float w = 0;
    if (!readEggPrefer(&raw, &d, &w)) {
      delay(5);
      return;
    }

    bool eggLike = (w >= 30.0f && w <= 110.0f && d >= 100 && d <= 550);
    bool giantHop = (d > 900 || w > 160.0f);

    if (st == ST_EMPTY) {
      if (eggLike) {
        st = ST_SETTLE;
        settleStart = millis();
        settleN = 0;
        settleMsgSec = -1;
        keepD = d;
        emptyHits = 0;
        settleW[settleN] = w;
        settleD[settleN] = d;
        settleN = 1;
        Serial.println("Egg spike ï¿½ settling 3sï¿½");
      } else if (giantHop) {
        applyEmptyZero(raw, "empty hop");
        idleAdc = raw;
        emptyAdc = raw;
        scale.set_offset(raw);
        if (millis() - pulseAt >= 1000UL) {
          pulseAt = millis();
          Serial.println("0.00 g");
        }
      } else if (w < 12.0f) {
        emptyHits = 0;
        if (millis() - pulseAt >= 1000UL) {
          pulseAt = millis();
          Serial.println("0.00 g");
        }
      } else {
        if (++emptyHits >= 5) {
          emptyHits = 0;
          applyEmptyZero(raw, "empty junk");
          idleAdc = raw;
          emptyAdc = raw;
          scale.set_offset(raw);
        }
        if (millis() - pulseAt >= 1000UL) {
          pulseAt = millis();
          Serial.println("0.00 g");
        }
      }
    } else if (st == ST_SETTLE) {
      unsigned long elapsed = millis() - settleStart;
      int sec = (int)(elapsed / 1000UL);
      if (sec != settleMsgSec && sec < 3) {
        settleMsgSec = sec;
        Serial.printf("Settlingï¿½ %d/3\n", sec + 1);
      }

      if (eggLike) {
        keepD = d;
        if (settleN < 24) {
          settleW[settleN] = w;
          settleD[settleN] = d;
          settleN++;
        }
      } else if (giantHop && keepD > 0) {
        // Remap zero so egg delta survives the hop ï¿½ do NOT tare to raw
        long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
        long signedPrev = (raw - zero);
        // Keep same magnitude keepD relative to new raw
        if (signedPrev >= 0 || (raw > zero)) emptyAdc = raw - keepD;
        else emptyAdc = raw + keepD;
        idleAdc = emptyAdc;
        scale.set_offset(emptyAdc);
      }

      if (elapsed >= 3000UL) {
        float bestW = 0;
        long bestD = 0;
        if (settleN >= 2) {
          // Median of samples collected during the 3s window
          for (int i = 0; i < settleN; i++) {
            for (int j = i + 1; j < settleN; j++) {
              if (settleW[j] < settleW[i]) {
                float tw = settleW[i];
                settleW[i] = settleW[j];
                settleW[j] = tw;
                long td = settleD[i];
                settleD[i] = settleD[j];
                settleD[j] = td;
              }
            }
          }
          bestW = settleW[settleN / 2];
          bestD = settleD[settleN / 2];
        } else if (settleN == 1) {
          bestW = settleW[0];
          bestD = settleD[0];
        } else if (eggLike) {
          bestW = w;
          bestD = d;
        }

        if (bestW >= 30.0f && bestW <= 110.0f) {
          resultG = bestW;
          serialLastD = bestD;
          lastEggLockD = bestD;
          keepD = bestD;
          st = ST_RESULT;
          resultAt = millis();
          emptyHits = 0;
          Serial.printf("Weight: %.2f g\n", resultG);
        } else {
          // No egg-band samples in 3s ï¿½ only then give up
          st = ST_EMPTY;
          settleN = 0;
          Serial.println("Settle timeout ï¿½ no stable egg (try again)");
          Serial.println("0.00 g");
        }
      }
    } else {  // ST_RESULT ï¿½ print once; hold until egg removed
      if (eggLike) {
        emptyHits = 0;
        keepD = d;
      } else if (giantHop && keepD > 0) {
        long zero = emptyAdc != 0 ? emptyAdc : idleAdc;
        if (raw >= zero) emptyAdc = raw - keepD;
        else emptyAdc = raw + keepD;
        idleAdc = emptyAdc;
        scale.set_offset(emptyAdc);
      } else if (w < 15.0f) {
        if (++emptyHits >= 2) {
          applyEmptyZero(raw, "egg removed");
          idleAdc = raw;
          emptyAdc = raw;
          scale.set_offset(raw);
          st = ST_EMPTY;
          resultG = 0;
          keepD = 0;
          settleN = 0;
          emptyHits = 0;
          Serial.println("0.00 g  (ready)");
        }
      }
      // Do not spam ï¿½ result already printed once
      (void)resultAt;
    }
    delay(5);
    return;
  }
#else
  // Slow Serial status. Final Weight/Size comes once from printEggResult.
  {
    static unsigned long serialPulseAt = 0;
    static int serialState = -1;  // 0=wait 1=settle 2=weigh 3=done
    int st = 0;
    if (weightShown || eggResultPrinted) st = 3;
    else if (eggSession) st = 2;
    else if (padArrivalSeen) st = 1;
    else st = 0;
    bool changed = (st != serialState);
    unsigned long gap = (st == 0) ? 5000UL : 4000UL;
#if !SIMPLE_CELL_UI
    if (stationOn && (changed || (millis() - serialPulseAt) >= gap)) {
      serialPulseAt = millis();
      serialState = st;
      if (st == 3) {
        if (changed) Serial.println("Status: RESULT done ï¿½ lift egg (not weighing)");
      } else if (st == 2) {
        Serial.printf("Status: WEIGHINGï¿½ d=%ld\n", serialLastD);
      } else if (st == 1) {
        if (changed) Serial.println("Egg on pad ï¿½ settlingï¿½");
        else Serial.printf("Status: SETTLINGï¿½ d=%ld\n", serialLastD);
      } else {
        Serial.printf("WAITING empty=%d d=%ld need>=%ld\n",
                      padEmptyLatched ? 1 : 0, serialLastD, serialLastNeed);
      }
    }
#else
    (void)changed;
    (void)gap;
    (void)st;
#endif
  }
#endif
#endif
  if (!stationOn) {
#if EGG_DEVKIT
    goOnline();  // never wait on WiFi for CELL
#else
#if ARDUINO_LOCAL
#else
    if (cameraAp || WiFi.status() == WL_CONNECTED) {
      goOnline();
    } else {
#if !SERIAL_WEIGHT_ONLY
      if (millis() - wifiDot >= 500) {
        wifiDot = millis();
        Serial.print(".");
      }
#endif
      if (millis() - wifiAt > 12000) {
#if !SERIAL_WEIGHT_ONLY
        Serial.println("\nRetry WiFi (prefer FTTx_1FC5-2.4G-ext)");
#endif
        connectSavedWifi();
      }
    }
#endif
#endif
    delay(5);
    return;
  }

#if EGG_DEVKIT && !SCALE_ONLY
  serviceHornPwm();  // GATE soft-PWM only here ï¿½ NOT blocking ENTRANCE stroke
  // Do NOT call serviceEntrance() before HX711 ï¿½ a 3s park blocked pollAdc forever.
  servicePush();
  serviceGate();
  serviceBeltSpeed();
  if (!beltOn || inspect != I_IDLE) {
    if (motorRun) stopBelt();
  } else if (!motorRun) {
    startBelt();
  }
#endif

#if !ARDUINO_LOCAL || GATE_FROM_FARM
  if (wifiSwitching) {
    if (WiFi.status() == WL_CONNECTED) {
      wifiSwitching = false;
      hbFails = 0;
#if !EGG_DEVKIT
      refreshStreamUrl();
      Serial.print("WiFi ");
      Serial.print(WiFi.SSID());
      Serial.print(" IP ");
      Serial.println(WiFi.localIP());
      Serial.println("Camera view " + streamUrl);
      // Keep tunnel sticky across Wiâ€‘Fi reconnect â€” never force LAN again.
      if (farmBackendIsHttps() && FARM_PUBLIC_URL[0]) {
        applyBackend(FARM_PUBLIC_URL);
        laptopSweepDone = true;
        findOctet = 0;
      } else if (strlen(FARM_BACKEND_URL) > 0) {
        applyBackend(FARM_BACKEND_URL);
        laptopSweepDone = true;
        findOctet = 0;
      } else {
        startLaptopSearch();
      }
#else
      Serial.print("WiFi ");
      Serial.print(WiFi.SSID());
      Serial.print(" IP ");
      Serial.println(WiFi.localIP());
      Serial.println("DevKit online â€” GATE waits for camera result");
#endif
    } else if (millis() - wifiAt > 15000) {
      wifiSwitching = false;
#if EGG_DEVKIT && SCALE_ONLY
#if !SERIAL_WEIGHT_ONLY
      Serial.println("WiFi switch timeout ï¿½ SCALE_ONLY");
#endif
      wifiAt = millis();
#else
#if !SERIAL_WEIGHT_ONLY
      Serial.println("Main WiFi not in range ï¿½ try next saved WiFi");
#endif
      connectSavedWifi();
      findPauseUntil = millis() + 20000;
#endif
    }
  } else if (!cameraAp && WiFi.status() != WL_CONNECTED && millis() - wifiAt > 30000) {
#if EGG_DEVKIT
    bool cellBusyWifi = padArrivalSeen || eggSession || weightShown || needForceRezero;
    if (cellBusyWifi) {
      wifiAt = millis();  // defer reconnect until egg done
    } else {
#if !SERIAL_WEIGHT_ONLY
      Serial.println("WiFi lost ï¿½ trying next saved WiFi");
#endif
      connectSavedWifi();
    }
#else
#if !SERIAL_WEIGHT_ONLY
    Serial.println("WiFi lost ï¿½ trying the next saved WiFi");
#endif
    connectSavedWifi();
#endif
  }

#if !EGG_DEVKIT
  serviceCamKeepAlive();  // always online: Wiâ€‘Fi + camera + laptop URL
  if (!wifiSwitching) findLaptopStep();
    // Live push runs in camPushTask (not here) so loop/HB cannot freeze the picture.
#endif

  if (millis() - lastMem >= 10000) {
    lastMem = millis();
  }

#if EGG_DEVKIT
#if USE_CELL_FSM
  // Load cell first. Wi-Fi and the entrance motor used to run before the
  // HX711 sample, shock the reading, and leave the monitor stuck on ready.
  {
    // CELL first ï¿½ never let GATE HB / entrance freeze Serial while weighing.
    bool entranceBlocking = entranceStrokeActive || entranceDownBusy || entranceMovingUp;
    long adcFirst = 0;
    int prFirst = 0;
    if (!entranceBlocking) {
    #if EGG_DEVKIT
  latchSckLow();
#endif
      prFirst = pollAdc(&adcFirst);
      // One short hxReadOnce if poll is quiet ï¿½ never full readAdc (can block ~1s).
      static unsigned long lastForceHx = 0;
      if (prFirst != 1 && (lastWt == 0 || millis() - lastWt > 350UL) && millis() - lastForceHx > 350UL) {
        lastForceHx = millis();
        long forced = 0;
        if (hxReadOnce(&forced) && !hxStuck(forced) && hxRawOk(forced)) {
          adcFirst = forced;
          prFirst = 1;
        }
      }
    }
    static unsigned long hxOkStreakAt = 0;
    if (prFirst == 1 && !hxStuck(adcFirst) && hxRawOk(adcFirst)) {
      lastWt = millis();
      if (hxOkStreakAt == 0) hxOkStreakAt = millis();
      if (!haveIdle) applyEmptyZero(adcFirst, "first sample");
      hxLastRaw = adcFirst;
      serviceCellFsm(adcFirst);
    } else if (!entranceBlocking) {
      hxOkStreakAt = 0;
      // Do not reprint from stale holdG here ï¿½ that caused 0?66 spam with FSM.
      static unsigned long hxDeadMsg = 0;
      unsigned long quietFor = (lastWt == 0) ? millis() : (millis() - lastWt);
      if (quietFor > 10000UL && millis() - hxDeadMsg > 10000UL) {
        hxDeadMsg = millis();
        Serial.println("HX711 quiet ï¿½ check DT=P32 SCK=P33 / 3V (egg will not weigh)");
      #if EGG_DEVKIT
  latchSckLow();
#endif
      }
    }
    bool scaleHealthy = (lastWt != 0 && millis() - lastWt < 3000UL);
    bool cellBusy = eggSession || (cellFsmState == 2 /*SETTLE*/ || cellFsmState == 3 /*SAMPLE*/) || millis() < cellEmiQuietUntil;
    // Fast LAN poll (250-350ms) so conveyor drops to 40% immediately on camera eggSeen/scanning
    // and resumes 100% on result. Do NOT require scaleHealthy so conveyor+camera work even if HX711 is quiet.
    unsigned long hbGap = (hbFails >= 2) ? 5000UL
        : (farmBackendIsHttps() ? 3500UL : (beltSlowForScan ? 250UL : 350UL));
    if (!cellBusy && !entranceBlocking && millis() - lastHb >= hbGap) {
      lastHb = millis();
      heartbeat(scaleG);
    }
    // ENTRANCE when pad idle + scale recently OK. Do NOT require a long unbroken
    // hxOkStreak ï¿½ intermittent HX blips reset the streak and froze P13 forever.
    if (!cellBusy && scaleHealthy && millis() >= entranceScaleQuietUntil && hxOkStreakAt != 0) {
      serviceEntrance();
#if !ARDUINO_LOCAL
      runInspect();
#endif
    }
    // Keep GATE/QUALITY/PUSH alive in weigh-first path (was only before this block).
    serviceHornPwm();
    servicePush();
    serviceGate();
    handleSerial();
    reportLive();
    serviceLatchedEgg();
    delay(2);
    return;
  }
#else
  // GATE HB only when CELL idle ï¿½ WiFi HB was causing d~34k EMI and hiding eggs.
  {
    bool cellBusy = padArrivalSeen || eggSession || weightShown || needForceRezero || announceEggRemoved;
    unsigned long hbGap = 4000UL;
    if (hbFails >= 2) hbGap = 8000UL;
    if (!cellBusy && millis() - lastHb >= hbGap) {
      lastHb = millis();
      heartbeat(scaleG);
    } else if (cellBusy) {
      lastHb = millis();
    }
    serviceEntrance();
  }
#endif
#else
  // Tunnel: rare HB so LIVE JPEG push owns Wiâ€‘Fi. LAN: normal cadence.
  {
    // Tunnel: rare HB so LIVE JPEG owns the TLS socket (lag killer).
    // After boot, wait for first JPEG so campush owns Wi-Fi before HB.
    unsigned long hbGap = farmBackendIsHttps() ? 60000UL
        : ((camJpgLen < 200) ? 8000UL : (hbFails > 0 ? 8000UL : 6000UL));
    // Skip HB tick entirely while a JPEG is queued for push (avoids -2 lock fights).
    if (camPushRunning && camJpgSeq != camJpgPushed) {
      /* defer */
    } else if (!camReiniting && !camInitBusy && millis() - lastHb >= hbGap) {
      lastHb = millis();
      heartbeat(scaleG);
      if (hbFails == 0) {
        Serial.printf("ONLINE HB OK  rssi=%d  jpg=%u  cam=%d  ip=%s\n",
                      WiFi.RSSI(), (unsigned)camJpgLen, camState,
                      WiFi.localIP().toString().c_str());
      } else if (hbFails == 1 || hbFails % 10 == 0) {
        Serial.printf("ONLINE recoveringâ€¦ hbFails=%d jpg=%u\n",
                      hbFails, (unsigned)camJpgLen);
      }
    }
  }
#endif

#if !ARDUINO_LOCAL
  handleSerial();
#if EGG_DEVKIT
  // Station only â€” CAM must not run inspect HTTP (it stole Wiâ€‘Fi and froze live).
  runInspect();
#endif
#endif
#endif

#if !EGG_DEVKIT
  delay(10);
  return;
#else
  // Scale: accept in-band medians (loaded cell may sit well below empty raw).
  long adc = 0;
  int pr = pollAdc(&adc);
  if (pr != 1 || hxStuck(adc) || !hxRawOk(adc)) {
    // Do NOT print here ï¿½ top-of-loop Serial already runs. Early return is OK.
    reportLive();
    serviceLatchedEgg();
    delay(1);
    return;
  }
  lastWt = millis();
  if (!haveIdle) {
    applyEmptyZero(adc, "first sample");
  }

#if USE_CELL_FSM
  // Clean IoT CELL path ï¿½ skip legacy detect/weigh spaghetti.
  serviceCellFsm(adc);
  reportLive();
  serviceLatchedEgg();
  delay(2);
  return;
#endif

  static long prevAdc = 0;
  long jump = 0;
  if (prevAdc != 0) {
    jump = adc - prevAdc;
    if (jump < 0) jump = -jump;
  }
  // Huge jump to a stuck/rail code = wiring glitch. Large jump that stays
  // readable = egg placed/removed â€” keep weighing.
  if (jump > HX_GLITCH_JUMP && hxStuck(adc)) {
    hxGlitchUntil = millis() + 400;
    hxGoodStreak = 0;
    motionN = 0;
    stillSince = 0;
    prevAdc = adc;
    reportLive();
    serviceLatchedEgg();
    return;
  }
  if (millis() < hxGlitchUntil) {
    hxGoodStreak = 0;
    prevAdc = adc;
    reportLive();
    serviceLatchedEgg();
    return;
  }
  hxGoodStreak++;
  prevAdc = adc;
  noteMotion(adc);

  // IoT: auto-zero empty pad until egg arrives (no Serial typing).
#if EGG_DEVKIT
  if (!eggSession && !weightShown && !announceEggRemoved && !padArrivalSeen && !scaleMotionBusy()) {
    healEmptyZero(adc);
    maybeAutoZero(adc);
  }
#else
  if (!eggSession && !weightShown && !announceEggRemoved) {
    healEmptyZero(adc);
    maybeAutoZero(adc);
  }
#endif

  long zeroNow = emptyAdc != 0 ? emptyAdc : idleAdc;
  long dNow = adc - zeroNow;
  if (dNow < 0) dNow = -dNow;

  // After RESULT: must REACH REMOVE or next egg never arms (your d=34k stuck).
  {
    static int postResultGoneHits = 0;
    static unsigned long resultHoldAt = 0;
    if ((weightShown || eggResultPrinted) && !announceEggRemoved && !eggSession) {
      if (resultHoldAt == 0) resultHoldAt = millis();
      long lockRef = (lastEggLockD >= EGG_GOOD_D_MIN) ? lastEggLockD : 200;
      unsigned long holdMs = millis() - resultHoldAt;
      // Egg still resting near lock ï¿½ keep holding RESULT.
      bool stillOnEgg = (dNow >= 140) && (dNow <= 400) && (dNow >= (lockRef * 55L) / 100L) && (dNow <= lockRef + 120);
      // Lift, hop, or anything outside egg lock band ? count toward REMOVE.
      bool goneLike = !stillOnEgg;
      bool forceTime = (holdMs >= 3500UL);  // never block next egg forever
      if (holdMs < 400UL) {
        postResultGoneHits = 0;
      } else if (goneLike || forceTime) {
        int need = (dNow > 2000 || forceTime) ? 2 : 3;
        if (++postResultGoneHits >= need || forceTime) {
          postResultGoneHits = 0;
          resultHoldAt = 0;
          if (hxRawOk(adc)) {
            applyEmptyZero(adc, "post-result clear");
            idleAdc = adc;
            emptyAdc = adc;
            scale.set_offset(adc);
            zeroNow = adc;
          }
          dNow = 0;
          forceResetDEma = true;
          dEmaAbs = 0;
          liveG = 0;
          scaleG = 0;
          holdPeakD = 0;
          peakDelta = 0;
          keepEggD = 0;
          announceEggRemoved = true;
          Serial.println("Clear after RESULT ï¿½ confirm EMPTY, put next egg");
          printEggRemoved(0);
        }
      } else {
        postResultGoneHits = 0;  // still on egg
      }
    } else {
      postResultGoneHits = 0;
      resultHoldAt = 0;
    }
  }

  // Track quiet egg-band bend only (never save spike/hop).
  if ((padArrivalSeen || eggSession) && dNow >= EGG_GOOD_D_MIN && dNow <= EGG_GOOD_D_MAX && motionSpan() <= 100) {
    keepEggD = dNow;
    serialLastD = dNow;
  }

  // Remap spike/hop while egg on pad ï¿½ never treat hop as weight.
  if ((padArrivalSeen || eggSession) && !weightShown && keepEggD >= EGG_GOOD_D_MIN && dNow >= EGG_HOP_D_MIN && dNow <= HX_MAX_DELTA && hxRawOk(adc)) {
    if (adc >= zeroNow) emptyAdc = adc - keepEggD;
    else emptyAdc = adc + keepEggD;
    idleAdc = emptyAdc;
    scale.set_offset(emptyAdc);
    dNow = keepEggD;
    forceResetDEma = true;
    dEmaAbs = (float)keepEggD;
    Serial.printf("HX spike ignored ? settle d=%ld\n", keepEggD);
  }

  if (dNow > HX_MAX_DELTA) {
    hxGoodStreak = 0;
    long keep = (keepEggD >= EGG_GOOD_D_MIN) ? keepEggD
                                             : (lastEggLockD >= 40 ? lastEggLockD : serialLastD);
    if ((padArrivalSeen || eggSession) && keep >= 100) {
      if (adc >= zeroNow) emptyAdc = adc - keep;
      else emptyAdc = adc + keep;
      idleAdc = emptyAdc;
      scale.set_offset(emptyAdc);
      dNow = keep;
      dEmaAbs = (float)keep;
    } else if (!padArrivalSeen && !eggSession && !weightShown && !eggResultPrinted && hxRawOk(adc) && dNow > 20000) {
      // Only true ~30k mode hops ï¿½ not egg-on d=700ï¿½2000.
      static unsigned long lastHopZeroAt = 0;
      if (millis() - lastHopZeroAt > 2500UL) {
        lastHopZeroAt = millis();
        applyEmptyZero(adc, "empty mode hop");
        idleAdc = adc;
        emptyAdc = adc;
        scale.set_offset(adc);
        Serial.println("Empty mode-hop ? re-zero 0.00 g");
        padEmptyLatched = false;
        padEmptyHits = 0;
        sawEmptySinceWeigh = false;
        eggDetectArmAfter = millis() + 1200UL;
      }
      zeroNow = emptyAdc;
      dNow = 0;
      forceResetDEma = true;
      dEmaAbs = 0;
    } else if (eggResultPrinted || weightShown) {
      // After RESULT: do not freeze on hop ï¿½ REMOVE logic already ran above.
      dNow = 0;
      forceResetDEma = true;
      dEmaAbs = 0;
    } else {
      // d=3kï¿½20k glitch while idle: ignore sample.
      reportLive();
      serviceLatchedEgg();
      return;
    }
  } else if (!padArrivalSeen && !eggSession && !weightShown && !eggResultPrinted && dNow >= 450 && dNow <= 2000 && motionSpan() <= 180 && hxRawOk(adc) && millis() >= eggDetectArmAfter) {
    // Egg on pad after bad baseline ? d stuck 700ï¿½1400. Remap into egg band.
    static int midLoadHits = 0;
    if (++midLoadHits >= 5) {
      midLoadHits = 0;
      long guess = 220;
      if (adc >= zeroNow) emptyAdc = adc - guess;
      else emptyAdc = adc + guess;
      idleAdc = emptyAdc;
      scale.set_offset(emptyAdc);
      zeroNow = emptyAdc;
      dNow = guess;
      dEmaAbs = (float)guess;
      keepEggD = guess;
      forceResetDEma = true;
      padEmptyLatched = true;
      sawEmptySinceWeigh = true;
      padEmptyBaseD = 0;
      mustSeeEmpty = false;
      Serial.printf("Egg-on mid-load ? remap d=%ld (was high)\n", guess);
    }
  } else {
    static int midLoadHits = 0;
    midLoadHits = 0;
  }
#if SCALE_ONLY
  // True corruption only: raw hops tens of thousands (e.g. -282k ? -248k).
  // Do NOT treat dï¿½900ï¿½1500 post-tare drift as a jump (that was spam in your log).
  {
    static int jumpHits = 0;
    long jumpLim = 8000;  // ~far above egg/residual; needs real baseline hop
    if (calRestD >= 50) {
      long fromCal = calRestD * 8L;
      if (fromCal > jumpLim) jumpLim = fromCal;
    }
    if (dNow > jumpLim) {
      if (++jumpHits >= 6) {
        jumpHits = 0;
        eggSession = false;
        padArrivalSeen = false;
        padEmptyLatched = false;
        sawEmptySinceWeigh = false;
        weightShown = false;
        eggResultPrinted = false;
        mustSeeEmpty = true;
        needForceRezero = false;
        static unsigned long jumpMsgAt = 0;
        if (millis() - jumpMsgAt > 5000UL) {
          jumpMsgAt = millis();
          Serial.printf(
            "BASELINE JUMP d=%ld ï¿½ clear pad, type: t\n", dNow);
        }
      }
    } else {
      jumpHits = 0;
    }
  }
#endif
  // Empty pad spikes to ~22; a real egg holds ~18ï¿½23. Use EMA, never one sample.
  if (forceResetDEma) {
    forceResetDEma = false;
    dEmaAbs = (float)dNow;
  } else if (dEmaAbs < 0.5f) {
    dEmaAbs = (float)dNow;
  } else {
    dEmaAbs = 0.82f * dEmaAbs + 0.18f * (float)dNow;
  }
  // After ENTRANCE quiet: one forced rezero (horn shifts 1 kg raw a lot).
#if EGG_DEVKIT
  {
    static bool needEntranceRezero = false;
    static unsigned long lastEntQuiet = 0;
    if (entranceScaleQuietUntil > 0 && millis() < entranceScaleQuietUntil) {
      needEntranceRezero = true;
    }
    if (needEntranceRezero && !padEmptyLatched && !padArrivalSeen && !eggSession && !weightShown && hxRawOk(adc) && millis() >= entranceScaleQuietUntil && motionSpan() <= 80) {
      needEntranceRezero = false;
      lastEntQuiet = millis();
      applyEmptyZero(adc, "post-entrance rezero");
      lastAutoZeroAt = millis();
      forceResetDEma = true;
      dEmaAbs = 0;
      dNow = 0;
      weighPrint("CELL ready after ENTRANCE ï¿½ put egg on pad");
    }
    (void)lastEntQuiet;
  }
#endif

#if EGG_DEVKIT && AUTO_TARE_C50
  serviceAutoC50(dNow, dEmaAbs);
#endif

#if EGG_DEVKIT
  // After weigh: tare only when pad empty. Never deadlock Serial on tare-wait.
  if (needForceRezero && !eggSession && !weightShown && !padArrivalSeen && millis() >= forceRezeroAfter && hxRawOk(adc)) {
    bool quietOk = (motionSpan() <= 120);
#if SCALE_ONLY
    bool looksClear = (dNow < 40);
    // If pad still loaded too long, drop tare lock so EMPTY/WAITING Serial continues.
    if (!looksClear && (millis() - forceRezeroAfter) > 6000UL) {
      needForceRezero = false;
      mustSeeEmpty = true;
      padEmptyLatched = false;
      sawEmptySinceWeigh = false;
      Serial.printf("Tare wait canceled (d=%ld) ï¿½ clear pad, watch WAITING\n", dNow);
    }
#else
    bool looksClear =
      ((dNow < 40) && (dEmaAbs < 45.0f)) || ((millis() >= forceRezeroAfter + 8000UL) && (dNow < 60));
#endif
    if (needForceRezero && quietOk && looksClear) {
      applyEmptyZero(adc, "post-weigh rezero");
      lastAutoZeroAt = millis();
      forceResetDEma = true;
      dEmaAbs = 0;
      dNow = 0;
      serialLastD = 0;
      needForceRezero = false;
      needPostGateTare = false;
      mustSeeEmpty = false;
      padEmptyLatched = true;
      padEmptyBaseD = 0;
      sawEmptySinceWeigh = true;
      eggResultPrinted = false;
      padArrivalSeen = false;
      padArrivalAt = 0;
      padArrivalHits = 0;
      padEmptyHits = 0;
      nextEggArmAfter = millis() + 400UL;
      entranceAt = millis() - ENTRANCE_EVERY_MS + ENTRANCE_BOOT_DELAY_MS;
      if (!calIsSoftAuto && factor >= FACTOR_MIN) saveFactor();
      Serial.println("Pad rezeroed ï¿½ put next egg on CELL");
    }
  }
#if SCALE_ONLY
  // Stuck empty=0 ï¿½ only rezero when bend is already low (never zero a loaded pad).
  {
    static unsigned long empty0At = 0;
    if (!needForceRezero && !eggSession && !weightShown && !padArrivalSeen && !padEmptyLatched && hxRawOk(adc) && dNow < 40) {
      if (empty0At == 0) empty0At = millis();
      if (millis() - empty0At > 2000UL) {
        empty0At = 0;
        applyEmptyZero(adc, "scale-only stuck-empty rezero");
        forceResetDEma = true;
        dEmaAbs = 0;
        dNow = 0;
        padEmptyLatched = true;
        padEmptyBaseD = 0;
        sawEmptySinceWeigh = true;
        eggResultPrinted = false;
        Serial.println("EMPTY armed ï¿½ put real egg on CELL");
      }
    } else {
      empty0At = 0;
    }
  }
#endif
  // After GATE/PUSH: auto-zero when truly quiet.
  if (needPostGateTare && !needForceRezero && !eggSession && !weightShown && !padArrivalSeen && !scaleMotionBusy()) {
    static unsigned long postGateAt = 0;
    if (postGateAt == 0) postGateAt = millis();
    if (millis() - postGateAt > 800UL && dEmaAbs < 20.0f && dNow < 25) {
      needPostGateTare = false;
      postGateAt = 0;
      if (hxRawOk(adc)) {
        applyEmptyZero(adc, "post-gate auto-zero");
        lastAutoZeroAt = millis();
        forceResetDEma = true;
        Serial.println("AUTO tare after GATE/PUSH ï¿½ ready for next egg");
      }
    } else if (millis() - postGateAt > 4000UL) {
      // Do not force tare on high d ï¿½ that poisons zero (empty d never stable).
      postGateAt = 0;
      needPostGateTare = false;
      if (hxRawOk(adc) && dNow < 30) {
        applyEmptyZero(adc, "post-gate late");
        forceResetDEma = true;
      }
    }
  }
#endif

  bool stillNow = eggStill();
  float nowGquick = actualGrams(dNow);
  float eggNeedG = TRIGGER_RISE_G;

  // --- Ready / empty cycle. IoT: Clean eggs auto-weigh on the pad (no Serial). ---
  if (!idleShownOk && !eggSession && !weightShown && !announceEggRemoved && !mustSeeEmpty && dNow < EMPTY_BAND_COUNTS) {
    if (hxRawOk(adc)) {
      emptyAdc = adc;
      idleAdc = adc;
      hxLastRaw = adc;
    }
    printIdleScale(0);
  }

  // After PUSH: wait empty, or snap tare if soft residual sticks.
  if (mustSeeEmpty && !eggSession && !weightShown && !announceEggRemoved) {
    if (clearSinceAt == 0) clearSinceAt = millis();
    // Only re-zero on truly quiet empty ï¿½ snapping at d<30 poisoned tare (~50g?100g).
    bool emptyOk = (dNow < EMPTY_BAND_COUNTS) && (dEmaAbs < 10.0f) && (millis() - clearSinceAt >= CLEAR_BEFORE_NEXT_MS);
    bool softResidual = (millis() - clearSinceAt >= 2500UL) && (dEmaAbs < 10.0f) && (dNow < 14);
    if (emptyOk || softResidual) {
      if (hxRawOk(adc) && emptyOk) {
        emptyAdc = adc;
        idleAdc = adc;
        hxLastRaw = adc;
      }
      mustSeeEmpty = false;
      clearSinceAt = 0;
      eggSeenHits = 0;
      printIdleScale(0);
    }
  }

  // DevKit+farm: auto-weigh after camera Clean (weighArmedClean / farm weighArm).
  // Latch survives egg leaving FOV until timeout / weigh / reject.
  bool farmCleanWeigh = false;
  bool pastTravel = true;
  // SCALE_ONLY: never use soft farm arrival (dï¿½12ï¿½37 false "ARRIVED" with empty pad).
#if EGG_DEVKIT && GATE_FROM_FARM
  if (weighArmedClean && millis() >= weighArmedUntil) {
    // Keep arm alive if egg already on / arriving at the load cell.
    if (padArrivalSeen || padEmptyLatched || dEmaAbs >= 12.0f) {
      weighArmedUntil = millis() + 45000UL;
      Serial.println("Clean weigh arm extended ï¿½ egg still on load-cell path");
    } else {
      weighArmedClean = false;
      weighArmedAt = 0;
      padEmptyLatched = false;
      padArrivalSeen = false;
      padArrivalAt = 0;
      padArrivalHits = 0;
      if (!eggSession && !sortCycleBusy && !pushArmed && !pushReturn && !weightShown && !sizeDone && gateCycleNeedsPush) {
        gateCycleBusy = false;
        gateCycleNeedsPush = false;
      }
      Serial.println("Clean weigh arm expired ï¿½ GATE stays latched until farm idle");
    }
  }
  pastTravel = (weighArmedAt == 0) || ((millis() - weighArmedAt) >= PAD_TRAVEL_MS);
  bool farmWindow = weighArmedClean && (millis() < weighArmedUntil);
  if (farmWindow && !pastTravel) {
    static unsigned long travelMsgAt = 0;
    if (millis() - travelMsgAt > 1000UL) {
      travelMsgAt = millis();
      unsigned long left = PAD_TRAVEL_MS - (millis() - weighArmedAt);
      Serial.printf("Belt travel (4â€“5s) â€” load cell listens in %lu ms\n", left);
    }
  }
  // Soft thresholds once past travel (empty latch / arrival sense / lock).
  farmCleanWeigh = farmWindow && pastTravel;
#endif
  // Empty floor: must beat measured empty noise by a wide margin (soft cell flickers).
  // Farm-armed: softer bend floor so under-reading cells still lock real eggs.
  // Soft cell: real ~50g egg often rests at dï¿½16ï¿½22 ï¿½ never require 28+.
  long autoMinD = farmCleanWeigh ? 12L : AUTO_WEIGH_MIN_D;
  long placeMinD = farmCleanWeigh ? 12L : PLACE_RISE_COUNTS;
  // Soft cell 50g ï¿½ d 14ï¿½22. emptyNoiseD+28 made needBendï¿½40 ? never saw eggs.
  long needBend = farmCleanWeigh ? 12L : (emptyNoiseD + 5L);
  if (needBend < autoMinD) needBend = autoMinD;
  if (needBend < placeMinD) needBend = placeMinD;
  if (needBend > 18) needBend = 18;
  // Instant d is flicker. Loaded pad must hold EMA in the egg band.
  // Instant d is flicker. Loaded pad must hold EMA in the egg band.
  // CRITICAL: do NOT reject when peekG > MAX ï¿½ super-heavy was invisible (always idle 0g).
  bool onCell = ((long)(dEmaAbs + 0.5f) >= 10) && (dNow >= 10) && (dNow <= HX_MAX_DELTA);
  float peekG = actualGrams((long)(dEmaAbs + 0.5f));
  if (peekG > LIVE_MAX_G) peekG = LIVE_MAX_G;
  // After RESULT / no session: never keep live grams from residual (ghost weigh).
  if (weightShown || eggResultPrinted || announceEggRemoved) {
    scaleG = 0;
    liveG = 0;
    peekG = 0;
  } else if (onCell && peekG >= 5.0f && (padArrivalSeen || eggSession)) {
    scaleG = peekG;
    liveG = peekG;
  } else if (!eggSession && !padArrivalSeen) {
    scaleG = 0;
    liveG = 0;
  }
  float minLockG = 18.0f;  // soft under-read OK; heavy also OK (no upper reject)
  bool massOnPad = onCell && ((long)(dEmaAbs + 0.5f) >= needBend) && (peekG >= minLockG || dNow >= 12);
  bool stableEgg = massOnPad && (farmCleanWeigh || eggStill());
  bool allowWeigh = true;
#if EGG_DEVKIT
  // --- Load-cell arrival sense (after 4ï¿½5s travel) ---
  // 1) Latch empty  2) Sense egg landed  3) settle  4) Weigh + record.
  static unsigned long waitEmptyMsg = 0;
  static unsigned long senseMsgAt = 0;
  if (farmCleanWeigh && !eggSession && !weightShown && !eggResultPrinted
#if SCALE_ONLY
      && false  // disabled ï¿½ use strict CELL path only
#endif
  ) {
    if (!padEmptyLatched) {
      const long emptyAllowD = 30;
      bool padLooksEmpty = (dEmaAbs < 14.0f) || (dNow < emptyAllowD && dEmaAbs < 18.0f);
      if (padLooksEmpty) {
        if (++padEmptyHits >= 3) {
          padEmptyHits = 0;
          padEmptyLatched = true;
          padEmptyBaseD = (long)(dEmaAbs + 0.5f);
          if (dNow < emptyAllowD && dNow > padEmptyBaseD) padEmptyBaseD = dNow;
          padArrivalSeen = false;
          padArrivalAt = 0;
          padArrivalHits = 0;
          mustSeeEmpty = false;
          awaitNextEgg = true;
          idleShownOk = true;
          Serial.printf("Pad empty (d=%ld ema=%.0f) ï¿½ sensing egg arrival\n",
                        dNow, dEmaAbs);
        }
      } else {
        padEmptyHits = 0;
        if (millis() - waitEmptyMsg > 1500UL) {
          waitEmptyMsg = millis();
          Serial.printf("Waiting pad empty before sense (d=%ld ema=%.0f)\n",
                        dNow, dEmaAbs);
        }
      }
    } else if (!padArrivalSeen) {
      long rise = dNow - padEmptyBaseD;
      if (rise < 0) rise = 0;
      long riseEma = (long)(dEmaAbs + 0.5f) - padEmptyBaseD;
      if (riseEma < 0) riseEma = 0;
      // Soft cell: ignore ENTRANCE shake / empty noise (need sustained ~28+).
      long farmArriveD = (factor < 1.0f && lastTareSpan <= 120) ? 28L : 12L;
#if LOAD_CELL_KG == 1
      // Reject empty noise hops (d=2000+) ï¿½ only real egg band ~40ï¿½85g.
      bool arrived = !scaleMotionBusy() && (dNow >= 140 && dNow <= 420) && (peekG >= 35.0f && peekG <= 95.0f) && (riseEma >= PAD_ARRIVAL_RISE_D || rise >= 40);
#else
      bool arrived = !scaleMotionBusy() && (dEmaAbs >= (float)farmArriveD) && (riseEma >= PAD_ARRIVAL_RISE_D || rise >= PAD_ARRIVAL_RISE_D) && (massOnPad || (dNow >= farmArriveD && rise >= 14)) && (peekG >= 15.0f || dNow >= farmArriveD) && (peekG <= MAX_EGG_G);
#endif
      if (arrived) {
        if (++padArrivalHits >= 2) {
          padArrivalSeen = true;
          padArrivalAt = millis();
          padArrivalHits = 0;
          Serial.printf(
            "Egg spike ï¿½ settle %lu ms then weigh (rise=%ld d=%ld ~%.1fg)\n",
            (unsigned long)PAD_IMPACT_SETTLE_MS, rise, dNow, peekG);
        }
      } else {
        padArrivalHits = 0;
        // Keep empty baseline fresh while waiting so slow drift does not fake arrival.
        if (dNow < EMPTY_BAND_COUNTS) {
          padEmptyBaseD = (padEmptyBaseD * 3 + dNow) / 4;
        }
#if !SERIAL_WEIGHT_ONLY
        if (millis() - senseMsgAt > 8000UL) {
          senseMsgAt = millis();
          Serial.printf("Load cell sensingï¿½ d=%ld rise=%ld (need +%ld)\n",
                        dNow, rise, PAD_ARRIVAL_RISE_D);
        }
#endif
      }
    } else if (padArrivalAt > 0 && (millis() - padArrivalAt) < PAD_IMPACT_SETTLE_MS) {
      // Egg is on pad but still bouncing on the screw â€” do not lock yet.
      static unsigned long impactMsgAt = 0;
      if (millis() - impactMsgAt > 800UL) {
        impactMsgAt = millis();
        unsigned long left =
          PAD_IMPACT_SETTLE_MS - (millis() - padArrivalAt);
        Serial.printf("Settlingï¿½ weigh in %lu ms\n", left);
      }
    }
  } else if (!farmCleanWeigh) {
    padEmptyHits = 0;
  }
  // Weigh/record only after egg settled on pad (never on travel or screw impact).
  bool impactSettled = padArrivalSeen && padArrivalAt > 0 && (millis() - padArrivalAt) >= PAD_IMPACT_SETTLE_MS;
  // Pad-first / SCALE_ONLY: farmCleanWeigh starts false each loop ï¿½ do NOT
  // require it here or needHits stays 99 and SETTLING never starts WEIGH.
  int needHits = (impactSettled && (farmCleanWeigh || padArrivalSeen)) ? 2 : 99;
  // Cell detects REAL egg only: must see empty first, then big sustained rise.
#if EGG_DEVKIT && (WEIGH_PAD_FIRST || !GATE_FROM_FARM)
  static unsigned long cellArriveAt = 0;
  static int cellRiseHits = 0;
  static int cellEmptyHits = 0;
  bool camBlocksWeigh = rejectedEgg || farmSortResult[0] == 'R' || !strncmp(farmCamResult, "Crack", 5) || !strncmp(farmCamResult, "Dirty", 5);
  // Pending AUTO-CAL (1 kg) or learned/typed cal.
  bool softCell = calIsSoftAuto;
  long cellEmptyMax;
  long cellNeed;
#if LOAD_CELL_KG == 1
  if (softCell) {
#if SCALE_ONLY
    // Uncalibrated: soft detect. Prefer known 50g ? c50 before trusting grams.
    cellNeed = 40;
    cellEmptyMax = 12;
#else
    // Soft 1kg: egg ~d 200ï¿½250 @ factor~4. Detect below that; empty stays low.
    cellNeed = emptyNoiseD + 40L;
    if (cellNeed < 80) cellNeed = 80;
    if (cellNeed > 160) cellNeed = 160;
    cellEmptyMax = emptyNoiseD + 10;
    if (cellEmptyMax < 20) cellEmptyMax = 20;
    if (cellEmptyMax > 40) cellEmptyMax = 40;
#endif
  } else {
#if SCALE_ONLY
    // After c50: real egg ï¿½ calRestD (50g?dï¿½200). Residual d=20ï¿½80 must NOT trigger.
    cellNeed = (calRestD * 55L) / 100L;  // ~55% of known-weight bend
    if (cellNeed < 100) cellNeed = 100;
    if (cellNeed > 180) cellNeed = 180;
    cellEmptyMax = 12;  // empty only when nearly zero; mid residual ? type t
#else
    // Calibrated 1kg: egg ï¿½ =45% of cal bend (dï¿½200 for ~50g).
    cellNeed = emptyNoiseD + 50L;
    if (calRestD >= 150) {
      long fromCal = (calRestD * 45L) / 100L;
      if (fromCal > cellNeed) cellNeed = fromCal;
    }
    if (cellNeed < 100) cellNeed = 100;
    if (cellNeed > 200) cellNeed = 200;
    cellEmptyMax = 30;
    if (emptyNoiseD + 8 < cellEmptyMax) cellEmptyMax = emptyNoiseD + 8;
    if (cellEmptyMax < 15) cellEmptyMax = 15;
#endif
  }
#else
  if (softCell) {
    cellEmptyMax = 28;
    cellNeed = 40;
  } else {
    cellNeed = 200;
    if (factor >= 1.0f) {
      long g40 = (long)(40.0f * factor + 0.5f);
      if (g40 > cellNeed) cellNeed = g40;
    }
    if (lastTareSpan > 200) {
      long floorFromNoise = lastTareSpan / 2;
      if (floorFromNoise > cellNeed) cellNeed = floorFromNoise;
    }
    if (calRestD >= 40) {
      long halfCal = calRestD / 2;
      if (halfCal > cellNeed) cellNeed = halfCal;
    }
    if (cellNeed > 900) cellNeed = 900;
    cellEmptyMax = cellNeed / 4;
    if (cellEmptyMax < 40) cellEmptyMax = 40;
    if (cellEmptyMax > 180) cellEmptyMax = 180;
  }
#endif

  bool cellMotionSkip = scaleMotionBusy();
  float filtG = actualGrams((long)(dEmaAbs + 0.5f));
  if (filtG < 0) filtG = 0;
  if (filtG > LIVE_MAX_G) filtG = LIVE_MAX_G;
  // Empty: instant d matters most (EMA lagged after lift ? empty=0 forever).
  bool cellLooksEmpty = !cellMotionSkip && (dNow < cellEmptyMax);
  if (cellLooksEmpty) {
    dEmaAbs = 0.5f * dEmaAbs + 0.5f * (float)dNow;
  }
  static bool emptyLatchAnnounced = false;
  // Block empty sense only during short cooldown (not forever on tare lock).
  if (millis() < nextEggArmAfter) {
    cellLooksEmpty = false;
  }
#if !SCALE_ONLY
  // Allow EMPTY sense while post-weigh tare pending (was blocking 2nd egg forever).
  if (needForceRezero && dNow > 60) cellLooksEmpty = false;
#endif
  if (!eggSession && !weightShown && !padArrivalSeen && millis() >= nextEggArmAfter) {
    int needEmptyHits = 6;
#if SCALE_ONLY
    needEmptyHits = 3;
    // SCALE_ONLY: allow EMPTY confirm even if post-weigh tare still pending.
    if (needForceRezero && dNow < 40) cellLooksEmpty = true;
#endif
    if (cellLooksEmpty) {
      if (++cellEmptyHits >= needEmptyHits) {
        cellEmptyHits = 0;
        padEmptyLatched = true;
        padEmptyBaseD = dNow;
        sawEmptySinceWeigh = true;
        eggResultPrinted = false;
        weightShown = false;
        sessionDone = false;
        mustSeeEmpty = false;
        if (needForceRezero && dNow < 40 && hxRawOk(hxLastRaw)) {
          applyEmptyZero(hxLastRaw, "empty-confirm tare");
          forceResetDEma = true;
          dEmaAbs = 0;
          needForceRezero = false;
        }
        if (!emptyLatchAnnounced) {
          emptyLatchAnnounced = true;
#if !SCALE_ONLY
          Serial.println("EMPTY confirmed ï¿½ put egg on CELL");
#endif
        }
      }
    } else if (!padEmptyLatched && cellEmptyHits > 0) {
      cellEmptyHits--;
    }
  }
#if !SCALE_ONLY
  // Do NOT drop EMPTY on mid residual (d=80ï¿½140). Your PASS log lost empty=1
  // that way and never reached weigh. Keep latch until real egg or clear empty.
#endif
#if SCALE_ONLY
  // Baseline refresh ONLY when empty is confirmed quiet ï¿½ never on residual mid-band.
  {
    static unsigned long microZeroAt = 0;
    static unsigned long ambResidAt = 0;
    if (padEmptyLatched && !padArrivalSeen && !eggSession && !weightShown && !needForceRezero && hxRawOk(hxLastRaw) && dNow < cellEmptyMax && dEmaAbs < (float)(cellEmptyMax + 4) && motionSpan() <= 60 && (millis() - microZeroAt) > 2000UL) {
      microZeroAt = millis();
      applyEmptyZero(hxLastRaw, "empty baseline");
      forceResetDEma = true;
      dEmaAbs = 0;
      dNow = 0;
      serialLastD = 0;
      padEmptyBaseD = 0;
    }
    // Residual after lift: do NOT absorb into baseline (would poison next egg).
    if (!eggSession && !weightShown && !padArrivalSeen && dNow > cellEmptyMax && dNow < cellNeed) {
      if (ambResidAt == 0) ambResidAt = millis();
      if (millis() - ambResidAt > 5000UL) {
        ambResidAt = millis();
        padEmptyLatched = false;
        sawEmptySinceWeigh = false;
        needForceRezero = false;
        mustSeeEmpty = true;
        Serial.printf(
          "Residual d=%ld ï¿½ clear mechanical pressure, then type: t\n", dNow);
      }
    } else {
      ambResidAt = 0;
    }
  }
#endif
  if (!padEmptyLatched) emptyLatchAnnounced = false;

#if LOAD_CELL_KG == 1
  long riseNeed = softCell ? (cellNeed / 3) : (cellNeed / 4);
#else
  long riseNeed = softCell ? 20L : (cellNeed / 2);
#endif
  long riseNow = dNow - padEmptyBaseD;
  if (riseNow < 0) riseNow = 0;
  // Instant d can beat need while EMA lags (egg on pad d=169 ema=75 missed before).
  float eggGmin = 40.0f;
  long needEma = (cellNeed * 60L) / 100L;
#if SCALE_ONLY
  if (needEma < 20) needEma = 20;  // was min 60 ï¿½ blocked egg at d=32
#else
  // 1kg pad: real egg often dï¿½200ï¿½250 @ factor~4 ï¿½ don't demand ema=60 forever
  if (needEma < 40) needEma = 40;
#endif
  // Real 1kg egg @ factor~4: dï¿½140ï¿½380 (~40ï¿½85g). Hop/spike =420 never starts weigh.
  const long EGG_D_MIN_1KG = EGG_GOOD_D_MIN;
  const long EGG_D_MAX_1KG = EGG_GOOD_D_MAX;
  bool eggBandD = (dNow >= EGG_D_MIN_1KG && dNow <= EGG_D_MAX_1KG);
  bool eggBandG = (filtG >= 35.0f && filtG <= 95.0f);
  bool riseRaw = padEmptyLatched && sawEmptySinceWeigh && eggBandD && eggBandG && (dNow >= cellNeed || dNow >= EGG_D_MIN_1KG) && ((long)(dEmaAbs + 0.5f) >= needEma || eggBandD) && (riseNow >= riseNeed || eggBandD);
  // Do not use weak gram path ï¿½ under-cal residual made false YES without egg.
  bool riseG = false;
  (void)eggGmin;
#if WEIGH_PAD_FIRST
  camBlocksWeigh = false;  // pad-first: Crack/Dirty must not freeze CELL
#endif
  // Detect ONLY after real EMPTY latch + sustained egg bend (no empty-pad weigh).
  {
    static unsigned long stableEggAt = 0;
    static unsigned long leftBandAt = 0;
    static int emptyConfirmHits = 0;
    // Confirm empty pad first ï¿½ residual/hop must not look like an egg.
    const long EMPTY_CONFIRM_D = 55;
    bool armOk = (millis() >= nextEggArmAfter) && (millis() >= eggDetectArmAfter) && (millis() >= entranceScaleQuietUntil) && !scaleMotionBusy() && !cellMotionSkip;
    if (!padArrivalSeen && !eggSession && !weightShown && !eggResultPrinted && armOk && !padEmptyLatched) {
      if (dNow < EMPTY_CONFIRM_D && dEmaAbs < (float)(EMPTY_CONFIRM_D + 10) && motionSpan() <= 100) {
        if (++emptyConfirmHits >= 5) {
          emptyConfirmHits = 0;
          padEmptyLatched = true;
          sawEmptySinceWeigh = true;
          padEmptyBaseD = dNow;
          mustSeeEmpty = false;
          Serial.printf("EMPTY ok (d=%ld) ï¿½ now put egg on CELL\n", dNow);
        }
      } else {
        emptyConfirmHits = 0;
      }
    } else {
      emptyConfirmHits = 0;
    }

    long emaNow = (long)(dEmaAbs + 0.5f);
    long riseFromEmpty = dNow - padEmptyBaseD;
    if (riseFromEmpty < 0) riseFromEmpty = 0;
    // Path A: EMPTY latched then clear rise into mid band.
    bool inEggA = padEmptyLatched && sawEmptySinceWeigh && armOk && (dNow >= 150 && dNow <= 360) && (emaNow >= 140 && emaNow <= 360) && (filtG >= 40.0f && filtG <= 85.0f) && (riseFromEmpty >= 90 || padEmptyBaseD <= 20) && motionSpan() <= 160;
    // Path B: egg already on pad (empty=0 forever after hops) ï¿½ stable mid band.
    bool inEggB = armOk && !padEmptyLatched && (dNow >= 150 && dNow <= 360) && (emaNow >= 140 && emaNow <= 360) && (filtG >= 40.0f && filtG <= 85.0f) && motionSpan() <= 140;
    bool inEggD = inEggA || inEggB;
    if (!eggSession && !weightShown && !padArrivalSeen && inEggD) {
      leftBandAt = 0;
      if (stableEggAt == 0) {
        stableEggAt = millis();
        Serial.printf("Egg band d=%ld ï¿½ hold still 2sï¿½\n", dNow);
        keepEggD = dNow;
      } else if (millis() - stableEggAt >= EGG_HOLD_DETECT_MS) {
        stableEggAt = 0;
        mustSeeEmpty = false;
        needForceRezero = false;
        padEmptyLatched = true;
        sawEmptySinceWeigh = true;
        if (padEmptyBaseD <= 0 || padEmptyBaseD > 80) padEmptyBaseD = 0;
        padArrivalSeen = true;
        padArrivalAt = millis();
        settleQuietAt = 0;
        cellArriveAt = millis();
        cellRiseHits = 0;
        idleShownOk = true;
        awaitNextEgg = true;
        sessionDone = false;
        eggResultPrinted = false;
        weightShown = false;
        announceEggRemoved = false;
        weighArmedClean = true;
        weighArmedUntil = millis() + 45000UL;
        weighArmedAt = millis() - PAD_TRAVEL_MS;
        farmCleanWeigh = true;
        keepEggD = dNow;
        Serial.printf("Egg Detected: YES ï¿½ settle (d=%ld%s)\n", dNow,
                      inEggB ? " loaded" : "");
      } else {
        keepEggD = dNow;
      }
    } else if (!padArrivalSeen && stableEggAt != 0) {
      if (leftBandAt == 0) leftBandAt = millis();
      if (millis() - leftBandAt > 800UL) {
        stableEggAt = 0;
        leftBandAt = 0;
      }
    }
  }
  // Hard reject: noise/hop outside egg band can never start a weigh.
  if (!eggBandD || dNow >= EGG_HOP_D_MIN) riseRaw = false;
  // Secondary path disabled for empty-pad safety ï¿½ primary hold path only.
  bool cellHasEgg = false;
  (void)riseRaw;
  (void)riseG;
#if SCALE_ONLY
  int needRiseHits = 2;
  cellHasEgg = !cellMotionSkip && !camBlocksWeigh && haveIdle && !mustSeeEmpty && millis() >= nextEggArmAfter && !eggSession && !weightShown && !eggResultPrinted && padEmptyLatched && sawEmptySinceWeigh && eggBandD;
#else
  int needRiseHits = 2;
#endif
  if (cellHasEgg && !padArrivalSeen) {
    if (++cellRiseHits >= needRiseHits) {
      cellRiseHits = 0;
      mustSeeEmpty = false;
      idleShownOk = true;
      awaitNextEgg = true;
      sessionDone = false;
      eggResultPrinted = false;
      weightShown = false;
      announceEggRemoved = false;
      padArrivalSeen = true;
      padArrivalAt = millis();
#if !SCALE_ONLY
      Serial.println("Egg Detected: YES ï¿½ settlingï¿½");
#endif
      weighArmedClean = true;
      weighArmedUntil = millis() + 45000UL;
      weighArmedAt = millis() - PAD_TRAVEL_MS;
      farmCleanWeigh = true;
      if (cellArriveAt == 0) cellArriveAt = millis();
    }
  } else {
    if (!padArrivalSeen) cellRiseHits = 0;
    long cancelD = softCell ? cellEmptyMax : (cellNeed / 3);
    bool inSettle = padArrivalAt > 0 && (millis() - padArrivalAt) < (PAD_IMPACT_SETTLE_MS + 2500UL);
    // Only abort on huge hops (your 55g egg briefly hit d=733 ï¿½ don't kill that)
    static int noiseAbortHits = 0;
    bool noiseNotEgg = (dNow > 2500 || (long)(dEmaAbs + 0.5f) > 2000);
    if ((padArrivalSeen || eggSession) && !weightShown && noiseNotEgg) {
      if (++noiseAbortHits >= 6) {
        noiseAbortHits = 0;
        padArrivalSeen = false;
        padArrivalAt = 0;
        cellArriveAt = 0;
        eggSession = false;
        eggSessionAt = 0;
        weighArmedClean = false;
#if !SCALE_ONLY
        Serial.printf("False start (noise d=%ld) ï¿½ no egg, back to WAITING\n",
                      dNow);
#endif
      }
    } else if (padArrivalSeen && !eggSession && !weightShown && !inSettle && keepEggD < EGG_GOOD_D_MIN && dNow < cancelD && dEmaAbs < (float)cancelD) {
      // Only false-start if we never saved an egg bend (hop zeroed d).
      noiseAbortHits = 0;
      padArrivalSeen = false;
      padArrivalAt = 0;
      cellArriveAt = 0;
#if !SCALE_ONLY
      Serial.println("False start ï¿½ back to WAITING");
#endif
    } else {
      noiseAbortHits = 0;
    }
    if (!eggSession && !weightShown && cellLooksEmpty) cellArriveAt = 0;
  }
  if (padArrivalSeen && padArrivalAt > 0) {
    unsigned long settleAge = millis() - padArrivalAt;
    // Quiet egg band OR saved keepEggD (brief hops must not kill settle).
    bool quietBand = (dNow >= EGG_GOOD_D_MIN && dNow <= EGG_GOOD_D_MAX) && motionSpan() <= 180 && !scaleMotionBusy();
    if (quietBand) {
      keepEggD = dNow;
      if (settleQuietAt == 0) settleQuietAt = millis();
    } else if (keepEggD >= EGG_GOOD_D_MIN && dNow < EGG_HOP_D_MIN) {
      // Flicker / mode-hop under egg ï¿½ keep quiet clock if we already have bend.
      if (settleQuietAt == 0) settleQuietAt = millis();
    } else if (dNow >= EGG_HOP_D_MIN) {
      // Spike: remap using keepEggD; do not wipe quiet clock if egg bend known.
      static unsigned long spikeMsgAt = 0;
      if (millis() - spikeMsgAt > 900UL) {
        spikeMsgAt = millis();
        Serial.printf("Spike d=%ld ï¿½ holding settle d=%ld\n", dNow, keepEggD);
      }
    }
    // Fast path: impact settle + short quiet (or keepEggD after settle time).
    bool quietLongEnough =
      (settleQuietAt > 0 && (millis() - settleQuietAt) >= SETTLE_QUIET_MS);
    bool haveEggBend = (keepEggD >= EGG_GOOD_D_MIN && keepEggD <= EGG_GOOD_D_MAX);
    bool settleOk = settleAge >= PAD_IMPACT_SETTLE_MS && haveEggBend && (quietLongEnough || settleAge >= (PAD_IMPACT_SETTLE_MS + 600UL));
    if (!settleOk && settleAge >= (PAD_IMPACT_SETTLE_MS + 6000UL) && !haveEggBend && dNow < 80 && dEmaAbs < 80.0f) {
      padArrivalSeen = false;
      padArrivalAt = 0;
      settleQuietAt = 0;
      cellArriveAt = 0;
      eggSession = false;
      keepEggD = 0;
      Serial.printf("Settle abort ï¿½ not an egg (d=%ld)\n", dNow);
    } else if (settleOk) {
      impactSettled = true;
      needHits = 2;
      farmCleanWeigh = true;
      weighArmedClean = true;
      weighArmedUntil = millis() + 45000UL;
      awaitNextEgg = true;
      if (keepEggD >= EGG_GOOD_D_MIN) {
        dNow = keepEggD;
        dEmaAbs = (float)keepEggD;
      }
#if SCALE_ONLY
      if (!eggSession && !weightShown && !eggResultPrinted && settleAge >= 800UL && dNow >= 70) {
        eggSeenHits = needHits;
      }
#endif
    } else if (settleAge >= PAD_IMPACT_SETTLE_MS && !eggSession) {
      static unsigned long waitQuietMsg = 0;
      if (millis() - waitQuietMsg > 800UL) {
        waitQuietMsg = millis();
        Serial.printf("Settlingï¿½ d=%ld keep=%ld\n", dNow, keepEggD);
      }
    }
  }
  // Keep Serial snapshot updated ï¿½ actual prints are at top of loop().
  serialLastD = dNow;
  serialLastNeed = cellNeed;
#endif
  // Soft egg d~14ï¿½30; learned egg d hundreds ï¿½ never require d>=80 on soft cell.
  long weighMinD = 12;
#if EGG_DEVKIT && (WEIGH_PAD_FIRST || !GATE_FROM_FARM)
#if LOAD_CELL_KG == 1
  weighMinD = calIsSoftAuto ? AUTO_CAL_MIN_D : 40L;
  if (!calIsSoftAuto && factor >= 1.0f) {
    long g25 = (long)(25.0f * factor + 0.5f);
    if (g25 > weighMinD) weighMinD = g25;
  }
#else
  weighMinD = (factor < 1.0f && lastTareSpan <= 120) ? 12L : 80L;
#endif
#endif
  // Weigh only after quiet settle in egg band ï¿½ never on spike/hop.
  bool quietEggNow = (dNow >= EGG_GOOD_D_MIN && dNow <= EGG_GOOD_D_MAX) && (keepEggD >= EGG_GOOD_D_MIN && keepEggD <= EGG_GOOD_D_MAX) && motionSpan() <= 100;
  bool emaOk = quietEggNow && (dEmaAbs >= (float)EGG_GOOD_D_MIN && dEmaAbs <= (float)EGG_GOOD_D_MAX);
  bool padForceWeigh = padArrivalSeen && impactSettled && quietEggNow && emaOk;
  allowWeigh = awaitNextEgg && impactSettled && quietEggNow && ((farmCleanWeigh && massOnPad && emaOk) || padForceWeigh);


#else
  int needHits = EGG_SEEN_HITS_NEED;
  allowWeigh = massOnPad;
#endif
#if EGG_DEVKIT && WEIGH_PAD_FIRST
  // Load cell detect ? weigh. Do not require stableEgg (that stalled Serial).
  bool eggLike = awaitNextEgg && !eggSession && !weightShown && !eggResultPrinted && !sessionDone && allowWeigh && (millis() >= weighCooldownUntil);
#else
  bool eggLike = awaitNextEgg && idleShownOk && !mustSeeEmpty && !eggSession && !weightShown && !announceEggRemoved && !eggResultPrinted && !sessionDone && stableEgg && allowWeigh && (millis() >= weighCooldownUntil);
#endif
#if EGG_DEVKIT && WEIGH_PAD_FIRST
  // Pad-first: never clear hits just because farm cue is late.
#else
  if (!farmCleanWeigh && !eggSession) {
    eggSeenHits = 0;  // camera not Clean â†’ never accumulate empty-pad hits
  }
#endif
  if (eggLike) {
    int hitsNeed = needHits;
#if EGG_DEVKIT && WEIGH_PAD_FIRST
    if (hitsNeed > 2) hitsNeed = 2;  // pad detect ? weigh now
#endif
    if (++eggSeenHits >= hitsNeed) {
      // Final gate: refuse to open WEIGHING on a spike reading.
      long startD = (keepEggD >= EGG_GOOD_D_MIN) ? keepEggD : dNow;
      if (startD < EGG_GOOD_D_MIN || startD > EGG_GOOD_D_MAX || dNow >= EGG_HOP_D_MIN) {
        eggSeenHits = 0;
        Serial.printf("Hold still ï¿½ spike d=%ld, need quiet %ldï¿½%ld\n", dNow,
                      EGG_GOOD_D_MIN, EGG_GOOD_D_MAX);
      } else {
        eggSession = true;
        eggSessionAt = millis();
        weightSince = eggSessionAt;
        emptyAdcAtEgg = (emptyAdc != 0) ? emptyAdc : idleAdc;
        sessionBestRestG = 0;
        sessionPeakD = startD;
        awaitNextEgg = false;
        sessionDone = false;
        eggGoneHits = 0;
        smoothD = (float)startD;
        dEmaAbs = (float)startD;
        holdPeakD = 0;
        holdPeakAt = 0;
#if !SCALE_ONLY
        Serial.println("========== CELL: WEIGHING ==========");
        Serial.printf("settled d=%ld  ema=%.0f  ï¿½ sampling (no spike)\n", startD,
                      dEmaAbs);
        Serial.println("====================================");
#endif
      }
    }
  } else if (!eggSession) {
    if (dNow < EMPTY_BAND_COUNTS) eggSeenHits = 0;
  }

  bool looksEmpty = (dNow < EMPTY_BAND_COUNTS);

  // After a printed result: clear only when truly empty â€” never d<26 (overlaps egg band 19â€“36).
  static int liftClearHits = 0;
  if (announceEggRemoved || weightShown) {
#if SCALE_ONLY
    bool liftEmpty = (dNow < 40) && (dEmaAbs < 45.0f);
#else
    bool liftEmpty = looksEmpty && dNow < 12;
#endif
    if (liftEmpty) {
      if (++liftClearHits >= 4) {
        liftClearHits = 0;
#if EGG_DEVKIT
        gateHoldUntil = 0;
#endif
        clearEggToEmpty(dNow);
        postWeight(0);
        reportLive();
        serviceLatchedEgg();
        return;
      }
    } else {
      liftClearHits = 0;
    }
  } else {
    liftClearHits = 0;
  }

  // Lift cancel only on sustained near-zero.
  if (eggSession && !weightShown && !announceEggRemoved && !eggResultPrinted) {
    if (dNow < 5) {
      if (++eggGoneHits >= 8) {
        eggSession = false;
        eggSessionAt = 0;
        eggGoneHits = 0;
        eggSeenHits = 0;
        holdPeakD = 0;
        smoothD = 0;
        sessionDone = false;
        awaitNextEgg = true;
        idleShownOk = true;
        weighCooldownUntil = millis() + 300UL;
#if EGG_DEVKIT
        // Same Clean egg â€” re-arm; sense emptyâ†’arrival again when egg returns.
        weighArmedClean = true;
        weighArmedUntil = millis() + WEIGH_ARMED_MS;
        padEmptyLatched = false;
        padArrivalSeen = false;
        padArrivalAt = 0;
        padArrivalHits = 0;
        padEmptyHits = 0;
        servoResumePulses();
#endif
        Serial.println("Egg lifted â€” waiting for egg on pad again");
      }
    } else {
      eggGoneHits = 0;
    }
  }

  if (dNow < EMPTY_NOISE_COUNTS && !eggSession) {
    smoothD = 0.15f * smoothD + 0.85f * (float)dNow;
    if (smoothD < (float)EMPTY_NOISE_COUNTS) smoothD = 0;
    holdPeakD = 0;
    holdPeakAt = 0;
  } else if (smoothD < 1.0f) {
    smoothD = (float)dNow;
  } else {
    smoothD = 0.55f * smoothD + 0.45f * (float)dNow;
  }

  // Keep peak during weigh â€” clearing it mid-session made late lock peak=0.
  if (!eggSession && holdPeakD > 0 && millis() - holdPeakAt > PEAK_HOLD_MS) {
    holdPeakD = 0;
    holdPeakAt = 0;
  }

  // While moving, peak is OK for "something is there". When still, use smoothed resting bend
  // â€” NEVER lock on holdPeakD (that is the hand/placement bump and changes every try).
  long dUse = (long)(smoothD + 0.5f);
  if (!stillNow && holdPeakD > dUse) dUse = holdPeakD;
  if (dUse > HX_MAX_DELTA) dUse = 0;

  if (dNow < EMPTY_NOISE_COUNTS && holdPeakD < FORCE_COUNTS) {
    if (!haveClearEmpty) {
      clearEmptyAdc = adc;
      haveClearEmpty = true;
    } else {
      clearEmptyAdc = (clearEmptyAdc * 3 + adc) / 4;
    }
  }

  // Prefer quiet egg-band bend ï¿½ never chase placement/spike peak.
  long restD = (long)(smoothD + 0.5f);
  if (eggSession || eggLike) {
    if (keepEggD >= EGG_GOOD_D_MIN && keepEggD <= EGG_GOOD_D_MAX) {
      restD = keepEggD;
    } else if (dNow >= EGG_GOOD_D_MIN && dNow <= EGG_GOOD_D_MAX) {
      restD = (restD * 2 + dNow) / 3;
    }
    // Ignore hop samples entirely for gram path.
    if (dNow >= EGG_HOP_D_MIN) {
      if (keepEggD >= EGG_GOOD_D_MIN) restD = keepEggD;
    }
  }
  float raw = gramsFromDelta(restD);
  if (raw < EGG_G) raw = actualGrams(restD > 0 ? restD : dNow);
  if (raw < EGG_G && (eggLike || eggSession)) raw = nowGquick >= EGG_G ? nowGquick : raw;
  // Stay in egg path for whole sticky session (wobble must not abort the 6s wait).
  bool haveBend = eggSession || eggLike;
  if (!weightShown && !announceEggRemoved) {
    haveBend = haveBend || (holdPeakD >= FORCE_COUNTS && (millis() - holdPeakAt) <= PEAK_HOLD_MS);
  }

  if (!haveBend) {
    lowStreak++;
    int needClear = (announceEggRemoved || weightShown) ? 8 : 25;
    if (lowStreak >= needClear) {
      bool hadW = (lastStableG >= EGG_G || weightShown || announceEggRemoved);
      // CRITICAL: only "egg removed" when pad is actually empty.
      // (Was firing at d=822 ? ghost next weigh with no egg.)
      bool padReallyEmpty = (dNow < 40) && (dEmaAbs < 45.0f);
      if (hadW && padReallyEmpty) {
        clearEggToEmpty(dNow);
        postWeight(0);
      } else if (hadW && !padReallyEmpty) {
        lowStreak = 0;  // keep waiting for real empty
      } else {
        eggPeakD = 0;
        smoothD = 0;
        holdPeakD = 0;
        holdPeakAt = 0;
        smoothG = 0;
        scaleG = 0;
        liveG = 0;
        lastGoodG = 0;
        lastStableG = 0;
        eggHits = 0;
        weightSince = 0;
        weightShown = false;
        eggSession = false;
        eggSessionAt = 0;
        wasEmpty = true;
      }
    }
    reportLive();
    serviceLatchedEgg();
    return;
  }

  // Keep updating grams while wood wobbles â€” do NOT return early or lock never runs.
  eggHits++;
  if (eggHits > 20) eggHits = 20;
  lowStreak = 0;
  emptySince = 0;
  // Always track live grams during a session (even small rises above static).
  if (raw >= eggNeedG || nowGquick >= eggNeedG) {
    float use = (raw >= eggNeedG) ? raw : nowGquick;
    if (smoothG < eggNeedG) smoothG = use;
    else smoothG = 0.55f * smoothG + 0.45f * use;
  }
  lastGoodG = (smoothG >= eggNeedG) ? smoothG : nowGquick;
  lastGoodAt = millis();
  if (lastGoodG >= eggNeedG) {
    scaleG = lastGoodG;
    liveG = lastGoodG;
  }

  unsigned long bendAge = (eggSessionAt > 0) ? (millis() - eggSessionAt) : 0;
  // Farm path already waited PAD_IMPACT_SETTLE_MS before starting the session.
  bool bendReady = eggSessionAt > 0 && bendAge >= WEIGHT_SETTLE_MS;

  // Lock samples â€” DevKit IoT auto-weigh uses the same path as CAM (no Serial "egg").
  static int restSampleN = 0;
  static float restSampleSum = 0;
  if (!eggSession) {
    restSampleN = 0;
    restSampleSum = 0;
  }

  if (!weightShown && !eggResultPrinted && !sessionDone && eggSession && eggSessionAt > 0) {
#if EGG_DEVKIT
    // Egg lifted before RESULT ï¿½ only if no saved egg bend (ignore hop dips).
    {
      static int earlyGoneHits = 0;
#if SCALE_ONLY
      long goneMax = 35;
      int goneNeed = 10;
#else
      long goneMax = 40;
      int goneNeed = 8;
#endif
      bool reallyGone = (keepEggD < EGG_GOOD_D_MIN) && (dNow < goneMax) && (dEmaAbs < (float)goneMax);
      if (bendAge >= 600UL && reallyGone) {
        if (++earlyGoneHits >= goneNeed) {
          earlyGoneHits = 0;
          eggSession = false;
          eggSessionAt = 0;
          padArrivalSeen = false;
          padArrivalAt = 0;
          padEmptyLatched = false;
          sawEmptySinceWeigh = false;
          restSampleN = 0;
          restSampleSum = 0;
          sessionPeakD = 0;
          Serial.println("Egg left pad before RESULT ï¿½ wait EMPTY, put egg again");
        }
      } else {
        earlyGoneHits = 0;
      }
    }
    if (!eggSession) {
      // fall through ï¿½ session aborted
    } else
#endif
    {
      long sampleD = (long)(smoothD + 0.5f);
      if (sampleD < EGG_D_LO && dNow >= EGG_D_LO) sampleD = dNow;
      if (sampleD > REST_D_MAX) sampleD = REST_D_MAX;
#if EGG_DEVKIT
      // Resting EMA only ï¿½ never chase peak (d=837 spike ? fake 85g JUMBO).
      long emaNow = (long)(dEmaAbs + 0.5f);
      if (emaNow > sessionPeakD && emaNow <= REST_D_MAX) sessionPeakD = emaNow;
#endif
      // Reject empty residual samples â€” do not average noise into a fake egg.
      // Farm-armed Soft cell: lower bend + gram floors so lock still commits.
      long restMinD = farmCleanWeigh ? 10L : REST_D_MIN;
      long restAutoD = farmCleanWeigh ? 10L : AUTO_WEIGH_MIN_D;
#if EGG_DEVKIT && LOAD_CELL_KG == 1
#if SCALE_ONLY
      if (!calIsSoftAuto && calRestD >= 28) {
        long eggFloorD = (calRestD * 25L) / 100L;
        if (eggFloorD < 25) eggFloorD = 25;
        if (eggFloorD > restMinD) restMinD = eggFloorD;
        if (eggFloorD > restAutoD) restAutoD = eggFloorD;
      } else {
        if (restMinD < 25) restMinD = 25;
        if (restAutoD < 25) restAutoD = 25;
      }
#else
      if (!calIsSoftAuto && calRestD >= 200) {
        long eggFloorD = (calRestD * 45L) / 100L;
        if (eggFloorD > restMinD) restMinD = eggFloorD;
        if (eggFloorD > restAutoD) restAutoD = eggFloorD;
      }
#endif
#endif
      float minSampleG = farmCleanWeigh ? minLockG : MIN_EGG_G;
#if SCALE_ONLY
      minSampleG = 5.0f;
#endif
      bool stableBend = true;
#if EGG_DEVKIT
      long span = motionSpan();
#if SCALE_ONLY
      // Your egg sat stable at d=32 ï¿½ that must count as stable.
      stableBend = (span <= 220) && (emaNow >= 25) && (dNow >= 25);
#else
      stableBend = (span <= 150) && (emaNow >= restMinD) && (dNow >= (emaNow * 70L) / 100L) && (dNow <= (emaNow * 135L) / 100L + 40);
#endif
#endif
      bool sampleOk = bendReady && stableBend && sampleD >= restMinD && sampleD >= restAutoD;
#if EGG_DEVKIT && LOAD_CELL_KG == 1
      // Quiet mid-band only ï¿½ high settle noise (280ï¿½380) skewed to fake Jumbo.
      long sampleMax = 280;
      if (calRestD >= 150 && calRestD <= 280) sampleMax = (calRestD * 125L) / 100L;
      if (sampleMax > 300) sampleMax = 300;
      if (sampleD < EGG_GOOD_D_MIN || sampleD > sampleMax) sampleOk = false;
      if (dNow >= EGG_HOP_D_MIN) sampleOk = false;
      if (motionSpan() > 160) sampleOk = false;  // wood wobble ? reject
#endif
#if SCALE_ONLY
      if (bendReady && stableBend && (emaNow >= 25 || dNow >= 25)) sampleOk = true;
      int needRest = 3;
      unsigned long giveUpMs = 2000UL;
#else
      int needRest = farmCleanWeigh ? 3 : (REST_SAMPLES_NEED + 2);
      unsigned long giveUpMs = farmCleanWeigh ? 2500UL : WEIGHT_GIVE_UP_MS;
#endif
      if (sampleOk) {
        long useD = sampleD;
#if EGG_DEVKIT
        if (emaNow >= EGG_GOOD_D_MIN && emaNow <= EGG_GOOD_D_MAX) useD = emaNow;
        if (keepEggD >= EGG_GOOD_D_MIN && keepEggD <= EGG_GOOD_D_MAX) useD = keepEggD;
#endif
        float g = actualGrams(useD);
        float w = displayGrams(g);
        if (w >= minSampleG && w <= MAX_EGG_G) {
          restSampleSum += g;
          restSampleN++;
          sessionBestRestG = (sessionBestRestG < 0.5f) ? g : (0.5f * sessionBestRestG + 0.5f * g);
        }
#if SCALE_ONLY
        else if (useD >= 25) {
          restSampleN++;  // stable bend counts even if grams low
        }
#endif
      }
#if SCALE_ONLY
      // Egg stable on pad ? lock weight + class (don't wait forever).
      bool readyPrint = bendReady && stableBend && restSampleN >= needRest && (emaNow >= 25 || dNow >= 25);
      bool forcePrint = bendAge >= 900UL && (emaNow >= 25 || dNow >= 25);
      if (forcePrint && restSampleN < needRest) restSampleN = needRest;
#else
      bool readyPrint = bendReady && restSampleN >= needRest;
      bool forcePrint = bendAge >= WEIGHT_FORCE_LOCK_MS && restSampleN >= needRest;
#endif
      // Fast path: never block 3s in sampleRestDelta ï¿½ that ate the result.
      if ((readyPrint || forcePrint) && restSampleN >= needRest) {
        long dLock = (long)(smoothD + 0.5f);
#if EGG_DEVKIT
        // Lock = resting EMA (stable). Ignore instant spikes.
        long emaD = (long)(dEmaAbs + 0.5f);
        if (emaD > 0) dLock = emaD;
        if (calRestD >= 150 && dLock > (calRestD * 125L) / 100L) {
          dLock = (calRestD * 125L) / 100L;
        }
        // Soft CAL: learn factor only (no RESULT). Else measure real grams.
        if (autoLearnFactorFromBend(dLock)) {
          restSampleN = 0;
          restSampleSum = 0;
          // CAL done or still waiting ï¿½ never fall through to fake 55g RESULT.
          if (!calIsSoftAuto) {
            eggSession = false;
            eggSeenHits = 0;
            servoResumePulses();
          }
        } else
#endif
        {
#if EGG_DEVKIT
          if ((dLock < EGG_GOOD_D_MIN || dLock > EGG_GOOD_D_MAX) && keepEggD >= EGG_GOOD_D_MIN && keepEggD <= EGG_GOOD_D_MAX) {
            dLock = keepEggD;
          }
          // Never commit a spike/hop as weight.
          if (dLock < EGG_GOOD_D_MIN || dLock > EGG_GOOD_D_MAX) {
            Serial.printf("Reject lock spike d=%ld ï¿½ wait quiet settle\n", dLock);
            restSampleN = 0;
            restSampleSum = 0;
          } else
#endif
          {
            // Cap lock ï¿½ empty-pad hop d=350+ became fake 85g Jumbo.
            if (dLock > 280) dLock = 280;
            if (keepEggD >= 160 && keepEggD <= 280 && dLock > keepEggD + 30) {
              dLock = keepEggD;
            }
            lastEggLockD = dLock;
            lastEggLockDf = (float)dLock;
            float lockG = serialGramsFromDf((float)dLock);
            if (restSampleN > 0) {
              float avgG = restSampleSum / (float)restSampleN;
              // Prefer average of quiet samples when close to lock.
              if (avgG >= minSampleG && avgG <= MAX_EGG_G) {
                float diff = lockG - avgG;
                if (diff < 0) diff = -diff;
                if (diff <= 12.0f || lockG > LIVE_MAX_G - 0.5f) lockG = avgG;
              }
            }
            if (lockG > LIVE_MAX_G) lockG = LIVE_MAX_G;
            // Soft cell egg ~d14+; learned cell needs much more.
            long minLockD = (factor < 1.0f && lastTareSpan <= 120) ? 12L : 80L;
            if (dLock < minLockD) {
              restSampleN = 0;
              restSampleSum = 0;
            } else {
              // One result only ï¿½ printEggResult inside commitEggResult (no lock spam).
              if (commitEggResult(lockG)) {
                restSampleN = 0;
                restSampleSum = 0;
                sessionPeakD = 0;
#if EGG_DEVKIT
                servoResumePulses();
#endif
              } else {
                // Keep sampling ï¿½ quiet rate-limit is inside commitEggResult.
                restSampleN = needRest > 2 ? (needRest - 2) : 0;
              }
            }
          }  // end quiet-band commit
        }    // end else !autoLearn
      }
      if (!weightShown && !eggResultPrinted && bendAge >= giveUpMs) {
        long dLock = (long)(smoothD + 0.5f);
#if EGG_DEVKIT
        long emaD = (long)(dEmaAbs + 0.5f);
        if (emaD >= EGG_GOOD_D_MIN && emaD <= EGG_GOOD_D_MAX) dLock = emaD;
        if (keepEggD >= EGG_GOOD_D_MIN && keepEggD <= EGG_GOOD_D_MAX)
          dLock = keepEggD;
        bool wasSoftGive = calIsSoftAuto;
        if (dLock < EGG_GOOD_D_MIN || dLock > EGG_GOOD_D_MAX) {
          Serial.printf("Give-up wait settleï¿½ d=%ld (need %ldï¿½%ld)\n", dLock,
                        EGG_GOOD_D_MIN, EGG_GOOD_D_MAX);
          eggSessionAt = millis() - (WEIGHT_SETTLE_MS + 200UL);
          restSampleN = 0;
          restSampleSum = 0;
        } else if (autoLearnFactorFromBend(dLock)) {
          eggSessionAt = millis() - (WEIGHT_SETTLE_MS + 200UL);
          restSampleN = 0;
          restSampleSum = 0;
        } else
#endif
        {
          if (calRestD >= 150 && dLock > (calRestD * 130L) / 100L) dLock = calRestD;
          if (keepEggD >= EGG_GOOD_D_MIN && keepEggD <= 280 && dLock > keepEggD + 40)
            dLock = keepEggD;
          float tryG = serialGramsFromDf((float)dLock);
          (void)wasSoftGive;
          if (tryG < minSampleG && sessionBestRestG >= minSampleG) {
            tryG = sessionBestRestG;
          }
          if (tryG > LIVE_MAX_G) tryG = LIVE_MAX_G;
          lastEggLockD = dLock;
          if (commitEggResult(tryG)) {
            restSampleN = 0;
            restSampleSum = 0;
            sessionPeakD = 0;
#if EGG_DEVKIT
            servoResumePulses();
#endif
          }
        }
        // Only force RESULT from a saved quiet egg bend ï¿½ never invent spike grams.
#if EGG_DEVKIT
        if (!eggResultPrinted && bendAge >= 12000UL && keepEggD >= EGG_GOOD_D_MIN && keepEggD <= EGG_GOOD_D_MAX) {
          long forceD = keepEggD;
          if (factor < 2.0f || factor > 6.0f) {
            factor = (float)forceD / AUTO_CAL_KNOWN_G;
            if (factor < 2.0f) factor = 4.0f;
            if (factor > 6.0f) factor = 4.0f;
            gPerCount = 1.0f / factor;
            scale.set_scale(factor);
          }
          calIsSoftAuto = false;
          lastEggLockD = forceD;
          float forceG = serialGramsFromDf((float)forceD);
          if (forceG > LIVE_MAX_G) forceG = LIVE_MAX_G;
          Serial.printf("RESULT from settled d=%ld ? %.1fg\n", forceD, forceG);
          if (commitEggResult(forceG)) {
            restSampleN = 0;
            restSampleSum = 0;
            sessionPeakD = 0;
            servoResumePulses();
          }
        } else if (!eggResultPrinted && bendAge >= 15000UL) {
          Serial.println("Weigh timeout ï¿½ lift egg, wait EMPTY, put again (no fake g)");
          eggSession = false;
          eggSessionAt = 0;
          padArrivalSeen = false;
          padArrivalAt = 0;
          settleQuietAt = 0;
          keepEggD = 0;
          eggSeenHits = 0;
          restSampleN = 0;
          restSampleSum = 0;
          mustSeeEmpty = true;
          padEmptyLatched = false;
          sawEmptySinceWeigh = false;
          servoResumePulses();
        }
#endif
        if (!eggResultPrinted && eggSession) {
          // Soft retry: keep same session, do not reprint CELL: WEIGHING banner.
          eggSessionAt = millis() - (WEIGHT_SETTLE_MS + 100UL);
          restSampleN = 0;
          restSampleSum = 0;
#if EGG_DEVKIT
          sessionDone = false;
          awaitNextEgg = false;
          mustSeeEmpty = false;
          idleShownOk = true;
          weighArmedClean = true;
          weighArmedUntil = millis() + WEIGH_ARMED_MS;
          padEmptyLatched = true;
          padArrivalSeen = true;
          padArrivalAt = millis() - PAD_IMPACT_SETTLE_MS;
          weighCooldownUntil = millis() + 200UL;
          eggSeenHits = 0;
          servoResumePulses();
#else
          sessionDone = true;
          awaitNextEgg = false;
          mustSeeEmpty = true;
          idleShownOk = false;
          clearSinceAt = 0;
#endif
        }
      }
    }  // end else still eggSession (after early-gone check)
  }

  if (liveG >= EGG_G) {
    emptySince = 0;
    if (wasEmpty) {
      wasEmpty = false;
      // Do not clear a result that already printed â€” wait for egg removed.
      if (!eggResultPrinted && !announceEggRemoved) {
        postedEgg = false;
        inspectedEgg = false;
        rejectedEgg = false;
        camRejectDone = false;
        sizeDone = false;
        pendingSize = "";
      }
      lastStableG = liveG;
      stableAt = millis();
      if (!pendingSize.length()) pendingSize = sizeClassOf(liveG);
    } else {
      float dd = liveG - lastStableG;
      if (dd < 0) dd = -dd;
      if (lastStableG < EGG_G || dd > 8.0f) {
        lastStableG = liveG;
        stableAt = millis();
      } else {
        lastStableG = 0.75f * lastStableG + 0.25f * liveG;
      }
    }
    if (inspect == I_IDLE && gramsStable()) {
      pendingSize = sizeClassOf(lastStableG);
    }
  } else if (!wasEmpty && millis() > ignoreEmptyUntil && (lastGoodAt == 0 || millis() - lastGoodAt > 400)) {
    if (emptySince == 0) emptySince = millis();
    else if (millis() - emptySince > 300) {
      wasEmpty = true;
      postedEgg = false;
      inspectedEgg = false;
      rejectedEgg = false;
      camRejectDone = false;
      sizeDone = false;
      pendingSize = "";
      lastStableG = 0;
      lastGoodG = 0;
      lastGoodAt = 0;
      lowStreak = 0;
      eggHits = 0;
      weightSince = 0;
      weightShown = false;
      stableAt = 0;
      inspect = I_IDLE;
      inspectPosted = false;
      emptyIdleAt = millis();
#if EGG_DEVKIT
      if (millis() >= gateHoldUntil) {
        servoStop();
        servoWriteUs(SERVO_SIZE_PIN, PUSH_HOME_US);
        servoWriteUs(SERVO_REJECT_PIN, SORT_MID_US);
      }
#else
      servoStop();
      servoWriteUs(SERVO_SIZE_PIN, PUSH_HOME_US);
      servoWriteUs(SERVO_REJECT_PIN, SORT_MID_US);
#endif
      pushArmed = false;
      pushReturn = false;
      sortCycleBusy = false;
      eggLatched = false;
      emptySince = 0;
      if (announceEggRemoved) printEggRemoved(dNow);
      else {
        eggResultPrinted = false;
        needIdlePrint = false;
      }
      postWeight(0);
    }
  }

  // emptyAdc is locked after tare. Never follow a slow egg placement into a new zero.
  // That bug made finger-press work (fast jump) but a resting egg look like 0.0 g.
  if (wasEmpty && haveIdle && inspect == I_IDLE && raw < EGG_G) {
    long fromEmpty = adc - emptyAdc;
    if (fromEmpty < 0) fromEmpty = -fromEmpty;
    if (fromEmpty < EMPTY_NOISE_COUNTS) {
      emptyIdleAt = millis();
      smoothG = 0;
      scaleG = 0;
      liveG = 0;
      raw = 0;
    }
  } else if (!wasEmpty) {
    emptyIdleAt = millis();
  }

  // Only clear to empty when the bar is truly light â€” do not wipe a resting egg.
  if (!eggLatched && !irEgg && inspect == I_IDLE && !postedEgg && raw < EGG_G && liveG < EGG_G && smoothG < EGG_G) {
    long fromEmpty = adc - emptyAdc;
    if (fromEmpty < 0) fromEmpty = -fromEmpty;
    if (fromEmpty < EMPTY_NOISE_COUNTS) {
      smoothG = 0;
      scaleG = 0;
      liveG = 0;
      raw = 0;
      eggHits = 0;
      weightSince = 0;
      weightShown = false;
      wasEmpty = true;
    }
  }

#endif  // EGG_DEVKIT weigh path
  reportLive();

  serviceLatchedEgg();
}