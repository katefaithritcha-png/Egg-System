from pathlib import Path

p = Path(r"c:\Egg System\firmware\esp32_cam_egg_station\esp32_cam_egg_station.ino")
lines = p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
text = "".join(lines)

def replace_once(old: str, new: str, label: str) -> str:
    global text
    if old not in text:
        # try normalized newlines
        raise SystemExit(f"missing: {label}")
    text = text.replace(old, new, 1)
    print("ok", label)

replace_once("#define CAM_SOFT_JPEG_Q 48", "#define CAM_SOFT_JPEG_Q 42", "jpeg q")
replace_once(
    '  Serial.println("FW 2026-10-29e NET-FAST2");',
    '  Serial.println("FW 2026-10-29f NET-LIVE");',
    "fw banner",
)
replace_once(
    "      uint32_t gap = farmBackendIsHttps() ? 40 : CAM_LIVE_PUSH_MS;\n"
    "      if (pr == -2) gap = 40;\n"
    "      else if (pr != 0) gap = farmBackendIsHttps() ? 200 : CAM_LIVE_PUSH_MAX_MS;\n",
    "      uint32_t gap = farmBackendIsHttps() ? 60 : CAM_LIVE_PUSH_MS;\n"
    "      if (pr == -2) gap = 40;\n"
    "      else if (pr != 0) gap = farmBackendIsHttps() ? 900 : CAM_LIVE_PUSH_MAX_MS;\n",
    "push gap",
)

marker = "static void tunnelTlsPrepareEarly() {\n"
idx = text.find(marker)
if idx < 0:
    raise SystemExit("prepare marker missing")
reset_fn = """static void tunnelTlsResetClient() {
  if (gTunnelCli) {
    gTunnelCli->stop();
    delete gTunnelCli;
    gTunnelCli = nullptr;
  }
  eggEnableTlsPsram();
  gTunnelCli = new (std::nothrow) WiFiClientSecure();
  if (gTunnelCli) {
    gTunnelCli->setInsecure();
    gTunnelCli->setTimeout(8);
    gTunnelCli->setHandshakeTimeout(12);
  }
}

"""
if "tunnelTlsResetClient" not in text:
    text = text[:idx] + reset_fn + text[idx:]
    print("ok reset helper")

# Patch httpsPostRaw fail streak
start = text.find("static int httpsPostRaw(const char* path, const uint8_t* body, size_t bodyLen,")
if start < 0:
    raise SystemExit("httpsPostRaw missing")
end = text.find("\nint postFrame()", start)
if end < 0:
    raise SystemExit("postFrame marker missing")
old_block = text[start:end]
if "tlsFailStreak" in old_block:
    print("httpsPostRaw already patched")
else:
    new_block = """static int httpsPostRaw(const char* path, const uint8_t* body, size_t bodyLen,
                        const char* contentType, bool keepAlive = true) {
  static uint8_t tlsFailStreak = 0;
  int code = httpsPostRawOnce(path, body, bodyLen, contentType, keepAlive, false);
  // Stale keep-alive socket after HB / Cloudflare close — one fresh retry.
  if ((code == -1 || code == -3) && keepAlive) {
    code = httpsPostRawOnce(path, body, bodyLen, contentType, keepAlive, true);
  }
  if (code == -1 || code == -3) {
    if (tlsFailStreak < 250) tlsFailStreak++;
    if (tlsFailStreak >= 3) {
      Serial.println("TUNNEL TLS client reset after fail streak");
      tunnelTlsResetClient();
      tlsFailStreak = 0;
      vTaskDelay(pdMS_TO_TICKS(400));
    }
  } else if (code >= 200 && code < 400) {
    tlsFailStreak = 0;
  }
  return code;
}

"""
    text = text[:start] + new_block + text[end:]
    print("ok httpsPostRaw streak")

p.write_text(text, encoding="utf-8")
print("wrote", p)
