from pathlib import Path

p = Path(r"c:\Egg System\Egg System\firmware\esp32_cam_egg_station\esp32_cam_egg_station.ino")
text = p.read_text(encoding="utf-8")

# Insert HTTPClient-based gate cue fetch before heartbeat() if not present
helper = r'''
#if EGG_DEVKIT
// No-PSRAM DevKit: HTTPClient.getString() reliably reads CF JSON (chunked OK).
// Custom mbedtls line readers were returning http=200 with empty body.
static int devkitFetchGateCue(char* outBody, size_t outCap) {
  if (outBody && outCap) outBody[0] = 0;
  if (!farmBackendIsHttps()) return -1;
  eggEnableTlsPsram();
  WiFiClientSecure cli;
  cli.setInsecure();
  cli.setTimeout(12000);
  HTTPClient http;
  http.setReuse(false);
  http.setConnectTimeout(10000);
  http.setTimeout(12000);
  String url = String(FARM_PUBLIC_URL) + "/api/gate-cue";
  if (!http.begin(cli, url)) {
    Serial.println("DevKit gate-cue begin fail");
    return -1;
  }
  http.addHeader("Accept", "application/json");
  http.addHeader("Accept-Encoding", "identity");
  http.addHeader("Connection", "close");
  if (strlen(FARM_DEVICE_TOKEN) > 0) {
    http.addHeader("X-Farm-Device-Token", FARM_DEVICE_TOKEN);
  }
  int code = http.GET();
  if (code == 200) {
    String body = http.getString();
    if (outBody && outCap > 1 && body.length() > 0) {
      size_t n = body.length();
      if (n >= outCap) n = outCap - 1;
      memcpy(outBody, body.c_str(), n);
      outBody[n] = 0;
      // If CF wrapped/chunk junk remains, keep from first '{' to last '}'.
      char* a = strchr(outBody, '{');
      char* b = strrchr(outBody, '}');
      if (a && b && b > a) {
        size_t m = (size_t)(b - a + 1);
        memmove(outBody, a, m);
        outBody[m] = 0;
      }
    }
  } else {
    Serial.printf("DevKit gate-cue HTTP %d\n", code);
  }
  http.end();
  cli.stop();
  return code;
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

'''

if "devkitFetchGateCue" not in text:
    marker = "void heartbeat(float g) {"
    idx = text.find(marker)
    if idx < 0:
        raise SystemExit("heartbeat not found")
    text = text[:idx] + helper + text[idx:]

# Replace HTTPS branch inside DevKit heartbeat
old_start = text.find("    // DevKit has NO PSRAM")
if old_start < 0:
    old_start = text.find("    // Tunnel / public hostname")
if old_start < 0:
    # find the if farmBackendIsHttps block in heartbeat
    old_start = text.find(
        '  if (farmBackendIsHttps() || sscanf(pUrl, "%d.%d.%d.%d", &ip0, &ip1, &ip2, &ip3) != 4) {'
    )
else:
    # rewind to the if line
    old_start = text.rfind(
        '  if (farmBackendIsHttps() || sscanf(pUrl, "%d.%d.%d.%d", &ip0, &ip1, &ip2, &ip3) != 4) {',
        0,
        old_start + 5,
    )

if old_start < 0:
    raise SystemExit("https if block not found")

else_lan = text.find("  } else {\n    snprintf(host, sizeof(host)", old_start)
if else_lan < 0:
    raise SystemExit("lan else not found")

new_block = """  if (farmBackendIsHttps() || sscanf(pUrl, "%d.%d.%d.%d", &ip0, &ip1, &ip2, &ip3) != 4) {
    // One HTTPClient GET — getString() reads Cloudflare JSON (fixes cue len=0).
    c = devkitFetchGateCue(hbBody, sizeof(hbBody));
    static unsigned long lastStatusPing = 0;
    if (millis() - lastStatusPing > 10000UL) {
      lastStatusPing = millis();
      (void)devkitPostStatus(payload);
    }
  } else {
"""

text = text[:old_start] + new_block + text[else_lan + len("  } else {\n") :]

text = text.replace("FW 2026-10-31d GATE-CUE1", "FW 2026-10-31e HTTPCLIENT")
text = text.replace("FW 2026-10-31c GATE-CUE", "FW 2026-10-31e HTTPCLIENT")

p.write_text(text, encoding="utf-8")
assert "devkitFetchGateCue" in text
assert "FW 2026-10-31e HTTPCLIENT" in text
print("ok")
