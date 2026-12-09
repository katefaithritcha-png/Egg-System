#ifndef EGG_STATION_SECRETS_H
#define EGG_STATION_SECRETS_H

// Multi-WiFi auto-failover (primary + fallback).
const char* WIFI_SSID = "Wifi";
const char* WIFI_PASSWORD = "12345678";
const char* WIFI_SSID_2 = "FTTx_1FC5-2.4G-ext";
const char* WIFI_PASSWORD_2 = "C5C21FC5";

// LAN backend IP (when laptop and station share the same local subnet)
const char* FARM_BACKEND_URL = "http://192.168.11.212:8000";

// Cloudflare Tunnel (works seamlessly on ANY Wi-Fi network)
#define FARM_PUBLIC_URL "https://egg-farm.eggsorting.site"

// Device Auth token
const char* FARM_DEVICE_TOKEN = "eggcam-tunnel-2026";

#endif
