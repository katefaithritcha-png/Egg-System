from pathlib import Path

p = Path(r"c:\Egg System\Egg System\firmware\esp32_cam_egg_station\esp32_cam_egg_station.ino")
text = p.read_text(encoding="utf-8")

old_fn_start = text.find(
    "// HTTPS GET/POST that keeps the JSON body (DevKit GATE needs cleanEgg/eggSeen)."
)
old_fn_end = text.find("\nint postFrame() {", old_fn_start)
if old_fn_start < 0 or old_fn_end < 0:
    raise SystemExit(f"fn markers {old_fn_start} {old_fn_end}")

new_fn = r"""// HTTPS GET/POST that keeps the JSON body (DevKit GATE needs cleanEgg/eggSeen).
// Cloudflare often replies Transfer-Encoding: chunked with no Content-Length —
// the old reader left hbBody empty → GATE never saw cleanEgg.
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
  while (hostStart[hi] && hostStart[hi] != '/' && hostStart[hi] != ':' &&
         hi + 1 < sizeof(host)) {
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
    char err[96] = {0};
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
  if (hn > 0 && (size_t)hn < sizeof(hdr) &&
      gTunnelCli->write((const uint8_t*)hdr, (size_t)hn) == (size_t)hn) {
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
          } else if (strncasecmp(line, "Transfer-Encoding:", 18) == 0 &&
                     strcasestr(line, "chunked")) {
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

"""

text = text[:old_fn_start] + new_fn + text[old_fn_end:]

# Replace HTTPS HB block — match by unique lines
needle = '    // Tunnel / public hostname'
idx = text.find(needle)
if idx < 0:
    raise SystemExit("tunnel hostname comment not found")
else_idx = text.find("  } else {\n    snprintf(host, sizeof(host)", idx)
if else_idx < 0:
    raise SystemExit("else lan block not found")

# Find start of `if (farmBackendIsHttps()` just before comment
if_idx = text.rfind("  if (farmBackendIsHttps()", 0, idx)
if if_idx < 0:
    raise SystemExit("if https not found")

new_hb = """  if (farmBackendIsHttps() || sscanf(pUrl, "%d.%d.%d.%d", &ip0, &ip1, &ip2, &ip3) != 4) {
    // Tunnel / public hostname - TLS to egg-farm.eggsorting.site
    c = httpsExchangeCapture("POST", "/api/status",
                             (const uint8_t*)payload, (size_t)plen,
                             "application/json", hbBody, sizeof(hbBody));
    // ALWAYS pull gate-cue for GATE flags (POST body often empty/chunked on CF).
    {
      static char cueBody[512];
      cueBody[0] = 0;
      int gc = httpsExchangeCapture("GET", "/api/gate-cue",
                                    nullptr, 0, nullptr,
                                    cueBody, sizeof(cueBody));
      if (gc == 200 && cueBody[0]) {
        strncpy(hbBody, cueBody, sizeof(hbBody) - 1);
        hbBody[sizeof(hbBody) - 1] = 0;
        c = 200;
      } else if (c == 200 && !hbBody[0]) {
        c = -1;  // linked but no cue body - count as fail so we retry
      }
    }
  } else {
"""

text = text[:if_idx] + new_hb + text[else_idx + len("  } else {\n") :]

text = text.replace("FW 2026-10-31b GATE-TLS", "FW 2026-10-31c GATE-CUE")
text = text.replace("FW 2026-10-31a DEVKIT-TLS", "FW 2026-10-31c GATE-CUE")

# Stronger Clean log + body peek
old_log = '''    if (strstr(hbBody, "\\"cleanEgg\\":true") || strstr(hbBody, "\\"cameraResult\\":\\"Clean\\"")) {
      static unsigned long lastCleanLog = 0;
      if (millis() - lastCleanLog > 2000UL) {
        lastCleanLog = millis();
        Serial.println("HB body has Clean — moving GATE if not already LEFT");
      }
    }
    applyFarmGateFromBody(hbBody);'''

# flexible replace for log block
marker = 'HB body has Clean'
m = text.find(marker)
if m > 0:
    # insert peek before applyFarmGateFromBody nearby
    apply = text.find("applyFarmGateFromBody(hbBody);", m)
    if apply > 0 and "HB cue len=" not in text[m:apply]:
        insert = (
            '    Serial.printf("HB cue len=%u clean=%d weigh=%d eggSeen=%d\\n",\n'
            '                  (unsigned)strlen(hbBody),\n'
            '                  strstr(hbBody, "\\"cleanEgg\\":true") || strstr(hbBody, "\\"cleanEgg\\": true") ? 1 : 0,\n'
            '                  strstr(hbBody, "\\"weighArm\\":true") || strstr(hbBody, "\\"weighArm\\": true") ? 1 : 0,\n'
            '                  strstr(hbBody, "\\"eggSeen\\":true") || strstr(hbBody, "\\"eggSeen\\": true") ? 1 : 0);\n'
            "    "
        )
        # Only print every 2s to avoid spam
        insert = (
            "    {\n"
            "      static unsigned long lastCueLog = 0;\n"
            "      if (millis() - lastCueLog > 2000UL) {\n"
            "        lastCueLog = millis();\n"
            '        Serial.printf("HB cue len=%u clean=%d weigh=%d eggSeen=%d\\n",\n'
            "                      (unsigned)strlen(hbBody),\n"
            '                      (strstr(hbBody, "\\"cleanEgg\\":true") || strstr(hbBody, "\\"cleanEgg\\": true")) ? 1 : 0,\n'
            '                      (strstr(hbBody, "\\"weighArm\\":true") || strstr(hbBody, "\\"weighArm\\": true")) ? 1 : 0,\n'
            '                      (strstr(hbBody, "\\"eggSeen\\":true") || strstr(hbBody, "\\"eggSeen\\": true")) ? 1 : 0);\n'
            "      }\n"
            "    }\n"
            "    "
        )
        text = text[:apply] + insert + text[apply:]

p.write_text(text, encoding="utf-8")
assert "httpsTlsReadByte" in text
assert "ALWAYS pull gate-cue" in text
assert "FW 2026-10-31c GATE-CUE" in text
print("patched ok")
