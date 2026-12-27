# Govee Protocol Reference

A comprehensive technical reference for Govee device communication protocols, compiled from official documentation, PCAP analysis of the Android app, and community reverse engineering efforts.

**Last Updated:** November 24, 2026 (second diagnostics pass, 2026-05 → 2026-11: §9.7 and §13; see the git history for per-section changes)
**Data Sources:**
- `docs/PCAPdroid_24_Jan_16_00_31.pcap` - Android app network capture
- `logs/PCAPdroid_09_Jan_19_27_26.pcap` - Reference capture
- Live AWS IoT MQTT capture sessions (January 2026)
- User-submitted API responses from GitHub issues (February–March 2026)
- Diagnostics downloads attached to GitHub issues and pull requests (March–November 2026; see §13)

---

## Table of Contents

1. [Protocol Overview](#1-protocol-overview)
2. [Official Platform API v2.0](#2-official-platform-api-v20)
3. [Curl Testing Reference](#3-curl-testing-reference)
4. [AWS IoT MQTT (Undocumented)](#4-aws-iot-mqtt-undocumented)
5. [Undocumented Internal API](#5-undocumented-internal-api-app2goveecom)
6. [LAN API (UDP)](#6-lan-api-udp)
7. [BLE Protocol](#7-ble-protocol)
8. [State Management](#8-state-management)
9. [Device Capabilities](#9-device-capabilities)
10. [Scene & DIY Modes](#10-scene--diy-modes)
11. [PCAP Analysis Details](#11-pcap-analysis-details)
12. [References](#12-references)
13. [Findings from Submitted Diagnostics](#13-findings-from-submitted-diagnostics-2026-03--2026-11)

Per-model capability lists, state readback and account-list data for every SKU seen in a diagnostics download live in [`device-catalog.md`](device-catalog.md).

---

## 1. Protocol Overview

Govee devices support multiple communication protocols, each with distinct characteristics:

| Protocol | Latency | Auth Method | Use Case | Rate Limits |
|----------|---------|-------------|----------|-------------|
| **Platform API v2** | 2-4s | API Key | Device control, state query | 10K/day |
| **AWS IoT MQTT** | ~50ms | Certificates | Real-time state push | None known |
| **Official MQTT** | ~100ms | API Key | Event notifications | None known |
| **LAN UDP** | <10ms | None | Local control | None |
| **BLE** | <50ms | Pairing | Direct control | None |

### Communication Flow (from PCAP)

```
┌─────────────────┐     HTTPS/443     ┌──────────────────┐
│   Govee App     │◄─────────────────►│  app2.govee.com  │
│   (Android)     │                    │  (Auth + API)    │
└────────┬────────┘                    └──────────────────┘
         │
         │  MQTT/8883 (TLS + Mutual Auth)
         ▼
┌─────────────────────────────────────────────────────────┐
│         AWS IoT Core (us-east-1)                        │
│   aqm3wd1qlc3dy-ats.iot.us-east-1.amazonaws.com        │
│                                                         │
│   Topic: GA/{account-uuid}                              │
│   - Device state push notifications                     │
│   - Bidirectional command/response                      │
└─────────────────────────────────────────────────────────┘
         │
         ▼
┌─────────────────┐     UDP 4001-4003  ┌──────────────────┐
│   Home Network  │◄─────────────────►│  Govee Devices   │
│                 │     (LAN API)      │                  │
└─────────────────┘                    └──────────────────┘
```

---

## 2. Official Platform API v2.0

### 2.1 Base Configuration

| Parameter | Value |
|-----------|-------|
| **Base URL** | `https://openapi.api.govee.com/router/api/v1` |
| **Auth Header** | `Govee-API-Key: {your-api-key}` |
| **Content-Type** | `application/json` |

### 2.2 Endpoints

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/user/devices` | GET | List all devices |
| `/device/state` | POST | Query device state |
| `/device/control` | POST | Send control command |
| `/device/scenes` | POST | Get dynamic scenes |
| `/device/diy-scenes` | POST | Get DIY scenes |

### 2.3 Request Format

All POST requests use this structure:

```json
{
  "requestId": "550e8400-e29b-41d4-a716-446655440000",
  "payload": {
    "sku": "H618E",
    "device": "8C:2E:9C:04:A0:03:82:D1",
    "capability": {
      "type": "devices.capabilities.TYPE",
      "instance": "INSTANCE_NAME",
      "value": "VALUE"
    }
  }
}
```

### 2.4 Response Format

```json
{
  "requestId": "550e8400-e29b-41d4-a716-446655440000",
  "code": 200,
  "msg": "success",
  "payload": {
    "sku": "H618E",
    "device": "8C:2E:9C:04:A0:03:82:D1",
    "capabilities": [
      {
        "type": "devices.capabilities.on_off",
        "instance": "powerSwitch",
        "state": { "value": 1 }
      },
      {
        "type": "devices.capabilities.range",
        "instance": "brightness",
        "state": { "value": 75 }
      },
      {
        "type": "devices.capabilities.color_setting",
        "instance": "colorRgb",
        "state": { "value": 16711680 }
      }
    ]
  }
}
```

### 2.5 Rate Limiting

**Limits:**
- 100 requests per minute per account (reported in the response headers)
- 10,000 requests per day per account (documented; Govee never returns a daily counter, so the integration counts requests locally against `GOVEE_DAILY_REQUEST_LIMIT` in `const.py`)

**Response Headers** (the per-minute window; read by `_update_rate_limits` in `api/client.py`):
```
X-RateLimit-Limit: 100           # Per-minute allowance (every submitted diagnostic shows 100)
X-RateLimit-Remaining: 95        # Per-minute remaining
X-RateLimit-Reset: 1704812400    # Per-minute reset; the client accepts an epoch or a seconds-to-wait value
```
No daily-remaining header has been observed. `API-RateLimit-*` headers have not been observed and are not read.

### 2.6 Control Examples

**Power On/Off:**
```json
{
  "type": "devices.capabilities.on_off",
  "instance": "powerSwitch",
  "value": 1
}
```

**Brightness (0-100):**
```json
{
  "type": "devices.capabilities.range",
  "instance": "brightness",
  "value": 75
}
```

**RGB Color (packed integer):**
```json
{
  "type": "devices.capabilities.color_setting",
  "instance": "colorRgb",
  "value": 16711680
}
```
*Note: RGB packed as `(R << 16) + (G << 8) + B`. 16711680 = RGB(255, 0, 0)*

**Color Temperature (Kelvin):**
```json
{
  "type": "devices.capabilities.color_setting",
  "instance": "colorTemperatureK",
  "value": 4500
}
```

**Segment Color (RGBIC devices):**
```json
{
  "type": "devices.capabilities.segment_color_setting",
  "instance": "segmentedColorRgb",
  "value": {
    "segment": [0, 1, 2, 3],
    "rgb": 255
  }
}
```

**Scene Activation:**
```json
{
  "type": "devices.capabilities.dynamic_scene",
  "instance": "lightScene",
  "value": {
    "id": 3853,
    "paramId": 4280
  }
}
```

### 2.7 Error Codes

| Code | Description |
|------|-------------|
| 200 | Success |
| 400 | Missing/invalid parameters. A message containing "not exist" means device not found (`GoveeDeviceNotFoundError`, expected for groups); an offline message raises `GoveeDeviceOfflineError` |
| 401 | Authentication failure |
| 404 | Not treated specially: a generic `GoveeApiError` like any other 4xx/5xx |
| 429 | Rate limit exceeded (`Retry-After` honoured) |
| 500 | Internal server error |

Not-found detection lives in `_handle_response` (`api/client.py`); it keys on HTTP 400 plus the message text, not on 404.

---

## 3. Curl Testing Reference

Validated API testing with real device responses (H601F floor lamps with 7 segments).

### 3.1 Environment Setup

```bash
# Store your API key
export GOVEE_API_KEY="your-api-key-here"

# Base URL
export GOVEE_API="https://openapi.api.govee.com/router/api/v1"
```

### 3.2 List Devices

```bash
curl -s -X GET "$GOVEE_API/user/devices" \
  -H "Govee-API-Key: $GOVEE_API_KEY" \
  -H "Content-Type: application/json" | jq .
```

**Real Response (H601F - 7-segment floor lamp):**
```json
{
  "code": 200,
  "message": "success",
  "data": [
    {
      "sku": "H601F",
      "device": "03:9C:DC:06:75:4B:10:7C",
      "deviceName": "Master F Left",
      "type": "devices.types.light",
      "capabilities": [
        {
          "type": "devices.capabilities.on_off",
          "instance": "powerSwitch",
          "parameters": {
            "dataType": "ENUM",
            "options": [
              {"name": "on", "value": 1},
              {"name": "off", "value": 0}
            ]
          }
        },
        {
          "type": "devices.capabilities.range",
          "instance": "brightness",
          "parameters": {
            "unit": "unit.percent",
            "dataType": "INTEGER",
            "range": {"min": 1, "max": 100, "precision": 1}
          }
        },
        {
          "type": "devices.capabilities.color_setting",
          "instance": "colorRgb",
          "parameters": {
            "dataType": "INTEGER",
            "range": {"min": 0, "max": 16777215, "precision": 1}
          }
        },
        {
          "type": "devices.capabilities.color_setting",
          "instance": "colorTemperatureK",
          "parameters": {
            "dataType": "INTEGER",
            "range": {"min": 2700, "max": 6500, "precision": 1}
          }
        },
        {
          "type": "devices.capabilities.segment_color_setting",
          "instance": "segmentedColorRgb",
          "parameters": {
            "dataType": "STRUCT",
            "fields": [
              {
                "fieldName": "segment",
                "size": {"min": 1, "max": 7},
                "dataType": "Array",
                "elementRange": {"min": 0, "max": 6},
                "elementType": "INTEGER",
                "required": true
              },
              {
                "fieldName": "rgb",
                "dataType": "INTEGER",
                "range": {"min": 0, "max": 16777215, "precision": 1},
                "required": true
              }
            ]
          }
        },
        {
          "type": "devices.capabilities.dynamic_scene",
          "instance": "lightScene",
          "parameters": {"dataType": "ENUM", "options": []}
        },
        {
          "type": "devices.capabilities.dynamic_scene",
          "instance": "diyScene",
          "parameters": {"dataType": "ENUM", "options": []}
        },
        {
          "type": "devices.capabilities.dynamic_scene",
          "instance": "snapshot",
          "parameters": {"dataType": "ENUM", "options": []}
        }
      ]
    }
  ]
}
```

### 3.3 Get Device State

```bash
curl -s -X POST "$GOVEE_API/device/state" \
  -H "Govee-API-Key: $GOVEE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "requestId": "state-001",
    "payload": {
      "sku": "H601F",
      "device": "03:9C:DC:06:75:4B:10:7C"
    }
  }' | jq .
```

**Real Response:**
```json
{
  "requestId": "state-001",
  "msg": "success",
  "code": 200,
  "payload": {
    "sku": "H601F",
    "device": "03:9C:DC:06:75:4B:10:7C",
    "capabilities": [
      {
        "type": "devices.capabilities.online",
        "instance": "online",
        "state": {"value": true}
      },
      {
        "type": "devices.capabilities.on_off",
        "instance": "powerSwitch",
        "state": {"value": 0}
      },
      {
        "type": "devices.capabilities.range",
        "instance": "brightness",
        "state": {"value": 20}
      },
      {
        "type": "devices.capabilities.color_setting",
        "instance": "colorRgb",
        "state": {"value": 0}
      },
      {
        "type": "devices.capabilities.color_setting",
        "instance": "colorTemperatureK",
        "state": {"value": 0}
      },
      {
        "type": "devices.capabilities.segment_color_setting",
        "instance": "segmentedColorRgb",
        "state": {"value": ""}
      },
      {
        "type": "devices.capabilities.dynamic_scene",
        "instance": "lightScene",
        "state": {"value": ""}
      }
    ]
  }
}
```

**Note:** Segment colors and active scenes return empty strings - this is a known API limitation.

### 3.4 Control Commands

**Power On:**
```bash
curl -s -X POST "$GOVEE_API/device/control" \
  -H "Govee-API-Key: $GOVEE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "requestId": "power-on-001",
    "payload": {
      "sku": "H601F",
      "device": "03:9C:DC:06:75:4B:10:7C",
      "capability": {
        "type": "devices.capabilities.on_off",
        "instance": "powerSwitch",
        "value": 1
      }
    }
  }' | jq .
```

**Response:**
```json
{
  "requestId": "power-on-001",
  "msg": "success",
  "code": 200,
  "capability": {
    "type": "devices.capabilities.on_off",
    "instance": "powerSwitch",
    "state": {"status": "success"},
    "value": 1
  }
}
```

**Set Brightness (50%):**
```bash
curl -s -X POST "$GOVEE_API/device/control" \
  -H "Govee-API-Key: $GOVEE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "requestId": "brightness-001",
    "payload": {
      "sku": "H601F",
      "device": "03:9C:DC:06:75:4B:10:7C",
      "capability": {
        "type": "devices.capabilities.range",
        "instance": "brightness",
        "value": 50
      }
    }
  }' | jq .
```

**Set RGB Color (Red = 16711680):**
```bash
curl -s -X POST "$GOVEE_API/device/control" \
  -H "Govee-API-Key: $GOVEE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "requestId": "color-001",
    "payload": {
      "sku": "H601F",
      "device": "03:9C:DC:06:75:4B:10:7C",
      "capability": {
        "type": "devices.capabilities.color_setting",
        "instance": "colorRgb",
        "value": 16711680
      }
    }
  }' | jq .
```

**Set Segment Colors (segments 0-2 = blue):**
```bash
curl -s -X POST "$GOVEE_API/device/control" \
  -H "Govee-API-Key: $GOVEE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "requestId": "segment-001",
    "payload": {
      "sku": "H601F",
      "device": "03:9C:DC:06:75:4B:10:7C",
      "capability": {
        "type": "devices.capabilities.segment_color_setting",
        "instance": "segmentedColorRgb",
        "value": {
          "segment": [0, 1, 2],
          "rgb": 255
        }
      }
    }
  }' | jq .
```

**Response:**
```json
{
  "requestId": "segment-001",
  "msg": "success",
  "code": 200,
  "capability": {
    "type": "devices.capabilities.segment_color_setting",
    "instance": "segmentedColorRgb",
    "state": {"status": "success"},
    "value": {"segment": [0, 1, 2], "rgb": 255}
  }
}
```

### 3.5 Get Dynamic Scenes

```bash
curl -s -X POST "$GOVEE_API/device/scenes" \
  -H "Govee-API-Key: $GOVEE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "requestId": "scenes-001",
    "payload": {
      "sku": "H601F",
      "device": "03:9C:DC:06:75:4B:10:7C"
    }
  }' | jq .
```

**Real Response (82 scenes for H601F):**
```json
{
  "requestId": "scenes-001",
  "msg": "success",
  "code": 200,
  "payload": {
    "sku": "H601F",
    "device": "03:9C:DC:06:75:4B:10:7C",
    "capabilities": [
      {
        "type": "devices.capabilities.dynamic_scene",
        "instance": "lightScene",
        "parameters": {
          "dataType": "ENUM",
          "options": [
            {"name": "Rainbow", "value": {"id": 17936, "paramId": 28098}},
            {"name": "Aurora", "value": {"id": 17937, "paramId": 28099}},
            {"name": "Glacier", "value": {"id": 17938, "paramId": 28100}},
            {"name": "Wave", "value": {"id": 17939, "paramId": 28101}},
            {"name": "Deep sea", "value": {"id": 17940, "paramId": 28102}},
            {"name": "Cherry blossoms", "value": {"id": 17941, "paramId": 28103}},
            {"name": "Firefly", "value": {"id": 17942, "paramId": 28104}},
            {"name": "Christmas", "value": {"id": 17961, "paramId": 28123}},
            {"name": "Halloween", "value": {"id": 17958, "paramId": 28120}},
            {"name": "Sunrise", "value": {"id": 17771, "paramId": 27933}},
            {"name": "Sunset", "value": {"id": 17772, "paramId": 27934}},
            {"name": "Sleep", "value": {"id": 17983, "paramId": 28145}},
            {"name": "Reading", "value": {"id": 17776, "paramId": 27938}},
            {"name": "Romantic", "value": {"id": 17998, "paramId": 28160}}
          ]
        }
      }
    ]
  }
}
```
*Note: Response truncated - actual response contains 82 scenes including nature, holidays, moods, activities, and space themes.*

### 3.6 Activate a Scene

```bash
curl -s -X POST "$GOVEE_API/device/control" \
  -H "Govee-API-Key: $GOVEE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "requestId": "scene-activate-001",
    "payload": {
      "sku": "H601F",
      "device": "03:9C:DC:06:75:4B:10:7C",
      "capability": {
        "type": "devices.capabilities.dynamic_scene",
        "instance": "lightScene",
        "value": {"id": 17937, "paramId": 28099}
      }
    }
  }' | jq .
```

### 3.7 Get DIY Scenes

```bash
curl -s -X POST "$GOVEE_API/device/diy-scenes" \
  -H "Govee-API-Key: $GOVEE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "requestId": "diy-scenes-001",
    "payload": {
      "sku": "H601F",
      "device": "03:9C:DC:06:75:4B:10:7C"
    }
  }' | jq .
```

**Real Response:**
```json
{
  "requestId": "diy-scenes-001",
  "msg": "success",
  "code": 200,
  "payload": {
    "sku": "H601F",
    "device": "03:9C:DC:06:75:4B:10:7C",
    "capabilities": [
      {
        "type": "devices.capabilities.dynamic_scene",
        "instance": "diyScene",
        "parameters": {
          "dataType": "ENUM",
          "options": [
            {"name": "tj diy", "value": 21104832}
          ]
        }
      }
    ]
  }
}
```

### 3.8 RGB Color Values Reference

| Color | RGB | Packed Integer |
|-------|-----|----------------|
| Red | (255, 0, 0) | 16711680 |
| Green | (0, 255, 0) | 65280 |
| Blue | (0, 0, 255) | 255 |
| White | (255, 255, 255) | 16777215 |
| Yellow | (255, 255, 0) | 16776960 |
| Cyan | (0, 255, 255) | 65535 |
| Magenta | (255, 0, 255) | 16711935 |
| Orange | (255, 165, 0) | 16753920 |
| Purple | (128, 0, 128) | 8388736 |
| Pink | (255, 192, 203) | 16761035 |

**Python conversion:**
```python
def rgb_to_int(r, g, b):
    return (r << 16) + (g << 8) + b

def int_to_rgb(color_int):
    r = (color_int >> 16) & 0xFF
    g = (color_int >> 8) & 0xFF
    b = color_int & 0xFF
    return (r, g, b)
```

### 3.9 Device Type Notes

**H601F (Floor Lamp):**
- 7 addressable segments (0-6)
- Color temp range: 2700K - 6500K
- Brightness: 1-100%
- 82 dynamic scenes available
- Supports DIY scenes and snapshots

**SameModeGroup:**
- Virtual device for group control
- Only supports powerSwitch capability
- Cannot query state (no response)

---

## 4. AWS IoT MQTT (Undocumented)

This protocol provides real-time device state updates and is used by the Govee mobile app for instant synchronization.

### 3.1 Connection Details

| Parameter | Value |
|-----------|-------|
| **Endpoint** | `aqm3wd1qlc3dy-ats.iot.us-east-1.amazonaws.com` |
| **Port** | 8883 (MQTT over TLS) |
| **Authentication** | Mutual TLS with client certificates |
| **Keepalive** | 60 seconds (`AWS_IOT_KEEPALIVE` in `api/mqtt.py`) |

*Endpoint confirmed via PCAP analysis. Multiple IPs observed (load-balanced):*
*98.88.204.61, 35.169.219.171, 13.223.152.107, 3.231.7.138*

### 3.2 Authentication Flow

```
┌──────────────────────────────────────────────────────────────────┐
│  1. Login to app2.govee.com                                       │
│     POST /account/rest/account/v2/login                          │
│     Body: { email, password, client, clientType }                │
│     Returns: { token, accountId, topic }                         │
├──────────────────────────────────────────────────────────────────┤
│  2. Get IoT Credentials                                          │
│     GET /app/v1/account/iot/key                                  │
│     Header: Authorization: Bearer {token}                        │
│     Returns: { data: { endpoint, p12, p12Pass } } or PEM format  │
├──────────────────────────────────────────────────────────────────┤
│  3. Extract Certificates                                         │
│     Parse P12/PFX container (base64 decoded)                     │
│     Extract: client_cert.pem, client_key.pem                     │
│     Trust Amazon Root CA 1-4 for server verification             │
├──────────────────────────────────────────────────────────────────┤
│  4. Connect to AWS IoT                                           │
│     Client ID: AP/{accountId}/{uuid}                             │
│     Subscribe: GA/{account-topic-from-login}                     │
└──────────────────────────────────────────────────────────────────┘
```

### 3.3 Client ID Format

```
AP/{accountId}/{clientId}
```
- `accountId`: Numeric account ID from login response (as string)
- `clientId`: 32-character hex string, derived client-side as `uuid5(NAMESPACE_DNS, "hacs-govee:" + lowercased email).hex` (`_derive_client_id` in `api/auth.py`), so every login for one account reuses it

### 3.4 Topic Structure

Two topic types are used:

| Prefix | Purpose | Example |
|--------|---------|---------|
| `GA/` | Account topic (receive state updates) | `GA/6e325aac784478097fe4a9c0fb4da9b3` |
| `GD/` | Device topic (send commands) | `GD/3c863a6df68bbbfb346997c964c84289` |

- Subscribe to `GA/` topic to receive state updates for all devices
- Publish commands to device-specific `GD/` topic
- Device topics come from `/device/rest/devices/v1/list`, merged with the BFF account list (`api/auth.py`); gateway routes for gateway-bridged devices come only from the BFF list (#135)

### 3.5 Message Formats

**Incoming State Update (Full Response):**

*Validated via live MQTT capture (January 2026):*

```json
{
  "proType": 2,
  "sku": "H601F",
  "device": "03:9C:DC:06:75:4B:10:7C",
  "softVersion": "1.00.24",
  "wifiSoftVersion": "1.00.24",
  "wifiHardVersion": "4.01.01",
  "cmd": "status",
  "type": 0,
  "transaction": "v_1769290509067",
  "pactType": 1,
  "pactCode": 2,
  "state": {
    "onOff": 1,
    "mode": 21,
    "brightness": 3,
    "color": { "r": 131, "g": 56, "b": 236 },
    "colorTemInKelvin": 0,
    "sta": { "stc": "7_3_61_3503820" },
    "result": 1
  },
  "op": {
    "command": [
      "qgUVAAAAAAAAAAAAAAAAAAAAALo=",
      "qqUBMoM47BSDOOwUgzjsFIM47Cg="
    ]
  }
}
```

**Response Fields:**

| Field | Description |
|-------|-------------|
| `proType` | Protocol type (2 = standard) |
| `sku` | Device model |
| `device` | Device MAC address |
| `softVersion` | Firmware version |
| `cmd` | Echo of command sent |
| `transaction` | Echo of transaction ID |
| `pactType`, `pactCode` | Protocol/packet codes |
| `state` | Current device state |
| `op.command` | BLE packet sequence (base64) |

**State Object Fields:**

| Field | Description |
|-------|-------------|
| `onOff` | Power state (0=off, 1=on) |
| `mode` | Current mode number |
| `brightness` | Brightness (1-100) |
| `color` | RGB color object |
| `colorTemInKelvin` | Color temperature |
| `sta.stc` | Status code string |
| `result` | Command result (1=success) |
| `triSta` | **Presence sensors (H5127)**: `1` = present, `0` = absent — see below |

**Sensor `state` fields (non-light devices).** Some sensor SKUs push their reading inside the same `cmd: "status"` envelope, in fields the generic light parser ignores. The **H5127 mmWave presence sensor** pushes presence over MQTT — the Developer `/device/state` poll only returns `online` for it — as:

```json
{
  "sku": "H5127",
  "device": "[MAC]",
  "cmd": "status",
  "state": { "triSta": 1, "sta": { "stc": "19_0_35_150940" }, "result": 1 },
  "op": { "command": ["..."] }
}
```

`state.triSta` (`1` present / `0` absent) maps to the Occupancy `binary_sensor` (device_class `occupancy`). Confirmed against the Govee app journal in issue #124 (fixed v2026.6.25). Most thermometers/CO2/AQI monitors (e.g. H5140) do **not** push their reading in this `status` envelope — it carries only `onOff` + a `sta` block — so those values come from the REST poll (or the BFF list). Exceptions decoded from AWS IoT `op.command` frames: the H5106 (temperature, humidity, PM2.5; #200), the H5310 gateway thermometer (`ee34` frame) and the dehumidifiers in `FRAME_CLIMATE_DEHUMIDIFIER_SKUS`.

**op.command BLE Packets:**

The `op.command` array contains base64-encoded BLE packets representing device state. These use `0xAA` prefix (status packets) rather than `0x33` (command packets):

| Packet Prefix | Purpose |
|---------------|---------|
| `0xAA 0x04` | Brightness (`models/state.py`, `api/ble_status.py`) |
| `0xAA 0x05` | Mode (colour/scene/music sub-mode) |
| `0xAA 0x07` | Sleep timer (hours, minutes) |
| `0xAA 0x13` | Current color RGB |
| `0xAA 0x23` | Segment configuration |
| `0xAA 0xA5` | Segment colors (4 RGB values per packet) |

**Outbound Commands:**

*Status Request:*
```json
{
  "msg": {
    "cmd": "status",
    "cmdVersion": 2,
    "transaction": "v_1704812400000",
    "type": 0
  }
}
```

*Power Control:*
```json
{
  "msg": {
    "cmd": "turn",
    "data": { "val": 1 },
    "cmdVersion": 0,
    "transaction": "v_1704812400000",
    "type": 1
  }
}
```

*Brightness Control:*
```json
{
  "msg": {
    "cmd": "brightness",
    "data": { "val": 75 },
    "cmdVersion": 0,
    "transaction": "v_1704812400000",
    "type": 1
  }
}
```

*Color Control:*
```json
{
  "msg": {
    "cmd": "colorwc",
    "data": {
      "color": { "r": 255, "g": 0, "b": 128 },
      "colorTemInKelvin": 0
    },
    "cmdVersion": 0,
    "transaction": "v_1704812400000",
    "type": 1
  }
}
```

*BLE Passthrough (ptReal):*
```json
{
  "msg": {
    "cmd": "ptReal",
    "data": {
      "command": ["MwUEzycAAAAAAAAAAAAAAAAAANo="],
      "device": "<device id>",
      "sku": "H601F"
    },
    "cmdVersion": 0,
    "transaction": "v_1704812400000",
    "type": 1
  }
}
```

### 3.6 Command Envelope Details

All MQTT commands follow this envelope:
```json
{
  "msg": {
    "cmd": "<command_name>",
    "data": { ... },
    "cmdVersion": <0|1|2>,
    "transaction": "v_{epoch_ms}",
    "type": <0|1>
  }
}
```

| Field | Values | Meaning |
|-------|--------|---------|
| `type` | 0 | Query/status request |
| `type` | 1 | Control command |
| `cmdVersion` | 0 | Standard (wez/govee2mqtt uses this) |
| `cmdVersion` | 1 | Alternate (TheOneOgre/govee-cloud, some device models) |
| `cmdVersion` | 2 | Status request default |
| `transaction` | `v_{epoch_ms}` | `v_` plus the epoch time in milliseconds (`api/mqtt.py`) |

### 3.7 Command Variants and Fallbacks

**Color commands**: Two variants exist:
- `colorwc` (preferred): `{"color": {"r":N,"g":N,"b":N}, "colorTemInKelvin": N}` — combines RGB and CT
- `color` (legacy): `{"r":N,"g":N,"b":N}` — RGB only, `cmdVersion: 1`

Some devices only respond to `color`, not `colorwc`. The govee-cloud implementation tries `colorwc` first, watches for a state update confirmation on the GA/ topic within 5 seconds, then falls back to legacy `color` if no confirmation.

**Color temperature**: Similarly `colorwc` with `colorTemInKelvin > 0` vs legacy `colorTem` (percentage-based 0-100) (community-reported; not confirmed in submitted diagnostics). The integration sends colour temperature as `colorwc` over LAN (`api/lan_control.py`). Over AWS IoT, `command_to_mqtt` (`api/mqtt_control.py`) maps it only for `LOCAL_COLOR_TEMP_SKUS` (H80A1, whose Platform API listing omits `colorTemperatureK`; 2700-6500 K); other SKUs send it over REST.

### 3.8 Device-Specific Quirks

| Device | Quirk |
|--------|-------|
| H5080, H5083 | Outgoing `turn` uses `17` (on) / `16` (off) instead of `1` / `0` (`POWER_QUIRK_SKUS` in `api/mqtt_control.py`); for the same reason the integration never sends them a LAN power command. Whether their pushes report 16/17 is unconfirmed |
| H6121 | Needs `cmdVersion: 1` for status requests (community-reported; not confirmed in submitted diagnostics). The integration does not special-case it: status queries always go out with `cmdVersion: 2` |
| Some older devices | Only respond to `color` cmd, not `colorwc` |

### 3.9 State Update op Fields

The `op` object in state updates contains base64-encoded BLE packets for device-specific data:

| Field | Purpose |
|-------|---------|
| `command` | General BLE command/status responses |
| `modeValue` | Current mode setting (e.g., scene, music mode) |
| `sleepValue` | Sleep timer data |
| `wakeupValue` | Wake-up timer data |
| `timerValue` | Timer schedule data |

### 3.10 Important: Do Not Subscribe to Device Topics

Subscribing to individual device topics (`GD/...`) causes the AWS IoT server to close the connection. Only subscribe to the account topic (`GA/...`). All state updates for all devices arrive on the account topic.

### 3.11 PCAP Traffic Analysis

From PCAP analysis (January 2026 captures):

| Metric | Jan 24 Capture | Jan 9 Capture |
|--------|----------------|---------------|
| Session Duration | 679 seconds | 296 seconds |
| Total Packets | 761 | 253 |
| Data Transferred | 200,786 bytes | 64,307 bytes |
| Outbound Packets | 377 | 61 |
| Inbound Packets | 384 | 78 |
| Avg Packet Size (Out) | 300 bytes | 205 bytes |
| Avg Packet Size (In) | 573 bytes | 700-2000 bytes |

**Timing Patterns:**
- State updates: <1 second round-trip
- Average message gap: ~4-5 seconds during activity
- Max idle period: 151 seconds (connection maintained)
- Multiple AWS IoT IPs used (load balancing)

---

## 5. Undocumented Internal API (app2.govee.com)

Used by the Govee mobile app for extended functionality not available in the public API.

### 4.1 Base Configuration

| Parameter | Value |
|-----------|-------|
| **Base URL** | `https://app2.govee.com` |
| **User-Agent** | `GoveeHome/7.4.10 (com.ihoment.GoVeeSensor; build:2; iOS 18.4.0) Alamofire/5.10.2` |

### 4.2 Authentication

**Login Request:**
```http
POST /account/rest/account/v2/login
Content-Type: application/json
appVersion: 7.4.10
clientId: {client_id}
clientType: 1
iotVersion: 0
timestamp: {epoch_ms}
User-Agent: GoveeHome/7.4.10 (com.ihoment.GoVeeSensor; build:2; iOS 18.4.0) Alamofire/5.10.2

{
  "email": "user@example.com",
  "password": "password123",
  "client": "550e8400e29b41d4a716446655440000",
  "clientType": "1"
}
```

`client_id` is 32-char hex derived from the email (uuid5, see §3.3), not a fresh random UUID: Govee caches the (email, client id) pair and hardened accounts reject a new one.

> **Note:** The v1 endpoint (`/account/rest/account/v1/login`) is deprecated. Always use v2.

### Two-Factor Authentication (2FA)

Since March 2026, Govee requires email verification for some account logins. The login
endpoint returns JSON `{"status": 454}` (HTTP 200) when a verification code is required.

**Step 1 — Login returns 454 (2FA required):**
```json
{"status": 454, "message": ""}
```

**Step 2 — Request verification code:**
```http
POST /account/rest/account/v1/verification
Content-Type: application/json
appVersion: 7.4.10
clientId: {same-client-id-as-login}
clientType: 1
iotVersion: 0
timestamp: {epoch_ms}
User-Agent: GoveeHome/7.4.10 (com.ihoment.GoVeeSensor; build:2; iOS 18.4.0) Alamofire/5.10.2

{
  "type": 8,
  "email": "user@example.com"
}
```

Govee sends a 4-digit code to the user's email. Code expires in ~15 minutes.

**Step 3 — Retry login with code:**
```http
POST /account/rest/account/v2/login

{
  "email": "user@example.com",
  "password": "password123",
  "client": "550e8400e29b41d4a716446655440000",
  "clientType": "1",
  "code": "1234"
}
```

On success, returns the normal login response. On invalid/expired code, returns `{"status": 454}` again.

> **Important:** The `clientId` header and `client` payload field must be the same id across
> the initial login, verification request, and retry-with-code.

**Login Response:**
```json
{
  "status": 200,
  "message": "Login successful",
  "client": {
    "A": "encrypted_value",
    "B": "encrypted_value",
    "accountId": 12345678,
    "client": "550e8400e29b41d4a716446655440000",
    "token": "eyJhbGciOiJIUzI1NiIs...",
    "tokenExpireCycle": 604800,
    "topic": "GA/a1b2c3d4-e5f6-7890-abcd-ef1234567890"
  }
}
```

**Authenticated Request Headers:**

Two header sets are in use (`api/auth.py`):

*Full set* — login, verification, IoT key (`/app/v1/account/iot/key`) and the legacy device list (`_build_govee_headers`, plus `Authorization` where a token exists):
```http
Authorization: Bearer {token}
appVersion: 7.4.10
clientId: {client_id from login}
clientType: 1
iotVersion: 0
timestamp: 1704812400000
User-Agent: GoveeHome/7.4.10 (com.ihoment.GoVeeSensor; build:2; iOS 18.4.0) Alamofire/5.10.2
```

*Minimal set* — every BFF read (`/bff-app/v1/device/list` and the leak/water-detector reads):
```http
Authorization: Bearer {token}
appVersion: 7.4.10
clientType: 1
iotVersion: 0
```
BFF calls deliberately omit `clientId`, `timestamp` and `User-Agent`: the polling client is created fresh and never logged in, and a token presented with a `clientId` other than the one it was issued to is rejected. The BFF accepts the token without one.

**IoT key response** (`GET /app/v1/account/iot/key`): the integration unwraps the `data` field, prefers PEM (`certificatePem` + `privateKey`) and falls back to the base64 `p12` container, reading its password from `p12Pass` first and `p12_pass` second. `endpoint` defaults to `aqm3wd1qlc3dy-ats.iot.us-east-1.amazonaws.com` when absent.

### 4.3 Key Endpoints

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/account/rest/account/v2/login` | POST | User login |
| `/account/rest/v1/first/refresh-tokens` | POST | Refresh auth tokens |
| `/app/v1/account/iot/key` | GET | Get AWS IoT credentials |
| `/device/rest/devices/v1/list` | POST | List devices with full details |
| `/device/rest/devices/v1/control` | POST | Control devices |
| `/appsku/v1/light-effect-libraries` | GET | Get scene catalog |
| `/appsku/v2/devices/scenes/attributes` | GET | Get scene attributes |
| `/appsku/v1/diys/groups-diys` | GET | Get DIY scenes |
| `/bff-app/v1/exec-plat/home` | GET | Get One-Click/Tap-to-Run |
| `/bff-app/v1/device/list` | GET | **Account device list (BFF)** — richest per-device state; see §4.3b |

### 4.3b Account Device List (BFF) — `deviceExt` scalar catalog

`GET https://app2.govee.com/bff-app/v1/device/list` (constant `GOVEE_BFF_DEVICE_LIST_URL`, minimal header set, no body) returns the account's full device list with a `deviceExt` block per device. This is the **only** source for several values the Developer (API-key) API never exposes, so it requires **email/password** login, not just an API key. `deviceExt` and each of its sub-objects arrive either as JSON **text** or as objects; the integration accepts both (`_as_dict` in `api/auth.py`, anything else becomes `{}`). The `_json_str` label seen in diagnostics is added by the integration's shape skeleton to mark a field that was JSON text; it is not in Govee's payload.

```
data.devices[].deviceExt
  ├── deviceSettings   → static/config scalars (battery, thresholds, gatewayInfo, topic)
  ├── lastDeviceData   → last cached reading (online, tem/hum, or logType/logTime)
  └── extResources     → skuUrl, ic
```

**`deviceSettings` scalars observed** (the integration reads `battery`, `fahOpen`, `gatewayId`/`gatewayInfo`, `sno` and `topic`):

| Field | Type | Meaning / use |
|-------|------|---------------|
| `battery` | int % | Battery level for battery-powered sensors (thermo-hygrometers, leak sensors, buttons, motion). **Only present here, never in the Developer API.** |
| `wifiLevel` | int | WiFi signal bars (0–4). Not read by the integration |
| `waterFull` | int | The app's "Full Bucket Alert" notification **setting**, not tank state (#118). Collected into the BFF readings but unused. Tank-full comes from the OpenAPI `waterFullEvent` push (§13.7), and on the H7150 also from the AWS IoT `aa 17` frame (§8.5, H7150 bucket switch) |
| `fahOpen` | bool | The account's °F display preference. BFF `tem` is always °C (#134), but the Developer API mirrors this preference (#157), so in `auto` unit mode it decides whether a Developer-API reading is converted (see §8.5 H5103/H5107/H5109) |
| `temCali` / `humCali` | int | Calibration offsets |
| `temMin`/`temMax`, `humMin`/`humMax`, `pm25Min`/`pm25Max`, `co2Min`/`co2Max` | int | Warning thresholds (centi-scaled where applicable) |
| `comfortTemMin`/`Max`, `comfortHumMin`/`Max` | int | Comfort range |
| `gatewayId`, `gatewayInfo{sku,versions,...}` | — | Present on gateway-bridged sub-sensors (hub = H5044 etc.) |
| `sno` | int | Sensor slot on the hub — keys the `(hub, slot) → sensor` map |
| `matterId` | string | 16 characters. On many Wi-Fi devices (175 of 413 records), usually without the two fields below, so it does not show that a device supports Matter. Not read by the integration |
| `manualCode` | string | **Credential.** The Matter manual pairing code (11 digits), which commissions the device. Seen on H6022, H612F, H7086, H70C5, H7105, H7124, H7126, H7129 and H8022 |
| `discriminator` | int | The device's 12-bit Matter discriminator, always sent together with `manualCode`. Its top 4 bits matched the ones encoded in the code on all 39 records checked, which confirms the code is the standard Matter format |
| `secretCode` | string | **Credential-like.** Sent for most Wi-Fi devices; purpose not established. Not read by the integration |

**`lastDeviceData` shapes (varies by device class):**

- **Thermo-hygrometer** (e.g. H5110, H5310): `{online, tem, hum, lastTime, avgDayTem, avgDayHum}` — `tem`/`hum` are the last cached reading (scale is centi/tenths and **varies by gateway firmware**, see #102).
- **Accessory event devices**: `{online, bind, logType, logTime}` — a "last event" pointer, **not** a live state. H5126 button: `logType 7` = button 1, `8` = button 2. H5129 motion: `logType 1` = last motion.
- **Appliances / most others**: `{online}` only.

**Quirks (confirmed 2026-06):**

- **Phantom battery on mains-powered devices.** Mains devices (e.g. **H5106** air-quality monitor, H7152) report a constant `battery: 100` in `deviceSettings`. The integration suppresses battery for these (by device_type **and** by SKU allow-list, since some mains SKUs aren't a mains device_type) — see #114/#125.
- **Battery flicker.** The account list refreshes on Govee's own cadence and can momentarily omit `battery`, so the value is preserved (last-known) across cloud polls rather than flipping to `unknown` (#125).
- **The account list carries pairing credentials.** Never log or attach a raw `deviceSettings`. The diagnostics download masks the Matter fields, `secretCode`, names, addresses and topics by key name (`_BFF_PII_KEY_SUBSTRINGS` in `api/auth.py`); a new identifying key has to be added there.
- **No live sensor readings.** The BFF does **not** carry current temp/humidity for dehumidifiers (H7150/H7152) or a real PM2.5 for the H5106 (#114, #118). Those arrive in AWS IoT push frames instead (H7152/H7151 `aa 10 81`, #283; H7150 `aa 10 01`; H5106, #200).
- Full field catalog and per-SKU examples: `docs/_research/2026-06-30_30day-issue-sweep.md`.

### 4.4 Scene Library Request

```http
GET /appsku/v1/light-effect-libraries?sku=H6072
AppVersion: 7.3.30
```

**Response:**
```json
{
  "data": {
    "categories": [
      {
        "categoryId": 1,
        "categoryName": "Dynamic",
        "scenes": [
          {
            "sceneId": 130,
            "sceneName": "Forest",
            "sceneCode": 10191,
            "sceneType": 1,
            "lightEffects": [
              {
                "scenceParamId": 123,
                "scenceParam": "base64-encoded-animation-data"
              }
            ]
          }
        ]
      },
      {
        "categoryId": 2,
        "categoryName": "Cozy",
        "scenes": [...]
      }
    ]
  }
}
```

### 4.5 Rate Limits

- Login: 30 attempts per 24 hours
- API calls: Undocumented, but appears generous

---

## 6. LAN API (UDP)

Local network control without cloud dependency. Must be enabled in Govee app device settings.

### 5.1 Network Configuration

| Parameter | Value |
|-----------|-------|
| **Multicast Address** | `239.255.255.250` |
| **Discovery Port** | 4001 (device listens) |
| **Response Port** | 4002 (client listens) — scan replies and unsolicited status pushes. `devStatus`/control replies are unicast back to the sender's source port instead, so the integration sends those from its own ephemeral socket (`api/lan_client.py`), not from the shared :4002 socket |
| **Command Port** | 4003 (device listens) |
| **Protocol** | UDP |

### 5.2 Device Discovery

**Scan Request (to 239.255.255.250:4001):**
```json
{
  "msg": {
    "cmd": "scan",
    "data": {
      "account_topic": "reserve"
    }
  }
}
```

**Scan Response (device → multicast `239.255.255.250:4002`):**

> ⚠️ The device sends its reply as **multicast** to the group on port 4002, NOT
> as a unicast back to the requester. The listening socket **must join the
> `239.255.255.250` group** (`IP_ADD_MEMBERSHIP`) or the kernel drops every
> reply — binding port 4002 alone yields zero devices (issue #57). On a
> multi-homed host, join (and emit the scan) on each enabled interface. In a
> Docker bridge container, the multicast never crosses the namespace, so host
> networking is required.

> 🆕 **Broadcast fallback (newer devices).** Some newer models (e.g. H707B)
> silently ignore the multicast scan but DO answer a scan sent to the subnet's
> directed-broadcast address (`x.x.x.255:4001`) — reported on issue #57. The
> integration now derives each enabled adapter's broadcast address from Home
> Assistant's network adapter list (`async_get_lan_broadcast_addresses`) and
> emits the scan there **in addition to** the multicast, so these devices are
> discovered without any manual configuration. Cross-VLAN devices the broadcast
> can't reach still need an explicit address in the **LAN device addresses**
> option. The periodic rescan (every `LAN_RESCAN_INTERVAL` = 300 s) re-emits the
> broadcast scan, which also re-primes devices whose firmware requires a recent
> scan before accepting local control on `:4003`.

```json
{
  "msg": {
    "cmd": "scan",
    "data": {
      "ip": "192.168.1.23",
      "device": "1F:80:C5:32:32:36:72:4E",
      "sku": "H618E",
      "bleVersionHard": "3.01.01",
      "bleVersionSoft": "1.03.01",
      "wifiVersionHard": "1.00.10",
      "wifiVersionSoft": "1.02.03"
    }
  }
}
```

### 5.3 Control Commands (to device-ip:4003)

**Power Control:**
```json
{"msg": {"cmd": "turn", "data": {"value": 1}}}
```

**Brightness:**
```json
{"msg": {"cmd": "brightness", "data": {"value": 75}}}
```

**Color/Temperature:**
```json
{
  "msg": {
    "cmd": "colorwc",
    "data": {
      "color": {"r": 255, "g": 0, "b": 128},
      "colorTemInKelvin": 0
    }
  }
}
```

**Status Query:**
```json
{"msg": {"cmd": "devStatus", "data": {}}}
```

**Status Response:**
```json
{
  "msg": {
    "cmd": "devStatus",
    "data": {
      "onOff": 1,
      "brightness": 100,
      "color": {"r": 255, "g": 0, "b": 0},
      "colorTemInKelvin": 0
    }
  }
}
```

> **Readable vs writable over LAN.** Per the reference libraries
> (`Galorhallen/govee-local-api` + `wez/govee2mqtt`), `devStatus` returns only
> four runtime fields — `onOff`, `brightness` (0–100), `color {r,g,b}`
> (whole-device), `colorTemInKelvin` — and `turn`/`brightness`/`colorwc`/`ptReal`
> are write-only (no response body). **But those libraries only parse what they
> need — they are not ground truth.** The `lan_discovery` diagnostics block runs
> a *reality probe*: it fires a read-only query battery (`devStatus` + the
> never-used-by-libs `status` cmd + a unicast `scan`) at each discovered device
> and captures **every** datagram it emits, completely unfiltered (whole payload,
> any cmd, any field). The goal is to measure on real hardware what the firmware
> actually exposes — e.g. whether the `status` reply's `pt` BLE-passthrough hex
> carries segment/scene/sensor state that the 4-field `devStatus` omits — rather
> than inherit another integration's parser. No write/control verb is ever sent.
> Captured addresses are value-scrubbed (MAC→hash, IPv4→`REDACTED_IP`) on top of
> key-name redaction, since the capture keeps unknown keys (issue #57).

### 5.4 BLE Passthrough (ptReal)

Send BLE commands through WiFi for devices supporting it:

```json
{
  "msg": {
    "cmd": "ptReal",
    "data": {
      "command": ["MwUEzycAAAAAAAAAAAAAAAAAANo="]
    }
  }
}
```

### 5.5 Supported Devices

Devices with confirmed LAN API support:
- H619Z, H6072, H619C, H7060, H619B
- H6066, H619D, H619E, H61A1, H61A3
- H61A2, H618A, H619A, H61A0, H6110
- H6117, H6159, H6163, H6141, H6052
- H6144, H615A, H6056, H6143, H6076
- H6062, H6061, and more

### 5.6 Python Implementation

```python
import socket
import json

MULTICAST_GROUP = '239.255.255.250'
DISCOVERY_PORT = 4001
COMMAND_PORT = 4003

def discover_devices(timeout=5):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.settimeout(timeout)

    # Bind to the response port
    sock.bind(('', 4002))

    # REQUIRED: join the multicast group, else the kernel drops the replies
    # (devices answer via multicast to 239.255.255.250:4002, not unicast).
    # On a multi-homed host, join on each interface IP instead of INADDR_ANY.
    mreq = socket.inet_aton(MULTICAST_GROUP) + socket.inet_aton('0.0.0.0')
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)

    message = json.dumps({
        "msg": {"cmd": "scan", "data": {"account_topic": "reserve"}}
    }).encode()

    sock.sendto(message, (MULTICAST_GROUP, DISCOVERY_PORT))

    devices = []
    while True:
        try:
            data, addr = sock.recvfrom(1024)
            devices.append(json.loads(data.decode()))
        except socket.timeout:
            break

    sock.close()
    return devices

def send_command(device_ip, cmd, data):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    message = json.dumps({"msg": {"cmd": cmd, "data": data}}).encode()
    sock.sendto(message, (device_ip, COMMAND_PORT))
    sock.close()

# Example usage
devices = discover_devices()
for d in devices:
    ip = d['msg']['data']['ip']
    send_command(ip, "turn", {"value": 1})  # Turn on
    send_command(ip, "brightness", {"value": 50})  # 50% brightness
```

---

## 7. BLE Protocol

Direct Bluetooth Low Energy control for devices without WiFi or for local-only operation.

### 6.1 Service Configuration

| Parameter | Value |
|-----------|-------|
| **Service UUID** | `00010203-0405-0607-0809-0a0b0c0d1910` |
| **Write Characteristic** | `00010203-0405-0607-0809-0a0b0c0d2b11` (`WRITE_CHARACTERISTIC_UUID`) |
| **Notify Characteristic** | `00010203-0405-0607-0809-0a0b0c0d2b10` (`READ_CHARACTERISTIC_UUID`) |
| **Version Characteristic** | `00010203-0405-0607-0809-0a0b0c0d2b12` — reports the protocol version; v2 means an encrypted session is required (`api/ble_crypto.py`) |
| **H6104 UART** | `0000ffe1-0000-1000-8000-00805f9b34fb` — plaintext write **and** notify on one characteristic (`LEGACY_UART_CHARACTERISTIC_UUID`); on the H6104 `2b12` belongs to the OTA service, not encryption |

Constants in `api/ble.py`. Earlier community notes put the write characteristic on `2b10` for the H615B (community-reported; not confirmed in submitted diagnostics); the integration always writes `2b11` and listens on `2b10`.

> **Encryption:** Newer devices (protocol version 2 on the `2b12` characteristic) silently drop plaintext frames. They accept the same 20-byte frames wrapped in AES-GCM after a session handshake (`api/ble_crypto.py`, confirmed on the H1270). The integration negotiates that session on connect when the version characteristic says so; older devices take plaintext frames with no authentication.

### 6.2 Packet Structure

All command frames are **20 bytes** with XOR checksum (before any AES-GCM wrapping on encrypted devices):

```
┌──────────┬─────────┬──────────┬──────────────────┬──────────┐
│ ID (1B)  │ Cmd(1B) │ Mode(1B) │ Data (16B)       │ XOR (1B) │
└──────────┴─────────┴──────────┴──────────────────┴──────────┘
```

### 6.3 Identifier Bytes

| Byte | Purpose |
|------|---------|
| `0x33` | Standard command (outbound) |
| `0xAA` | Status/state data (in MQTT responses); also the read request on the H6104 UART |
| `0x3A` | `multiSync` twin of a `0x33` command and its echo (tower-fan oscillation in `api/ble_packet.py`; kettle command echoes in `kettle/frames.py`) |
| `0xEE` | Unsolicited reports: hub `multiSync` sub-device reports (`ee 34` leak/thermometer, `ee 32` button; `api/mqtt.py`) and the H6104 `ee 20` brightness notification (`api/ble_status.py`) |
| `0xA1` | DIY mode data |
| `0xA3` | Multi-packet/scene data |

### 6.3b Keep-Alive

Community notes describe `AA 01 00 … 00 AB` sent every 2 seconds as a keep-alive (community-reported; not confirmed in submitted diagnostics). The integration sends **no** keep-alive. It uses `AA 01` only as the H6104 power-status read (with `AA 04` brightness and `AA 05 01` mode; `async_read_status` in `api/ble.py`, decoded by `api/ble_status.py`). The GATT link is held between commands and released after 120 s idle (`DISCONNECT_DELAY`).

### 6.4 Command Types (0x33 prefix)

| Command | Byte | Description |
|---------|------|-------------|
| Power | `0x01` | On/Off control |
| Brightness | `0x04` | Brightness level (0-255) |
| Color/Mode | `0x05` | Color and mode operations (sub-command in byte 3) |
| Segment | `0x0B` | Segment control (community-reported; not used by the integration) |
| Gradient | `0x14` | Gradient toggle |
| Scene | `0x21` | Scene activation |
| Light zone | `0x30` | `33 30 <zone> <on>`: zone 0 = main panel, 1 = ring; reported as `aa 30 <main> <ring>` (H1252, #223; H60A6; `build_light_zone_ptreal` in `api/ble_packet.py`). The H1310 ceiling fan uses the same layout with opcode `0x36` (`33 36 <zone> <on>`, reported in its `aa 36` frame) |
| Sound on/off | `0x31` | `33 31 01 <sound id>` starts a built-in sound, `33 31 00` stops it; a start without an id does nothing. Reported in `aa 34`: byte 4 bit 7 = playing, byte 5 = sound id while playing. A scene's own sound id is byte 5 of `aa 05 04 <code LE> <sound id>`, 0 for none (H6093, #378; `build_sound_play_ptreal`) |
| Sound volume | `0x32` | `33 32 <1-100>`; reported in byte 6 of `aa 34`, valid only while playing (H6093, #366; `build_sound_volume_ptreal`) |
| Nightlight | `0x36` | Nightlight mode toggle (confirmed) |

**Color/Mode sub-commands (byte 3 of 0x33 0x05 packets):**

| Byte 3 | Description | Integration use |
|--------|-------------|-----------------|
| `0x00` | Video/DreamView mode | `33 05 00 …` (`DREAMVIEW_INDICATOR`, `api/ble_packet.py`) |
| `0x01` | Music mode (legacy) | `33 05 01 <on/effect> <sensitivity>` (`build_music_mode_packet`; H6104 SubModeMusic) |
| `0x02` | Manual colour (single zone) | `33 05 02 RR GG BB` for non-segmented BLE lights (`api/ble.py`) |
| `0x04` | Scene preset | `33 05 04 [scene_code LE] ...`; not built by the integration (scenes go over REST) |
| `0x05` | Scenes | Defined in `LedColorMode` (Beshelmek reference); not sent |
| `0x06` | Microphone | Defined in `LedColorMode` (Beshelmek reference); not sent |
| `0x0A` | DIY custom animation | `DIY_MODE_INDICATOR` |
| `0x13` | Music mode (app's SubModeMusicV3) | `33 05 13 <effect> <sensitivity 0-100> [<style> <fixed> <R G B>]`; tail only for the four legacy effects. Sent over ptReal for `MQTT_MUSIC_MODE_SKUS`; `aa 05 13` status confirms it (#215) |
| `0x15` | Segment colour / masked colour / colour temp / brightness | Segmented BLE colour `33 05 15 01 RR GG BB 00 00 00 00 00 FF 7F` (`SEGMENTED_MODELS`, incl. H1270 and H6076); masked ptReal colour `33 05 15 01 RR GG BB 00×5 <mask 4B LE>` (mask at data bytes 12-15; a 3-byte mask cannot address bulbs 25-30 of the H7038, #310); colour temp `33 05 15 01 FF FF FF <K hi> <K lo> <white RGB> <mask>`; brightness `33 05 15 02 <pct> <mask 3B LE>` (brightness keeps its 3-byte mask at data bytes 5-7) (#223, #261) |
| `0x0B` | Segment color + color temp | Community-reported for H6199; not used by the integration |
| `0x0C` | Music mode | Community-reported H6199 variant; not used by the integration |
| `0x0D` | Manual color | `33 05 0d RR GG BB` for `BLE_LEGACY_COLOR_SKUS` (H6008, which rejects `0x02`; confirmed by read-back). Community-reported for H615B |

> **Important:** The colour sub-command differs between models. The integration uses `0x02` for single-zone lights, `0x0D` for `BLE_LEGACY_COLOR_SKUS` and `0x15` for `SEGMENTED_MODELS`; `0x0B`/`0x0C` are community-reported only (not confirmed in submitted diagnostics).

**Nightlight Command (0x33 0x36):**

*Discovered via live MQTT capture during rapid OFF→ON sequence:*

```
33 36 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 05
```

- **Physical trigger required**: Nightlight activates ONLY via rapid OFF→ON within ~2 seconds
- Value byte [2]: `0x00` observed during capture
- Device handles this locally; mode may not change in cloud state

**MQTT Activation Testing (January 2026):**

Attempted remote activation via MQTT `ptReal` commands:
- Sent `0x33 0x36 0x01` (nightlight enable) - device acknowledged but no activation
- Sent `0x33 0x14 0x01` (gradient toggle) - device acknowledged but no effect
- Sent high-level `nightLight` / `nightlightToggle` commands - device acknowledged

**Conclusion:** The nightlight feature cannot be activated remotely via MQTT or cloud API.
It requires the physical power cycling trigger (OFF→ON within 2 seconds). The device
firmware appears to only accept this mode change from local state transitions.

### 6.4.1 Status Packet Types (0xAA prefix, in MQTT responses)

*Discovered via live MQTT capture (January 2026):*

| Sub-byte | Purpose | Data Format |
|----------|---------|-------------|
| `0x01` | Power | `[on]` |
| `0x04` | Brightness | `[level]` |
| `0x05` | Mode info | `[mode_byte, …]`; mode bytes as in §6.4. Lights with scenes: `04 <code 2B LE>` is the running scene by its BLE scene code (resolved through the §4.4 scene library), `0a <code 4B LE>` a DIY, `02` / `15` a plain colour or colour temperature (`update_scene_from_frames` in `models/state.py`) |
| `0x07` | Sleep timer | `[hours, minutes]` |
| `0x11` | Settings | Device settings packet |
| `0x12` | Extended settings | Additional config |
| `0x13` | Current color | `[?, R, G, B]` |
| `0x23` | Segment config | Segment enable flags |
| `0x26` | Status flags | General status |
| `0x30` | Light zones (H1252, H60A6) | `[main, ring]` |
| `0xA5` | Segment colors | 4 RGB triplets per packet |

### 6.4.2 Multi-Packet Types (0xA3 prefix)

| Sub-byte | Purpose |
|----------|---------|
| `0x02` | Scene end/cancel |
| `0x0A` | Scene parameter |
| `0x58` | Scene selection |

### 6.4.3 Segment Color Encoding (0xAA 0xA5)

RGBIC devices report segment colors in the `op.command` array. The integration has no `aa a5` decoder; this is its reading of the frame, from captures:

```
AA A5 [group] [L1 R1 G1 B1] [L2 R2 G2 B2] [L3 R3 G3 B3] [L4 R4 G4 B4] [checksum]
```

- 3 header bytes + four 4-byte slots + checksum = 20 bytes. Each slot is a lead byte (meaning unconfirmed; possibly per-segment brightness) followed by RGB.
- Four segments per group: group `0x01` = segments 0-3, `0x02` = 4-7, and so on; unused slots are zeros. The H7026 pushes groups `01`..`08` for its 30 bulbs (`const.py`, #208).

Example (7-segment device), read on the 4-byte stride:
```
aaa50114ffd66427ffd66427ffd66414ffd6640e  → Seg 0-3: RGB(255,214,100) ×4, lead bytes 14 27 27 14
aaa50214ffd66414ffd66427ffd6640000000067  → Seg 4-6: RGB(255,214,100) ×3, lead bytes 14 14 27; slot 4 empty
```

### 6.5 Checksum Calculation

```python
def calculate_checksum(data: list[int]) -> int:
    """XOR all bytes together"""
    checksum = 0
    for byte in data:
        checksum ^= byte
    return checksum & 0xFF

def build_packet(data: list[int]) -> bytes:
    """Build 20-byte packet with checksum"""
    packet = list(data)
    while len(packet) < 19:
        packet.append(0x00)
    packet.append(calculate_checksum(packet))
    return bytes(packet)
```

### 6.6 Command Examples

**Power On:**
```
33 01 01 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 33
```

**Power Off:**
```
33 01 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 32
```

**Brightness (50% = 0x80):**
```
33 04 80 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 B7
```

**RGB Color (Manual Mode):**
```
33 05 02 [R] [G] [B] 00 00 00 00 00 00 00 00 00 00 00 00 00 [XOR]
```

**Enable Gradient:**
```
33 14 01 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 26
```

### 6.7 Color Mode Bytes (after 0x05)

| Byte | Mode |
|------|------|
| `0x00` | Video/DreamView |
| `0x02` | Manual RGB |
| `0x01` | Music mode (legacy) |
| `0x04` | Scene mode |
| `0x05` | Preset scenes (defined, not sent) |
| `0x06` | Microphone (defined, not sent) |
| `0x0A` | DIY mode |
| `0x13` | Music mode (V3) |
| `0x15` | Segment colour / colour temp / brightness |
| `0x0B` | Segment color (community-reported; not used) |

See the sub-command table in §6.4 for the frame layouts.

### 6.8 Scene Activation

```
33 05 04 [SceneCode_Low] [SceneCode_High] 00...00 [XOR]
```

Scene codes from the scene library API are split little-endian:
- Scene code 10191 = 0x27CF
- Packet: `33 05 04 CF 27 00...00 [XOR]`

### 6.9 Keep-Alive

See §6.3b: the 2-second `AA 01` keep-alive is community-reported only. The integration sends none; `AA 01` is the H6104 power read, and an idle link is released after 120 s.

### 6.10 Python Implementation

```python
import asyncio
from bleak import BleakClient

WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"

def build_packet(data: list[int]) -> bytes:
    packet = list(data)
    while len(packet) < 19:
        packet.append(0x00)
    checksum = 0
    for b in packet:
        checksum ^= b
    packet.append(checksum)
    return bytes(packet)

async def control_light(address: str):
    async with BleakClient(address) as client:
        # Power on
        await client.write_gatt_char(
            WRITE_UUID,
            build_packet([0x33, 0x01, 0x01])
        )

        # Set brightness to 50%
        await client.write_gatt_char(
            WRITE_UUID,
            build_packet([0x33, 0x04, 0x80])
        )

        # Set color to red
        await client.write_gatt_char(
            WRITE_UUID,
            build_packet([0x33, 0x05, 0x02, 0xFF, 0x00, 0x00])
        )

asyncio.run(control_light("AA:BB:CC:DD:EE:FF"))
```

### 6.7 Cross-Protocol Relationship

The BLE 20-byte packet format is the canonical low-level protocol. MQTT and LAN tunnel these packets via `ptReal` commands for anything beyond basic operations:

| Operation | REST API | MQTT (direct) | MQTT (ptReal) | LAN (direct) | LAN (ptReal) | BLE |
|-----------|----------|---------------|----------------|---------------|---------------|-----|
| Power | Yes | `turn` | - | `turn` | - | `0x33 0x01` |
| Brightness | Yes | `brightness` | - | `brightness` | - | `0x33 0x04` |
| Color | Yes | `colorwc` (+ legacy `color` follow-up) | - | `colorwc` | - | `0x33 0x05 0x02` / `0x15` |
| Color Temp | Yes | - (sent over REST) | Masked zones only (`0x33 0x05 0x15`) | `colorwc` | - | `0x33 0x05 0x15` (zones) |
| Scenes | Yes | - | Yes | - | Yes | `0x33 0x05 0x04` |
| DIY | Yes | - | Yes | - | Yes | `0x33 0x05 0x0A` |
| Segments | Yes | - | `PTREAL_SEGMENT_SKUS` | - | Yes | `0x33 0x05 0x15` |
| Music Mode | Yes | - | `MQTT_MUSIC_MODE_SKUS` | - | Yes | `0x33 0x05 0x13` (legacy `0x01`) |

`ptReal` commands wrap base64-encoded BLE packets, making BLE the universal escape hatch for features not supported by the high-level JSON commands.

### 6.8 Probe Thermometers (H5192)

Two-probe cooking thermometers use the same 20-byte packet format as the light
strips, but with their own registers and — unlike every other device in this
document — a **pull model**: the H5192 never volunteers a reading. It answers
a read request and otherwise stays silent, which is why the Govee app shows
"not connected" for a second when a device page opens, and why its history
graph takes a moment to populate. The app is asking, not listening.

Everything below was captured from an H5192 on AWS IoT and cross-checked
against what the app displayed at the same moment.

#### Frame identification

Packets arrive base64-encoded in `op.command[]` of a `status` or `ptReal`
message, split across one or two blocks that must be concatenated before
decoding. **Only byte 1 identifies the frame.** Byte 0 was observed as `0x40`,
`0x42`, `0x44`, `0x45` and `0x47` on frames that were otherwise identical, so
matching on it drops readings at random.

| byte 1 | Direction | Meaning |
|--------|-----------|---------|
| `0x0F` | device to app | Full status: both probes, readings and limits |
| `0x24` | both | Live reading for one probe (`0xAA` read, `0x33` push) |
| `0x12` | both | Alarm limits for one probe |

The `0xAA` / `0x33` prefix in byte 0 of a *request* follows the usual
convention: `0xAA` reads, `0x33` writes. Byte 2 is the probe number (1 or 2).

#### Temperature encoding

Every temperature is a **signed 16-bit big-endian value in hundredths of a
degree Celsius**: `0x0BB8` = 30.00 °C, `0xFF38` = -2.00 °C.

`0xFFFF` is a sentinel, not a temperature. It means "probe not plugged in" for
a reading and "limit not set" for a corridor bound. It has to be checked
**against the unsigned word, before the signed conversion** — as a signed value
it is -1, which is a perfectly plausible temperature for a fridge probe and
would be shown as -0.01 °C.

#### Status frame (`0x0F`)

Volunteered on power-on and when an app session opens. No request was found
that provokes it. Six values per probe, probe 1 at offset 10, probe 2 at
offset 26 of the concatenated 40-byte payload:

| Offset (probe 1) | Field |
|---|---|
| 10 | core temperature |
| 12 | core max (alarm high) |
| 14 | core min (alarm low) |
| 16 | ambient temperature |
| 18 | ambient max |
| 20 | ambient min |

Probe 2 repeats the same order 16 bytes later.

#### Live reading (`0x24`)

Read request: `AA 24 <probe> 00 …` padded to 19 bytes plus checksum.
The reply carries the core temperature at offset 22 and the ambient
temperature at offset 24 of the concatenated payload.

The device also pushes this frame unprompted with prefix `0x33` while an app
session is open, which is where the two-block split is most visible.

#### Alarm limits (`0x12`)

Read request: `AA 12 <probe>` padded to 19 bytes plus checksum. The reply
carries four values starting at offset 3, in the order core max, core min,
ambient max, ambient min.

**Byte 11 is a flag, not padding.** It reads `0xFF` while the probe has no
limit set at all and `0xEE` as soon as at least one is set. It does not encode
which limit or how many — captured across all four states on an H5192 running
firmware 1.00.81. Bytes 12-13 were `FF FF` in every capture.

Writing uses the same layout with the `0x33` prefix. **There is no partial
update** — a write carries all four values, so the three that are not being
changed have to be supplied from the last read.

`0xFFFF` is valid on a write and means "no limit". This is not a guess: a probe
with no alarms configured reports all four as `0xFFFF`, and clearing an alarm in
the Govee app puts them back to it. Setting a single limit out of that state —
the normal first-use case — therefore means writing the sentinel for the other
three, and the device accepts it and keeps them unset. An implementation that
refuses to write while a value is unknown makes the first limit unsettable,
because every probe starts with all four unset.

#### Checksum

Same as the rest of the BLE protocol: byte 19 is the XOR of bytes 0 through 18.

#### Consequences for an integration

- The device's BFF `lastDeviceData` stays `{"online": false}` permanently.
  Availability must not be gated on it.
- Nothing arrives without a request, so the poll interval *is* the update rate.
  Polling a battery device around the clock is wasteful, so this integration
  puts the poll behind an explicit per-device switch that is off by default.
- The generic BFF thermometer refresh must skip these devices. It rebuilds
  state from `create_empty()` and copies only temperature, humidity and
  battery, which would drop the probe readings on every pass.
- Light strips push their own `0xAA 0x05`, `0xAA 0x13` and `0xAA 0xA5` packets
  through the same `op.command` field. Frame dispatch has to be gated on the
  SKU, or a segment-color packet gets decoded as a probe reading.

---

## 8. State Management

### 7.1 State Sources

| Source | Update Method | Latency | Completeness |
|--------|--------------|---------|--------------|
| API Polling | HTTP GET | 2-4s | Full state |
| AWS IoT MQTT | Push | ~50ms | Full state |
| Official MQTT | Push | ~100ms | Events only |
| LAN Status | UDP request | <10ms | Basic state |
| Optimistic | Assumed | 0ms | Command only |

### 7.2 State Fields

```typescript
interface DeviceState {
  // Core state
  onOff: 0 | 1;
  brightness: number;  // 0-100

  // Color state (mutually exclusive with colorTemp)
  color?: {
    r: number;  // 0-255
    g: number;  // 0-255
    b: number;  // 0-255
  };

  // Color temperature (mutually exclusive with color)
  colorTemInKelvin?: number;  // 2000-9000

  // Mode state
  mode?: string;
  scene?: {
    id: number;
    name: string;
  };

  // Segment state (RGBIC devices)
  segments?: Array<{
    index: number;
    color: { r: number; g: number; b: number };
    brightness: number;
  }>;
}
```

### 7.3 Optimistic Updates

After sending a command, update local state immediately:

```python
class StateManager:
    def __init__(self):
        self.confirmed_state = {}
        self.pending_state = {}

    async def send_command(self, device_id, command):
        # Apply optimistic update
        self.pending_state[device_id] = {
            **self.confirmed_state.get(device_id, {}),
            **command
        }

        # Send command
        await api.control_device(device_id, command)

        # Wait for confirmation via MQTT or poll
        # On confirmation, merge to confirmed_state
```

### 7.4 Conflict Resolution

When optimistic state conflicts with confirmed state:

1. **Timestamp-based**: Prefer most recent update
2. **Source priority**: MQTT push > API poll / LAN read, except that optimistic power and brightness win over the poll and solicited LAN reads for a grace window of `min(2 × poll interval, 15 s)` after a command (`_in_optimistic_grace` in `coordinator.py`, `OPTIMISTIC_GRACE_CAP_SECONDS`; #60, #57). An MQTT push ends the window early
3. **Attribute-specific**: Only update changed attributes

### 7.5 Known Limitations

These states are NOT returned by the API:
- Active music mode settings
- Night light mode status
- Gradient mode toggle
- Individual segment colors (RGBIC)
- Active scene name/ID

Thermometer / sensor reading behavior (confirmed in issue #83 from v2026.5.13 + v2026.5.16 diagnostics; independently corroborated by govee2mqtt's per-SKU quirk database):
- **AWS IoT MQTT carries no data for most thermometers.** Even when a thermometer's `transport` reports `mqtt: true` and the AWS IoT session is connected, its `last_mqtt_message` is `null` and `mqtt.last_success` is `null` — for these SKUs temp/humidity arrive via REST polling. Exceptions: the H5179/H5112/H5111 read from the BFF `lastDeviceData` (`THERMO_HYGRO_BFF_READ_SKUS`, #141, #150, #236); the H5106 pushes temperature, humidity and PM2.5 in AWS IoT frames (`PM25_FRAME_SKUS`, #200); the gateway-bridged H5310 arrives as an `ee 34` hub push (§8.5 H5310). The integration subscribes to a single account-wide MQTT topic (not per-device), so no per-thermometer subscription is missing; Govee simply never publishes these readings. govee2mqtt flags the same SKUs `iot_api_supported: false` / `ble_only: true` and polls the Platform (REST) API for them (govee2mqtt [#163](https://github.com/wez/govee2mqtt/issues/163), [#308](https://github.com/wez/govee2mqtt/issues/308)).
- **Readings refresh on Govee's cloud cadence, not the poll interval.** A value can look "frozen" while polling is healthy because it's the latest value Govee *has*. The refresh is poll-driven and gated by how often the device pushes to Govee's cloud — **observed, not guaranteed**:
  - WiFi-native thermometers (H5179): order of ~10 min.
  - BLE sensors via an H5151 gateway (H5075, H5110): gateway batch-uploads infrequently — often many minutes (observed ~15–60 min; not a fixed constant).
  - For real-time (~2 s) readings, use HA's first-party `govee_ble` integration or an ESPHome Bluetooth proxy — the cloud path cannot beat this.
- **Offline devices return empty strings.** Govee's cloud returns `""` (not `null`/`0`) for capability values when a device is offline; numeric parsers must tolerate `""` (an unguarded `int("")` raised `ValueError` and aborted the whole device fetch — fixed v2026.5.15). Independently reproduced in govee2mqtt [#308](https://github.com/wez/govee2mqtt/issues/308) (`sensorTemperature` → `"value": ""`).
- **Fahrenheit returned without a unit field.** Govee's API returns the reading in the device's app-configured unit (often °F) with no unit metadata; the consumer must convert. Same behavior seen in govee2mqtt [#206](https://github.com/wez/govee2mqtt/issues/206). See the thermometer profiles in §8.5 for the `api_temperature_unit` option.

---

## 9. Device Capabilities

### 8.1 Capability Types

| Type | Description |
|------|-------------|
| `devices.capabilities.on_off` | Power control |
| `devices.capabilities.toggle` | Feature toggles |
| `devices.capabilities.range` | Ranged values (brightness) |
| `devices.capabilities.color_setting` | Color/temp control |
| `devices.capabilities.segment_color_setting` | RGBIC segment control |
| `devices.capabilities.dynamic_scene` | Scene selection |
| `devices.capabilities.diy_color_setting` | DIY scenes |
| `devices.capabilities.music_setting` | Music mode |
| `devices.capabilities.movie_setting` | Movie/DreamView mode (H66A0) |
| `devices.capabilities.temperature_setting` | Temperature control (heaters) |
| `devices.capabilities.work_mode` | Appliance modes (fans, heaters, purifiers) |
| `devices.capabilities.mode` | Simple mode selection (HDMI source, purifier mode) |
| `devices.capabilities.property` | Read-only sensor/status data (thermometers, purifiers, CO2 monitors) |
| `devices.capabilities.online` | Online status |
| `devices.capabilities.event` | Real-time events (water full, ice full, lack water, leak detection) |

### 8.2 Instance Names

| Capability | Instances |
|------------|-----------|
| on_off | `powerSwitch` |
| toggle | `gradientToggle`, `nightlightToggle`, `oscillationToggle`, `warmMistToggle`, `dreamViewToggle`, `fanToggle` (ceiling fans), `reverseAirflowToggle` |
| range | `brightness`, `humidity`, `volume`, `targetTemperature`, `temperature`, `fanSpeed` |
| color_setting | `colorRgb`, `colorTemperatureK` |
| segment_color_setting | `segmentedColorRgb`, `segmentedBrightness` |
| dynamic_scene | `lightScene`, `diyScene`, `snapshot` |
| music_setting | `musicMode` |
| movie_setting | `movieMode` |
| temperature_setting | `targetTemperature` |
| work_mode | `workMode` |
| mode | `hdmiSource`, `purifierMode`, `nightlightScene`, `fanSpeedMode` (ceiling fans) |
| property | `sensorTemperature`, `sensorHumidity`, `carbonDioxideConcentration`, `filterLifetime`, `airQuality` |
| event | `lackWaterEvent`, `iceFullEvent`, `waterFullEvent`, `bodyAppearedEvent` (leak sensors) |

### 8.3 Device Type Detection

```python
def detect_capabilities(device_response):
    capabilities = device_response.get("capabilities", [])

    features = {
        "power": False,
        "brightness": False,
        "color": False,
        "color_temp": False,
        "segments": False,
        "scenes": False,
        "music": False,
    }

    for cap in capabilities:
        cap_type = cap.get("type", "")
        instance = cap.get("instance", "")

        if "on_off" in cap_type:
            features["power"] = True
        elif "range" in cap_type and instance == "brightness":
            features["brightness"] = True
        elif "color_setting" in cap_type:
            if instance == "colorRgb":
                features["color"] = True
            elif instance == "colorTemperatureK":
                features["color_temp"] = True
        elif "segment_color" in cap_type:
            features["segments"] = True
        elif "dynamic_scene" in cap_type:
            features["scenes"] = True
        elif "music_setting" in cap_type:
            features["music"] = True

    return features
```

### 8.4 Device Types

| Type | Examples |
|------|----------|
| `devices.types.light` | LED strips (H619C, H6198, H61A5), bulbs (H6006, H6159), bars, TV backlights (H6099, H66A0), sync boxes (H6604) |
| `devices.types.socket` | Smart plugs |
| `devices.types.air_purifier` | Air purifiers (H7120, H7122, H7123, H7124, H7127) |
| `devices.types.humidifier` | Humidifiers (H7140) |
| `devices.types.dehumidifier` | Dehumidifiers (H7151) |
| `devices.types.heater` | Space heaters (H7130, H7131, H721C) |
| `devices.types.fan` | Tower fans (H7101, H7107). NB: combo ceiling-fan-with-light units (H1310) report as `devices.types.light`, not `fan` |
| `devices.types.ice_maker` | Ice makers (H7172) |
| `devices.types.kettle` | Kettles (H7170, H7175, H717A) |
| `devices.types.aroma_diffuser` | Aroma diffusers (H7161) |
| `devices.types.thermometer` | Temp/humidity sensors (H5103, H5107, H5109, H5179) |
| `devices.types.air_quality_monitor` | CO2/air quality monitors (H5140) |
| `devices.types.sensor` | Motion, presence, water-leak sensors (H5059) |

### 8.5 Known Device Capability Profiles

Real API responses collected from user reports and testing.

#### H6099 — TV Backlight 3 Lite (`devices.types.light`)

Camera-based TV backlight. Note: DreamView/video mode uses local camera (BLE), **not** exposed via cloud API.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.toggle", "instance": "gradientToggle"},
    {"type": "devices.capabilities.range", "instance": "brightness", "range": {"min": 1, "max": 100}},
    {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "segments": 15},
    {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "segments": 15},
    {"type": "devices.capabilities.color_setting", "instance": "colorRgb"},
    {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "range": {"min": 2000, "max": 9000}},
    {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
    {"type": "devices.capabilities.music_setting", "instance": "musicMode", "modes": 11},
    {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
    {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"}
  ]
}
```

Key observations:
- Has `gradientToggle` but **not** `dreamViewToggle` — camera-based video sync is BLE-only
- Video mode state (#241): read from the light's own `aa 05` status frame (`aa 05 00 …` = video on), not the API (`FRAME_DREAMVIEW_SKUS`, `DREAMVIEW_STATE_FROM_FRAMES_SKUS`). ON sends `33 05 00 01 08 64 00 02` (`DREAMVIEW_FRAME_OVERRIDES`, confirmed by two owners on #241); the generic `33 05 00 01 00 64` entered video mode but left the backlight dark with neither Part nor All selected. OFF restores the last colour
- RGBIC segments: `elementRange` is 0-14 (15 indices), but submitted diagnostics show `fields[].size.max` = 14, so the integration's `size.max` clamp (`GoveeDevice.segment_count` in `models/device.py`) creates 14 segments (source `size_max`)
- Music mode has 11 options (Rhythm, Spectrum, Rolling, Separation, Hopping, PianoKeys, Fountain, DayAndNight, Sprouting, Shiny, Energic) with sensitivity (0-100) and optional autoColor/rgb fields
- 236 scenes available via `/device/scenes` endpoint

#### H6159 — WiFi RGB Light (`devices.types.light`)

Basic RGB light without segments. Note: color temp range 2000-9000K (wider than some models).

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.range", "instance": "brightness", "range": {"min": 1, "max": 100}},
    {"type": "devices.capabilities.color_setting", "instance": "colorRgb"},
    {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "range": {"min": 2000, "max": 9000}},
    {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
    {"type": "devices.capabilities.music_setting", "instance": "musicMode", "modes": ["Rhythm", "Sprouting", "Shiny"]},
    {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"}
  ]
}
```

Key observations:
- No segments — basic RGB light
- No `gradientToggle` or `dreamViewToggle`
- Music mode has 3 options (vs 11 on H6099)
- Music mode includes `autoColor` and `rgb` optional fields

#### H619C / H6198 / H610A — RGBIC LED Strip (`devices.types.light`)

RGBIC LED strips with 15 segments and DreamView toggle. From issue #28 diagnostics.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.toggle", "instance": "gradientToggle"},
    {"type": "devices.capabilities.range", "instance": "brightness", "range": {"min": 1, "max": 100}},
    {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "segments": 15},
    {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "segments": 15},
    {"type": "devices.capabilities.color_setting", "instance": "colorRgb"},
    {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "range": {"min": 2000, "max": 9000}},
    {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
    {"type": "devices.capabilities.music_setting", "instance": "musicMode", "modes": ["Rhythm", "Sprouting", "Shiny", "Spectrum", "Energic"]},
    {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
    {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"}
  ]
}
```

Key observations:
- H6198 also has `dreamViewToggle` (hardware HDMI passthrough)
- H619C and H610A have `gradientToggle` but NOT `dreamViewToggle`
- All have 15 segments (elementRange 0-14)
- Music mode has 5 options (more than H6159, fewer than H6099)
- `snapshot` capability present — user-saved snapshot scenes

#### H7101 — Smart Tower Fan (`devices.types.fan`)

8-speed tower fan with `work_mode` STRUCT format. Sub-options have **no names** (just `{"value": N}`).

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.toggle", "instance": "oscillationToggle"},
    {
      "type": "devices.capabilities.work_mode",
      "instance": "workMode",
      "parameters": {
        "dataType": "STRUCT",
        "fields": [
          {
            "fieldName": "workMode",
            "dataType": "ENUM",
            "options": [
              {"name": "FanSpeed", "value": 1},
              {"name": "Custom", "value": 2},
              {"name": "Auto", "value": 3},
              {"name": "Sleep", "value": 5},
              {"name": "Nature", "value": 6}
            ]
          },
          {
            "fieldName": "modeValue",
            "dataType": "ENUM",
            "options": [
              {"name": "FanSpeed", "options": [
                {"value": 1}, {"value": 2}, {"value": 3}, {"value": 4},
                {"value": 5}, {"value": 6}, {"value": 7}, {"value": 8}
              ]},
              {"defaultValue": 0, "name": "Custom"},
              {"defaultValue": 0, "name": "Auto"},
              {"defaultValue": 0, "name": "Sleep"},
              {"defaultValue": 0, "name": "Nature"}
            ]
          }
        ]
      }
    }
  ]
}
```

Key observations:
- `work_mode` uses STRUCT with `fields` array (not flat `options` format)
- FanSpeed sub-options are **unnamed** (`{"value": 1}` not `{"name": "Low", "value": 1}`)
- 5 work modes but only FanSpeed (value=1) has sub-options (8 speed levels)
- Other modes (Custom, Auto, Sleep, Nature) use `defaultValue: 0`

#### H6604 — AI Sync Box (`devices.types.light`)

HDMI sync box with input selection. From issue #3.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.range", "instance": "brightness"},
    {"type": "devices.capabilities.color_setting", "instance": "colorRgb"},
    {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK"},
    {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
    {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
    {"type": "devices.capabilities.mode", "instance": "hdmiSource",
     "parameters": {"dataType": "ENUM", "options": [
       {"name": "HDMI 1", "value": 1}, {"name": "HDMI 2", "value": 2},
       {"name": "HDMI 3", "value": 3}, {"name": "HDMI 4", "value": 4}
     ]}}
  ]
}
```

Key observations:
- Has `devices.capabilities.mode` / `hdmiSource` — a unique capability for HDMI input selection
- Exposed as `select` entity in HA (implemented in v2026.1.52)
- 4 HDMI inputs
- Neither a cloud `dreamViewToggle` write nor re-selecting `hdmiSource` returns the box to video sync after a scene or colour (#48). The BLE video frame does.

Direct BLE (`api/ble_crypto_v1.py`, ported from the MIT-licensed govee-ble-local 1.10.0):
- No `2b12` version characteristic, and an encrypted advertisement does not tell v1 from v2, so the v1 transport is selected by SKU.
- Each 20-byte frame: AES-ECB on bytes 0–15, RC4 on bytes 16–19 restarted per frame.
- Session setup: `e7 01` encrypted with the fixed PSK returns the device-chosen key in reply bytes 2–17; `e7 02` (also PSK) confirms it. Later frames and notifications use that key. Nothing comes from the cloud.
- Every command waits up to 6 s for a matching, checksum-valid `33 <cmd> 00` ack; a refusal, timeout or cancellation drops the link rather than resending.
- Video mode: the H6099 layout `33 05 00 01 08 50 00 02` (`330500010850000200000000000000000000006d`): Part sync, saturation 80% (`0x50`), as `api/ble_packet.py` sends it. The earlier short frame `33 05 00 01 64` entered video mode with neither Part nor All selected and saturation near zero.
- Whole-device RGB: segmented `33 05 15 01 RR GG BB …` with a 14-piece `FF 3F` mask.
- Only colour and video have been hardware-verified on H6604. Power and brightness remain on non-BLE paths; their direct-BLE frames and brightness scale are unverified and disabled.
- `DREAMVIEW_FRAME_OVERRIDES` is shared with AWS IoT passthrough, so the H6604 override changes that frame even without direct Bluetooth. Hardware validation covers direct BLE only, not cloud passthrough.
- An ineligible BLE link retains legacy cloud fallbacks for cloud-listed boxes. A failed attempted BLE video write is returned as failure and does not clear scene state. Bluetooth-only IDs never go to REST/AWS IoT.
- A disconnect fails the pending command ack immediately, rather than waiting for its 6-second deadline.
- HDMI signal (opt-in, `api/ble_status.py`): read `aa a9 03` (zero-padded, checksummed). Reply `aa a9 03 02 <input> <flag>` + zero padding, where `<input>` is 1–4 (1 observed) and `<flag>` (zero-based byte 5) is `80` with a picture and `00` without. Captured: `aaa9030201800000000000000000000000000083` / `aaa9030201000000000000000000000000000003`. While a link is open the box notifies the same body as `ee 30 03 02 01 80/00` (`ee3003020180000000000000000000000000005e` / `ee300302010000000000000000000000000000de`), sent twice on each change. Any other body, including an echo of the query, is treated as unknown. Neighbouring `aa a9` sub-reads (`01`, `04`, `05`, `09`, `0b`–`0e`) answer but did not change with the signal and are not decoded.
- Reads open a link only when none is open and release it immediately; an open command link keeps its idle timer. Replies and notifications are applied in receive order.
- The advertisement never changes, and Home Assistant only calls back on a change, so reachability uses `bluetooth.async_address_present` instead of the callback age (`BLE_STATIC_ADVERT_SKUS`).

#### H66A0 — TV Backlight 3 Pro (`devices.types.light`)

TV backlight with **movie mode** — a capability not seen on other devices. From issue #14.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.toggle", "instance": "gradientToggle"},
    {"type": "devices.capabilities.range", "instance": "brightness"},
    {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness"},
    {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb"},
    {"type": "devices.capabilities.color_setting", "instance": "colorRgb"},
    {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK"},
    {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
    {"type": "devices.capabilities.music_setting", "instance": "musicMode"},
    {"type": "devices.capabilities.movie_setting", "instance": "movieMode"},
    {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
    {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
    {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle"}
  ]
}
```

Key observations:
- **`movie_setting` / `movieMode`** is a new capability type — hardware DreamView/movie mode
- Has both `gradientToggle` AND `dreamViewToggle` (hardware HDMI passthrough)
- `dreamViewToggle` is accepted (HTTP 200) but inert: the light answers `33 60 01 00…` for both on and off and never enters screen sync (issue #213). The integration skips it (`PTREAL_DREAMVIEW_SKUS`) and sends the `33 05 00` video-mode frame over AWS IoT instead (unverified on hardware; `33 60 01 01 01…`, the frame the H2A41 reports when the app starts screen sync, is the other candidate); off restores the last colour

#### H605C — TV Backlight (Envisual T2)

Video modes, AI Filter and blank-screen auto-off, captured and read back by the reporter of #382 (Wi-Fi hardware 1.03.30, BLE hardware 3.02.01). Offsets are zero-based; frames are padded to 19 bytes plus the XOR checksum.

- **Video mode:** `33 05 00 <style> <mode> 64 00 01 00 32 32 32 32`, reported as `aa 05 00` with the same bytes. Style: `00` Vivid, `01` Single colour, `02` Smooth. Mode: `00` Movie, `01` Game. All six combinations are verified. Byte 5 (`64`) is probably the saturation; bytes 6–12 are not decoded, so the integration sends back whatever the light last reported there. The H6099 layout does not apply, and the generic frame `33 05 00 01 00 64` is Single colour + Movie here.
- **AI Filter** (not implemented): `33 a9 10 0f <on> <8 profile bytes> <6 timestamp bytes>`, reported as `aa a9 10 0f`. Off is `00` plus eight zero bytes. Football Match is `01 35 26 13 1e 2d 01 00 00` (write verified); Rocky is `01 2b 0f 18 1e 76 00 00 00` (captured only). The timestamp looks like year (LE), month, day, hour, minute.
- **Blank-screen auto-off** (not implemented): `33 a9 0a 06 <on> 01 <seconds> 00 78 00`, reported as `aa a9 0a 06`. `1e` = 30 s, `3c` = 60 s. Turning it on with 30 s is verified; turning it off by command is not.
- One push carries several `aa a9` frames, so match on four bytes. Pushes with only `bsDetectType` / `bsOnOff` carry no mode.

#### H605B — DreamView screen sync note

Diagnostics show `dreamViewToggle` 0 accepted (HTTP 200) but an `aa 05 00` MQTT op frame
still driving the light in video mode 73s later (issue #220), unlike the H66A0 the ON
direction does enter screen sync normally. The integration reroutes only OFF to the
colour-restore path (`DREAMVIEW_OFF_VIA_COLOUR_SKUS`); ON still goes through the REST
`dreamViewToggle` command. Unverified beyond the reporter's diagnostics.

#### H6104 — WiFi RGB Light (`devices.types.light`)

Basic WiFi light with no segments. From issue #24. Notable for API brightness bug.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.range", "instance": "brightness"},
    {"type": "devices.capabilities.color_setting", "instance": "colorRgb"},
    {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK"},
    {"type": "devices.capabilities.music_setting", "instance": "musicMode"},
    {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"}
  ]
}
```

Key observations:
- No `lightScene` capability — only DIY scenes
- API returned brightness value of 254 (should be 0-100 range) — may be a firmware quirk. The integration does not rescale the H6104: only SKUs in `BRIGHTNESS_REPORT_SCALE_SKUS` (currently the H6054, 20-254, #307) have their reported brightness mapped back onto the device range
- No segments, no gradient, no snapshot

#### H7127 — Air Purifier (`devices.types.air_purifier`)

Air purifier with complex `work_mode` STRUCT. From issue #11.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.work_mode", "instance": "workMode",
     "parameters": {"dataType": "STRUCT", "fields": [
       {"fieldName": "workMode", "dataType": "ENUM", "options": [
         {"name": "gearMode", "value": 1},
         {"name": "Custom", "value": 2},
         {"name": "Auto", "value": 3}
       ]},
       {"fieldName": "modeValue", "dataType": "ENUM", "options": [
         {"name": "gearMode", "options": [
           {"name": "Sleep", "value": 1},
           {"name": "Low", "value": 2},
           {"name": "High", "value": 3}
         ]}
       ]}
     ]}}
  ]
}
```

Key observations:
- Uses `work_mode` STRUCT pattern (same as fans)
- `gearMode` sub-options have names (Sleep/Low/High) unlike fan speed values
- Also supports Auto and Custom modes

#### H7130/H7131 — Space Heater (`devices.types.heater`)

Heaters with temperature control and work mode. From issue #13. **Critical**: temperature STRUCT requires `autoStop` field.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.temperature_setting", "instance": "targetTemperature",
     "parameters": {"dataType": "STRUCT", "fields": [
       {"fieldName": "temperature", "dataType": "INTEGER", "range": {"min": 16, "max": 35}},
       {"fieldName": "unit", "dataType": "ENUM", "options": [
         {"name": "Celsius", "value": 0}, {"name": "Fahrenheit", "value": 1}
       ]},
       {"fieldName": "autoStop", "dataType": "ENUM", "options": [
         {"name": "Maintain", "value": 0}, {"name": "Stop", "value": 1}
       ]}
     ]}},
    {"type": "devices.capabilities.work_mode", "instance": "workMode",
     "note": "H7131 modes: Low(1,1), Medium(1,2), High(1,3), Fan(9,0), Auto(3,0)"}
  ]
}
```

Key observations:
- **`temperature_setting` / `targetTemperature`** uses STRUCT with 3 required fields
- Omitting `autoStop` causes the device to silently ignore the command (HTTP 200 but no effect)
- H7131 also has a light capability (`toggle` / `nightLight`)
- Work mode values: Low→`workMode=1,modeValue=1`, Medium→`1,2`, High→`1,3`, Fan→`9,0`, Auto→`3,0`
- See also issue #29: H721C/H713C heaters use the same pattern with `autoHold` preference

#### H7107 — Tower Fan (`devices.types.fan`)

12-speed tower fan with oscillation toggle. From govee2mqtt #438.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.toggle", "instance": "oscillationToggle"},
    {"type": "devices.capabilities.work_mode", "instance": "workMode",
     "parameters": {"dataType": "STRUCT", "fields": [
       {"fieldName": "workMode", "options": [
         {"name": "FanSpeed", "value": 1}, {"name": "Auto", "value": 2},
         {"name": "Sleep", "value": 3}, {"name": "Nature", "value": 4},
         {"name": "Custom", "value": 5}
       ]},
       {"fieldName": "modeValue", "note": "FanSpeed/Sleep/Nature support 1-12 levels"}
     ]}}
  ]
}
```

Key observations:
- 12 speed levels (vs 8 on H7101) — fan speed count varies by model
- Different work mode numbering than H7101 (Auto=2 vs Auto=3)
- `oscillationToggle` is **advertised but a no-op on the H7107**: the Platform
  API returns HTTP 200 and the sweep motor does not react (govee2mqtt #438/#709,
  disforw/goveelife #70 — all H7107 reports). The state readback works; only
  the write is dead. The H7105 shares the H7107's ranged-oscillation frame
  shape (homebridge-govee #1339) and is routed the same way. The H7106 reports
  plain on/off oscillation in homebridge's capability grouping and is NOT the
  same protocol class; the H7108 is unverified. Neither is on this path.

**Oscillation over AWS IoT (ptReal) — the channel that works.** Reverse-engineered
in homebridge-govee `lib/device/fan-H7107.js` (v11.33.0, hardware-confirmed on
H7107; identical fix for H7105 in v11.34.0) and verified on an H7107 by this
integration (2026-08-26: OFF stops the sweep in <1 s, ON resumes it; the fan
ACKs each frame with `state.result: 1` on its `GA/…` reporting topic).

| Frame | Bytes (0-2) | Base64 (20-byte packet) | Notes |
|-------|-------------|--------------------------|-------|
| ptReal OFF | `33 1d 00` + zero pad + XOR | `Mx0AAAAAAAAAAAAAAAAAAAAAAC4=` | byte-exact to homebridge |
| ptReal ON | `33 1d 01 [t0 t1 t2 t3]` + pad + XOR | — | tail = 4 swing-range bytes, optional |
| multiSync twin | `3a 1d <on>` (same body, 0x3a prefix) | — | sent alongside each ptReal frame |

- Publish the ptReal frame with the standard `{"msg": {"cmd": "ptReal", "data": {"command": [b64]}}}`
  envelope on the device topic; the twin goes out as `cmd: "multiSync"` with the same
  `command: [b64]` list.
- The 4 tail bytes are the fan's configured sweep arc, echoed from its own inbound
  `aa 1d` BLE-format status frame (bytes 3-6). A bare ON (`33 1d 01`, no tail) also
  resumes the sweep on the H7107; the tail is replayed when seen so the fan keeps its
  physically-configured arc.
- **No angle/range SET command has been reverse-engineered.** The 4 tail bytes are
  only ever replayed from the fan's own report — two H7107 units in homebridge-govee
  #1334 reported different tails (`03 32 03 e8` and `03 3c 03 84`), so the arc is
  app-configurable and a set path exists somewhere in the app protocol. This
  integration exposes oscillation as a boolean only.
- Which of the two frames the fan honours is unconfirmed (homebridge-govee #1334);
  the hardware-confirmed requirement for a reliable OFF is that the frame carries
  **no tail bytes**. The multiSync twin is best-effort.
- In this integration: `fan.py` routes `async_oscillate` for
  `MQTT_OSCILLATION_SKUS = {"H7105", "H7107"}` (`const.py`) through
  `GoveeCoordinator.async_send_fan_oscillation` → `BlePassthroughManager.async_send_fan_oscillation`
  when the AWS IoT session is up, falling back to the REST `OscillationCommand`
  otherwise (a documented no-op on these SKUs — API-key-only users are warned once
  in the log). The send and the replayed tail land in the diagnostics download
  (`recent_commands` transport `mqtt`, per-device `fan_swing_tail`).

#### H1310 — Ceiling Fan + Light (`devices.types.light`)

Combo ceiling-fan-with-light. Reports as `devices.types.light` (because of the integrated light), so it does **not** match standalone-fan detection — the fan must be detected by capability. Unlike tower fans (which use `work_mode`/`workMode`), the H1310 exposes its fan via `toggle`/`mode` instances. From issue #74 (fixed in PR #90 via `h1310-govee-diagnostics-redacted.json`).

```json
{
  "sku": "H1310",
  "type": "devices.types.light",
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.range", "instance": "brightness"},
    {"type": "devices.capabilities.color_setting", "instance": "colorRgb"},
    {"type": "devices.capabilities.toggle", "instance": "fanToggle"},
    {"type": "devices.capabilities.mode", "instance": "fanSpeedMode",
     "parameters": {"options": [
       {"name": "Speed 1", "value": 1}, {"name": "Speed 2", "value": 2},
       {"name": "Speed 3", "value": 3}, {"name": "Speed 4", "value": 4},
       {"name": "Speed 5", "value": 5}, {"name": "Speed 6", "value": 6}
     ]}},
    {"type": "devices.capabilities.toggle", "instance": "reverseAirflowToggle"}
  ]
}
```

- Detection: a device exposing `fanToggle` + `fanSpeedMode` gets a separate `fan` entity (alongside its light).
- `fanSpeedMode` is a `mode` (6 discrete speeds), not a `work_mode` STRUCT like tower fans.
- `reverseAirflowToggle` → fan direction (forward / reverse).
- Govee's cloud poll does not report fan state → use optimistic state restored across restarts.

**Fan and light state over AWS IoT (issue #181).** The Developer API returns `""` for
`fanToggle`, `fanSpeedMode`, `reverseAirflowToggle`, `mainLightToggle` and
`backgroundLightToggle` on every poll, and the push's device-wide `onOff` is the *unit*
having power, not the light — `onOff: 1` has been captured alongside both lights and the
fan off in one status (homebridge-govee #1352). The real state rides as BLE-format frames
in the push's `op.command` list (base64), decoded from labelled captures on real
H1310/R1310/H1370 units (homebridge-govee `lib/device/fan-ceiling.js`, #1352/#1358):

| Frame | Layout | Meaning |
|-------|--------|---------|
| `aa 31 <run> <speed> <dir> .. .. <swing>` | byte 2 `01` = turning, byte 3 = speed step (1–6 on the H1310), byte 4 `01` = reverse airflow, byte 7 `01` = oscillating (H1370 only) | fan state |
| `aa 42 <mask>` | bit `0x40` main light, `0x20` background light, `0x80` either lit | lights |
| `aa 36 <main> <background>` | one byte per light | lights (same fact, second form) |

In this integration the MQTT client attaches the decoded frames to the state it hands the
coordinator as `_op_frames` (hex; visible in the diagnostics `last_mqtt_message`), and for
devices with `supports_ceiling_fan` the coordinator ignores the top-level `onOff`, decodes
these frames into `ceiling_fan_on / _speed / _reverse / _swing` and the two light toggles,
and derives the light entity's power from the light frames. The fan entity and the named
light switches prefer that pushed state and fall back to their restored optimistic state
until the fan has reported. The values are carried across Developer polls because the poll
would otherwise reset them to nothing.

Related write-side observations from the same captures: `powerSwitch` is the whole unit;
`33 31 <run> <speed>` is the ptReal form of the fan command; the `reverseAirflowToggle`
capability is the only way to *send* a direction. Changing direction while the fan is off
starts the motor (reported on an H1310 in #181), so the integration marks the fan running.

**The two lights on their own (H1310).** Verified on an H1310 over LAN ptReal (firmware
1.00.31, 2026-12), watching the fan while each frame was sent. The lights follow the
Ceiling Light Pro's zone scheme (#223) with a different opcode:

| Frame | Effect |
|-------|--------|
| `33 36 <zone> <on>` | switches one light: `00` = main, `01` = background ring. Not a `<main> <ring>` pair: `33 36 00 01` leaves the ring alone |
| `33 05 15 01 R G B 00 00 00 00 00 <mask>` | colour of the masked segments |
| `33 05 15 01 FF FF FF <K hi> <K lo> <white RGB> <mask>` | colour temperature; both lights use their white LEDs (the main light looks the same as with the whole-device colour temperature; the ring is RGBICWW) |
| `33 05 15 02 <0-100> <mask>` | brightness of the masked segments |

Segment 0 (mask `01 00`) is the main light, segments 1-8 (mask `fe 01`) the ring. The device-wide brightness (`brightness`, the Matter level) scales both lights on
top of their own, like a master dimmer. The fan pushes its status by itself only when the
whole unit's power changes, so switching one light while the other stays lit, or any
segment write, brings no push; a status query about half a second later returns the
`aa 36` frame. Segment colour and brightness appear in no frame and stay optimistic. The
integration drives the H1310 through the same tables and entities as the Ceiling Light Pro
(`PTREAL_LIGHT_ZONE_SKUS`, `PTREAL_MAIN_PANEL_BIT`, `PTREAL_RING_MASKS`; "Main light" and
"Ring light").

#### H5089 — Smart Outlet Extender w/ Nightlight (`devices.types.socket`)

A socket that also exposes an RGB nightlight. Important for device-type detection: a `devices.types.socket` can legitimately carry a color light, so plug-exclusion logic must keep the light entity when the socket has a color capability (regression in issue #59, fixed PR #89). From `govee-...Smart Outlet Extender....json`.

```json
{
  "sku": "H5089",
  "type": "devices.types.socket",
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.color_setting", "instance": "colorRgb"},
    {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK"}
  ]
}
```

- Exclude a plug from the light platform **only when it has no color capability** — plain on/off plugs (H5080) stay switch-only; H5089 keeps its color light entity.

#### H7120/H7122/H7123/H7124 — Air Purifiers (`devices.types.air_purifier`)

Air purifiers with filter tracking and optional nightlight. From govee2mqtt #297.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.work_mode", "instance": "workMode",
     "parameters": {"dataType": "STRUCT", "fields": [
       {"fieldName": "workMode", "options": [
         {"name": "gearMode", "value": 1}, {"name": "Custom", "value": 2},
         {"name": "Auto", "value": 3}, {"name": "Sleep", "value": 5},
         {"name": "Turbo", "value": 7}
       ]},
       {"fieldName": "modeValue", "note": "gearMode: Low(1)/Medium(2)/High(3)"}
     ]}},
    {"type": "devices.capabilities.property", "instance": "filterLifetime"},
    {"type": "devices.capabilities.property", "instance": "airQuality"}
  ]
}
```

Key observations:
- **`property`** is a read-only capability type for sensor/status data (not controllable)
- H7124 has Turbo mode (value 7) — unique to larger purifiers
- H7120/H7124 add nightlight sub-pattern: `nightlightToggle` + `brightness` + `colorRgb` + `nightlightScene`
- H7122 Custom mode accepts range 1-13 (unusual)
- `filterLifetime` tracks filter replacement status
- `airQuality` provides air quality sensor readings

#### H7151 — Smart Dehumidifier Max (`devices.types.dehumidifier`)

Dehumidifier with target humidity and water tank events. From govee2mqtt #145.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.range", "instance": "humidity",
     "parameters": {"dataType": "INTEGER", "range": {"min": 30, "max": 80, "precision": 1}}},
    {"type": "devices.capabilities.work_mode", "instance": "workMode",
     "parameters": {"dataType": "STRUCT", "fields": [
       {"fieldName": "workMode", "options": [
         {"name": "gearMode", "value": 1}, {"name": "Auto", "value": 3},
         {"name": "Dryer", "value": 8}
       ]},
       {"fieldName": "modeValue", "note": "gearMode: Low/Medium/High"}
     ]}},
    {"type": "devices.capabilities.event", "instance": "waterFullEvent",
     "note": "alarmType 58: Water bucket full or removed"}
  ]
}
```

Key observations:
- `humidity` range instance for target humidity (30-80%)
- Dryer mode (value 8) — clothes drying function
- `event` capability for water tank alerts (alarmType 58)

#### H7140 — Smart Humidifier Lite (`devices.types.humidifier`)

Humidifier with 9-speed mist and full nightlight. From goveelife #6.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.work_mode", "instance": "workMode",
     "parameters": {"dataType": "STRUCT", "fields": [
       {"fieldName": "workMode", "options": [
         {"name": "Manual", "value": 1}, {"name": "Custom", "value": 2},
         {"name": "Auto", "value": 3}
       ]},
       {"fieldName": "modeValue", "note": "Manual: 9 levels (1-9)"}
     ]}},
    {"type": "devices.capabilities.range", "instance": "humidity", "range": {"min": 40, "max": 80}},
    {"type": "devices.capabilities.toggle", "instance": "nightlightToggle"},
    {"type": "devices.capabilities.range", "instance": "brightness"},
    {"type": "devices.capabilities.color_setting", "instance": "colorRgb"},
    {"type": "devices.capabilities.mode", "instance": "nightlightScene",
     "parameters": {"options": ["Forest", "Ocean", "Wetland", "Leisurely", "Sleep"]}},
    {"type": "devices.capabilities.event", "instance": "lackWaterEvent"}
  ]
}
```

Key observations:
- Full nightlight sub-pattern: toggle + brightness + color + scene selector
- `nightlightScene` uses `mode` capability type (not `dynamic_scene`)
- 9-speed manual mist control
- `lackWaterEvent` for low water alerts

#### H7172 — Smart Ice Maker (`devices.types.ice_maker`)

Ice maker with ice size selection and status events. From govee2mqtt #343.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.work_mode", "instance": "workMode",
     "parameters": {"dataType": "STRUCT", "fields": [
       {"fieldName": "workMode", "options": [
         {"name": "LargeIce", "value": 1}, {"name": "MediumIce", "value": 2},
         {"name": "SmallIce", "value": 3}
       ]}
     ]}},
    {"type": "devices.capabilities.event", "instance": "lackWaterEvent", "note": "alarmType 51"},
    {"type": "devices.capabilities.event", "instance": "iceFullEvent", "note": "alarmType 58"}
  ]
}
```

Key observations:
- Unique device type — ice maker
- work_mode options represent ice sizes, not speed/modes
- Two event capabilities for operational status

#### H5179 — WiFi Thermometer (`devices.types.thermometer`)

Sensor-only device with no controllable capabilities. From goveelife #6.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.property", "instance": "sensorTemperature"},
    {"type": "devices.capabilities.property", "instance": "sensorHumidity"}
  ]
}
```

#### H5140 — Smart CO2 Monitor (`devices.types.air_quality_monitor`)

Air quality monitor with CO2, temperature, and humidity sensors. From HA discussions #1410.

```json
{
  "capabilities": [
    {"type": "devices.capabilities.property", "instance": "carbonDioxideConcentration"},
    {"type": "devices.capabilities.property", "instance": "sensorTemperature"},
    {"type": "devices.capabilities.property", "instance": "sensorHumidity"}
  ]
}
```

#### H5103 / H5107 / H5109 — WiFi/BLE Thermometers (`devices.types.thermometer`)

Same capability shape as the H5179 thermometer family — detection is capability-based (`sensorTemperature` / `sensorHumidity`), not SKU-locked, so any H51xx thermometer that exposes these properties is discovered. From issues #91 (H5107), #85 (H5103), #62 (H5109).

```json
{
  "capabilities": [
    {"type": "devices.capabilities.property", "instance": "sensorTemperature", "parameters": {}},
    {"type": "devices.capabilities.property", "instance": "sensorHumidity", "parameters": {}}
  ]
}
```

Unit caveat (confirmed across #78, #85, #91): Govee's API returns the temperature in **whatever unit the device is set to in the Govee app** (often °F) and includes **no unit field**. A device reporting `sensorTemperature: 84.2` is 84.2 °F (≈ 29 °C), not Celsius. The "Temperature unit from Govee API" option (`api_temperature_unit`, added v2026.5.7) selects how raw readings are interpreted; its default is `auto` (`DEFAULT_API_TEMPERATURE_UNIT` in `const.py`). In `auto`, a heater's own STRUCT unit wins first; otherwise the account's `fahOpen` preference (BFF `deviceSettings`, §4.3b) decides whenever the account list is readable (#157); without it, SKUs in `FAHRENHEIT_REPORTING_SKUS` are converted from °F (`resolve_fahrenheit_conversion` in `const.py`, used by `sensor.py`). `fahrenheit` always converts and `celsius` never does. BFF `lastDeviceData` readings are already °C and are never converted. `FAHRENHEIT_REPORTING_SKUS` covers **H5053, H5075, H5100, H5102, H5103, H5105, H5106, H5107, H5108, H5109, H5110, H5111, H5140, H5171, H5179, H5220, H5310, H717A, HS5106, HS5108** (H5102 #209, H5107 #91).

#### H5059 — Water Leak Sensor (`devices.types.sensor`)

Standalone leak sensor returned by the Developer (API-key) endpoint. Leak state is exposed as an `event` capability, **not** a `property` — there is no pollable boolean; the `eventState.options` enumerate the possible states. From issue #87.

```json
{
  "sku": "H5059",
  "type": "devices.types.sensor",
  "capabilities": [
    {
      "type": "devices.capabilities.event",
      "instance": "bodyAppearedEvent",
      "alarmType": 1,
      "eventState": {
        "options": [
          {"name": "LEAKED",    "value": 1, "probesState": {"top": 1, "bot": 1}},
          {"name": "UN_LEAKED", "value": 2, "probesState": {"top": 0, "bot": 0}}
        ]
      }
    }
  ]
}
```

- `bodyAppearedEvent` value `1` = LEAKED, `2` = UN_LEAKED → maps to a `binary_sensor` device_class `moisture`.
- `probesState.top` / `probesState.bot` report per-probe state (`1` = water present, `0` = clear). For SKUs in `LEAK_DUAL_PROBE_SKUS` (H5059) the integration adds separate upper-probe and lower-probe binary sensors beside the aggregate one (`binary_sensor.py`, #224).
- Device IDs use the extended 16-octet form (e.g. `03:4E:CE:6D:FF:FF:FF:12:FF:FF:00:33:FF:FF:00:4C`).

##### Runtime leak delivery — hub `multiSync` packet (issue #87)

The Developer-API `event` capability above is only the **definition**. Live leak state does **not** arrive via the state poll — it is pushed over AWS IoT MQTT as a `multiSync` message from the **hub** (H5043/H5044), carrying BLE-format sensor packets (base64) in `op.command[]`. Each packet is 20 bytes:

| Byte | Meaning |
|------|---------|
| `0` | `0xEE` — sensor-report header |
| `1` | event type: `0x34` = leak/dry, `0x32` = button press |
| `2` | sensor slot (`sno`) on the hub — keys the `(hub, slot) → sensor` map |
| `5` | battery % (e.g. `0x64` = 100). **NOT the wet flag** — legacy decoders misread this byte |
| `13` | upper probe (`0x01` = wet, `0x00` = dry) |
| `14` | lower probe (`0x01` = wet, `0x00` = dry) |
| `15` | `0x03` separator |
| `16` | aggregate wet flag (`0x01` = wet) |

Wet decode (leak sensors must never under-report):

```python
is_wet = raw[5] == 0x01 or (len(raw) >= 17 and (raw[14] == 0x01 or raw[16] == 0x01))
```

- **H5059** reports wet in bytes `14`/`16`; earlier SKUs (H5058) were decoded off byte `5`. The OR keeps both working. Bytes `13`/`14` also feed the per-probe `upper_probe_wet` / `lower_probe_wet` values (`api/mqtt.py`, #224).
- Button-press packets (`0x32`) encode the sensor MAC in bytes `2..9` **reverse byte order**, not a slot number.
- The `(hub, sno) → sensor_id` map is built from the account/BFF device list; a sensor whose SKU is absent from `LEAK_SENSOR_SKUS` is dropped before the map is built, so its events log as "unknown sensor". Supported SKUs: `H5058`, `H5054`, `H5055`, `H5059`; hubs: `H5043`, `H5044`.
- Full derivation: `docs/_research/2026-06-04_h5059-h5044-leak-sensor-support.md`.

#### H5054 — Water Detector (NOT in Developer API)

The H5054 water detector is **not returned by the Developer API** (the API-key `/user/devices` endpoint), so it never appears via the standard path. It is exposed through the **app/account API** (same path the H5058 leak sensor uses). Confirmed in issue #62: a full integration diagnostics dump omitted the user's H5054s entirely, while their Homebridge account-based client enumerated all 10.

- Account-API device IDs use a colon-less hex form: `DABFC0D6A5FE000DB6`.
- Supported with an account login: discovered from the BFF account list (it is in `LEAK_SENSOR_SKUS`, `models/device.py`), and its leak trips are read from the account `warnMessage` history on a dedicated poll (`water_detector_poll_interval`, default 120 s; #62).

#### H5127 — mmWave WiFi Presence Sensor (`devices.types.sensor`)

The H5127 presence sensor **reuses the same `bodyAppearedEvent` event capability** the H5054/H5059 water detectors use — `bodyAppearedEvent` is a generic "body appeared in range" event, not leak-specific. Its Developer-API capability carries `alarmType: 50` with `eventState.options` of Presence(1)/Absence(2):

```json
{
  "sku": "H5127",
  "type": "devices.types.sensor",
  "capabilities": [
    {
      "type": "devices.capabilities.event",
      "instance": "bodyAppearedEvent",
      "alarmType": 50,
      "eventState": { "options": [ {"name": "Presence", "value": 1}, {"name": "Absence", "value": 2} ] }
    }
  ]
}
```

- **Detection must be SKU-locked**, not shape-based. The H5054/H5059 leak sensors advertise the *same* `{1, 2}` option values (leak uses `alarmType: 1` with LEAKED(1)/UN_LEAKED(2), see H5059 above). Keying presence-vs-leak on the option shape mis-classified real H5054s as presence sensors and stripped their Water Leak entity (regression in v2026.6.24 → fixed v2026.6.25 by locking to `PRESENCE_SENSOR_SKUS = {"H5127"}`). `alarmType` (50 vs 1) is a secondary discriminator but not every leak SKU's `alarmType` is catalogued, so SKU is authoritative.
- **Live presence is MQTT-only.** The `/device/state` poll returns only `online`; present/absent arrives as `state.triSta` (`1`/`0`) in the `cmd: "status"` push — see §3.5. Maps to a `binary_sensor` device_class `occupancy`.
- BFF census: direct-WiFi device (`in_leak_sensor_skus=false`, `in_leak_hub_skus=false`, `has_sno=false`, `has_gateway_info=false`) — no hub, no LoRa.

#### H5106 — Air Quality Monitor (`devices.types.thermometer`)

Reports `devices.types.thermometer` (not `air_quality_monitor` like the H5140). Three read-only property capabilities:

```json
[
  {"type": "devices.capabilities.property", "instance": "sensorTemperature", "parameters": {}},
  {"type": "devices.capabilities.property", "instance": "sensorHumidity", "parameters": {}},
  {"type": "devices.capabilities.property", "instance": "airQuality", "parameters": {}}
]
```

- `sensorTemperature` is a **plain Fahrenheit float** (e.g. `73.76` = ~23 °C), *not* centi-encoded; `sensorHumidity` is a plain percent. The SKU must be on the Fahrenheit auto-convert list (#116, same class as #115).
- `airQuality` is a **coarse air-quality index** (AQI-style, observed values 1–2), **not** a PM2.5 µg/m³ measurement — surfaced as a numeric AQI-device-class sensor. The Developer API exposes no real PM2.5 for this model.
- **AWS IoT push (#200).** With an account login, PM2.5 and a fresher temperature/humidity pair are decoded from the AWS IoT push frames (`PM25_FRAME_SKUS`, `models/device.py`). The coordinator keeps the last pushed PM2.5 across Developer polls, which have no field for it.
- BFF `deviceSettings` reports a **phantom `battery: 100`** (mains-powered) → battery suppressed by SKU (#114).

#### H7150 / H7152 — Smart Dehumidifier (`devices.types.dehumidifier`)

```json
{
  "sku": "H7150",
  "capabilities": [
    {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
    {"type": "devices.capabilities.range", "instance": "humidity", "parameters": {"unit": "unit.percent", "dataType": "INTEGER", "range": {"min": 30, "max": 80, "precision": 1}}},
    {"type": "devices.capabilities.work_mode", "instance": "workMode", "parameters": {"dataType": "STRUCT", "fields": [
      {"fieldName": "workMode", "dataType": "ENUM", "options": [{"name": "gearMode", "value": 1}, {"name": "Auto", "value": 3}, {"name": "Dryer", "value": 8}]},
      {"fieldName": "modeValue", "options": [{"name": "gearMode", "options": [{"name": "Low", "value": 1}, {"name": "Medium", "value": 2}, {"name": "High", "value": 3}]}, {"name": "Auto", "range": {"min": 30, "max": 80}}, {"name": "Dryer", "value": 0}]}
    ]}},
    {"type": "devices.capabilities.event", "instance": "waterFullEvent", "alarmType": 58,
     "eventState": {"options": [{"name": "waterFull", "value": 1, "message": "Water bucket is full or has been pulled out"}]}}
  ]
}
```

- **Target humidity lives in the Auto-mode `modeValue`.** `workMode` is a STRUCT `{workMode ENUM, modeValue}`. gearMode `modeValue` is the fan gear (Low 1 / Medium 2 / High 3 — the **H7150 omits Medium**). The humidity setpoint is the Auto `modeValue`, but its advertised range is **model-dependent**: the **H7150** allows a settable `30–80`, while the **H7151/H7152 pin Auto to a fixed `80` (range `min:80, max:80`)**. Either way the `/device/state` poll returns `modeValue: 0` for Auto — Govee doesn't populate the current Auto setpoint — so `configured_humidity` reads null/0 (reporter #118 on an H7150 saw `workMode 3 / modeValue 0`). This exact "Auto → modeValue 0, HA number expects 80" mismatch is independently reproduced in govee2mqtt #413.
- **`waterFullEvent` is a push-only event** (`alarmType 58`, `eventState.options[].value 1` = "Water bucket is full or has been pulled out"). It is absent from the `/device/state` poll. Tank-full state comes from the **OpenAPI event push** of `waterFullEvent` (§13.7): a value-1 event latches a `binary_sensor` (device_class `problem`) until the Clear Water Alert button, because Govee never sends a cleared event (#118). The H7150 is the exception: its AWS IoT `aa 17` frame carries the bucket switch as a live level (below), which ends the latch by itself. Once a frame has been seen, an event that repeats its value does not restamp `changed_at`; a late event that contradicts it still applies and shows until the unit's next status push (the re-query interval, 5 min by default). BFF `deviceSettings.waterFull` was used at first but turned out to be the app's "Full Bucket Alert" setting, not tank state.
- The `range`/`humidity` `state.value` comes back as an **empty string `""`** in the poll, and there is **no `sensorTemperature` / `sensorHumidity` capability at all** on these dehumidifiers — confirmed in govee2mqtt #413 too (`"instance":"humidity","state":{"value":""}`, "reports humidity only via Bluetooth").
- Cross-validated 2026-06-30 against the **goveelife** real-device fixtures (`h7150_2024-08-12.json`, `h7151_2025-06-01.json`) and **govee2mqtt** issues #413 / #145 — see `docs/_research/2026-06-30_30day-issue-sweep.md`.
- **H7152 live temperature + humidity, reverse-engineered 2026-09-10/11, issue #114 follow-up.** Despite the above, the Govee app *does* show a live temperature/humidity reading for the H7152 — remotely, off the local network, ruling out a direct BLE-only read. It arrives over the AWS IoT status push's BLE-format `op.command` frames instead, the same channel `waterFullEvent`-adjacent state rides:
  - **Temperature + humidity (`aa 10 81` frame), bytes 3-5.** This is the app's own BLE status frame (opcode `0x10`, sub-type `0x81`, decoded app-side into a `ThermometerInfo`), and bytes 3-5 are a single big-endian 3-byte packed value — temperature and humidity each ×10 and concatenated:
    ```
    raw = (frame[3] << 16) | (frame[4] << 8) | frame[5]
    temperature_c = (raw // 1000) / 10.0
    humidity_pct  = (raw %  1000) / 10.0
    ```
    Confirmed against real capture pairs spanning 20.9–22.4°C with **zero residual error** against the app's own displayed temperature and humidity alike — an exact decode, not a fit. Byte 3 is part of the packed value, not a fixed header byte — every captured sample happens to fall in the ~19.7–26.2°C band where that byte reads `0x03`, so the frame is matched on the 3-byte `aa 10 <sub-type>` prefix alone (matching frame[3] too would silently stop decoding outside that band). Originally SKU-locked to the H7152; the tank-only **H7151** shares the layout (#283), both as `aa 10 81`. The **H7150** sends the same packed value as `aa 10 01` (sub-type `0x01`), e.g. `aa1001034a0e…` = 21.5 °C / 56.6 % beside a room sensor at 22.7 °C / 55–57 %. Decoding is gated by `FRAME_CLIMATE_DEHUMIDIFIER_SUBTYPES = {H7152: 0x81, H7151: 0x81, H7150: 0x01}` (`models/device.py`), which also gives the decoder each SKU's sub-type, separate from `PUMP_DEHUMIDIFIER_SKUS` (H7152 only: pump fault and hose mode).
- **H7150 bucket switch (`aa 17` byte 5), captured live.** With `govee.request_status` bursts every 10 s while the bucket was pulled for ~76 s, byte 5 of the `aa 17` frame went `00` → `01` → `00` (checksum `bc` → `bd` → `bc`) and nothing else changed in any frame. `0x01` = bucket full or pulled out, `0x00` = in place. Every H7150 capture reads `aa 17 01`; the H7152's pump-fault frame is `aa 17 00` with another layout, so the decoder requires byte 2 = `01`. It is a live level flag, so on the H7150 (`TANK_FRAME_DEHUMIDIFIER_SKUS`) it sets and clears the Water tank sensor on every status push, independent of the OpenAPI `waterFullEvent`, which on that account had not arrived for 12 days and did not arrive during the test. Confirmed on a real fill with the bucket in place: byte 5 stayed `01` across 16 status pushes (81 min) until the bucket was emptied, while the unit's own humidity climbed 57.4 → 69.6 %. The unit also sends a status push on its own as soon as the switch changes, so the flag lands within seconds; the `waterFullEvent` for that fill arrived 2 s after it.

#### H5310 — Smart Thermometer P2 / Pool Thermometer (`devices.types.thermometer`, gateway-bridged)

Battery thermo-hygrometer that reaches the cloud through an **H5044 gateway**; not returned by the Developer API for some accounts (surfaces via BFF). Only `sensorTemperature` + `sensorHumidity` property capabilities.

- **Extended 16-octet device id** (`03:55:01:25:00:00:00:0B:FF:FF:00:41:FF:FF:00:33`), not the standard 8-octet Govee MAC — relevant to id parsing.
- The pool probe is **temperature-only**: `sensorHumidity` comes back as `655.35` (= `0xFFFF / 100`, a "no-data" sentinel). Treat the sentinel as unavailable rather than a real 655% reading (#100).
- Rides the gateway with **no direct MQTT topic** (`device_topic_count=0`); the H5044 pushes 20-byte `ee34…` multi-sync frames. Richer cached state (`tem`/`hum`/`avgDay…`) is in BFF `lastDeviceData`.

##### Thermo `ee34` frame layout — decoded (issues #151, #157)

An H5044 bridging an H5310 pushes an `ee34` frame every ~10 minutes (some
accounts see one per hour, at hh:56). These frames are the **origin** of the
reading everything else mirrors: the cloud copy in BFF `lastDeviceData` lands
5–7 minutes later, and for some accounts Govee never fills it at all, leaving a
gateway-bridged H5310 with no reading source whatsoever (#151).

On one account (#353, H5044 firmware 1.04.11) the frames stopped on 26 Sep 2026
and the cloud copy did not. A router capture there showed the gateway holding a
connection to AWS IoT and sending one 453-byte packet near its hourly slot,
while the account topic received nothing, and a separate HTTPS upload just before
the cloud reading changed. Another account still got `ee34` frames that week.
`govee.request_status` on the gateway, or on a sensor behind it, publishes the
status query to the gateway's topic. Whether AWS IoT allows that is not known; a
refusal drops the session and shows in the diagnostics as a status query strike.

```
ee 34 00 08 00 64 29 15 c2 6a 7e ca 3c 89 ba cc ff 80 00 2a
└──┬──┘ │  │  │  └──┬──┘ └────┬────┘ │  └────┬────┘ └─┬─┘ │
 header │  │  │   per-dev   epoch ts   │    per-dev    ?  cksum
        │  │  battery              temperature
        │  sub-device class
        slot (sno)
```

| Byte | Finding |
|------|---------|
| `0-1` | `0xEE 0x34` header — shared with leak reports |
| `2` | Slot (`sno`) of the sub-device on the gateway |
| `3` | **Sub-device class: `0x02` = leak sensor, `0x08` = thermometer.** The only byte separating the two frame types |
| `4-5` | `00 64` — byte 5 is battery %, same slot both frame types use |
| `6-8` | Per-device constants; byte `8` varies without tracking temperature |
| `9-12` | **Big-endian Unix epoch seconds.** Within 3 s of receive time across all 44 frames of the #151 capture |
| `13` | **Temperature, low byte** |
| `14` | Low two bits = temperature bits 8-9; the upper bits are per-device and ignored. **`T[°C] = (b13 + 256 × (b14 & 0x03)) / 10 − 40`** |
| `15-18` | Per-device constants (`cc ff 80 00` here, `cc ff 20 00` on the #157 unit) |
| `19` | Checksum (XOR-style, varies with payload) |

**How byte 13 was settled.** @Araknus13 paired 30 on-the-hour frames against
their own logged cloud history for the same probe — pool water, 24.4–29.5 °C
over 31 hours. Least squares gives `T = 0.10010 * b13 + 11.1647`, i.e. exactly
0.1 °C per count, reproducing every point within 0.1 K. The two candidates from
#157's single-labelled-point capture miss the same data by 19.3 K (`°F + 113`)
and 38.1 K (`°C + 170`); they had looked indistinguishable only because they
intersect at 31.25 °C = 88.25 °F, right where that lone 88.34 °F reading sat.
The formula independently reproduces that #157 point from a different account.

**Byte 14 carries the high bits.** The fit's `+11.2` is exact under
`(b13 + 256 × (b14 & 0x03)) / 10 − 40`: `0xBA & 0x03 = 0b10` gives
`512 − 400 = 112`. Rollovers confirm it: at the upper end byte 13 went
`0xFF → 0x00` while byte 14 went `0x82 → 0x83` (36.7 → 36.8 °C); at the lower
end, below 11.2 °C, byte 13 went `0x04 → 0xFE` while byte 14 borrowed
`0xBA → 0xB9` (11.6 → 11.0 °C). So `0x00` and `0xFF` in byte 13 are valid
temperatures, not no-data markers, and there is no sentinel
(`THERMO_TEMP_OFFSET_C` / `THERMO_TEMP_SCALE` in `api/mqtt.py`).

**Implementation.** `_decode_thermo_frame` in `api/mqtt.py` diverts byte-3
`0x08` frames ahead of the leak branch — leak decoding stays the default for
every other sub-device class, so an unknown leak SKU can never be silenced by
the discrimination. `coordinator._handle_thermo_frame` routes the reading via
`(gateway, sno) → device_id` and normalizes the decoded °C into the unit the
entity reads back, so the frame path coexists with the Developer poll instead
of claiming ownership of the device.

#### H616C — LED Strip (NOT yet in Developer API backend)

Confirmed via Govee support (#122): the **H616C is not wired into Govee's Developer API backend** as of mid-2026 — it returns no device entry, so the integration cannot discover or control it regardless of code. Govee indicated backend support arrives with app **v7.5.3**. No integration change is possible until Govee enables the SKU server-side.

Key observations for sensor devices:
- **Sensor-only pattern**: only `property` capabilities (thermometers, CO2) or `event` capabilities (leak), no controllable capabilities
- `property` instances are read-only — report values but cannot be commanded
- `event` instances carry no pollable state — react to the pushed event / `eventState.options` enum
- Some sensor-only SKUs (H5054) are absent from the Developer API and need the account API

### 8.7 Appliance Capability Patterns

Non-light devices follow consistent patterns:

| Pattern | Capabilities | Example Devices |
|---------|-------------|-----------------|
| **Appliance** | `on_off` + `work_mode` (STRUCT) + optional `event`/`range` | Fans, purifiers, humidifiers, ice makers |
| **Sensor-only** | `property` instances only (read-only) | Thermometers, CO2 monitors |
| **Nightlight sub-pattern** | `nightlightToggle` + `brightness` + `colorRgb` + `nightlightScene` | H7120, H7124, H7140 (embedded in appliance) |

### 8.8 DreamView vs Camera-based Video Sync

| Feature | DreamView (HDMI) | Camera Video Sync |
|---------|-----------------|-------------------|
| **Mechanism** | Hardware HDMI passthrough | Phone/device camera |
| **API capability** | `dreamViewToggle` | Not exposed |
| **Cloud controllable** | Yes | No (BLE only) |
| **Example devices** | HDMI sync boxes | H6099, TV backlights |

Devices with hardware HDMI passthrough expose `dreamViewToggle` via the cloud API. Camera-based video sync is a local feature controlled via BLE/the Govee app and cannot be toggled through the API.

---

### 9.7 Models from submitted diagnostics (2026-03 → 2026-11)

Capability lists below are as the Developer API `/user/devices` returned them in diagnostics attached to the referenced issues (parameters abbreviated to options, ranges and segment sizes; `dataType`/`required` dropped). Readback notes are from the same captures' `/device/state`. Models already covered above are not repeated; the full per-model table including account-list data is in [`device-catalog.md`](device-catalog.md).


**Lights**


#### H1250 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 16}, "elementRange": {"min": 0, "max": 15}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 16}, "elementRange": {"min": 0, "max": 15}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "backgroundLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "mainLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `backgroundLightToggle`, `diyScene`, `gradientToggle`, `lightScene`, `mainLightToggle`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 16 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push seen: acknowledgement only (`result`).
- Seen in #131.


#### H1270 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot", "parameters": {"options": [{"name": "Work", "value": 4118470}]}},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Ripple", "value": 0}, {"name": "Gridding", "value": 1}, {"name": "Flame", "value": 2}, {"name": "Sky", "value": 3}, {"name": "Color Painting", "value": 4}, {"name": "Sprouting", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "Disassociate", "value": 7}, {"name": "Floating Mist", "value": 8}, {"name": "Separation", "value": 9}, {"name": "Meteor shower", "value": 10}, {"name": "Flexing", "value": 11}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 12}, "elementRange": {"min": 0, "max": 11}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 12}, "elementRange": {"min": 0, "max": 11}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "backgroundLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "mainLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `backgroundLightToggle`, `diyScene`, `gradientToggle`, `lightScene`, `mainLightToggle`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 12 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push seen: acknowledgement only (`result`).
- Seen in #131.


#### H1370 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.mode", "instance": "fanSpeedMode", "parameters": {"options": [{"name": "Speed 1", "value": 1}, {"name": "Speed 2", "value": 2}, {"name": "Speed 3", "value": 3}, {"name": "Speed 4", "value": 4}, {"name": "Speed 5", "value": 5}, {"name": "Speed 6", "value": 6}, {"name": "Speed 7", "value": 7}, {"name": "Speed 8", "value": 8}, {"name": "Speed 9", "value": 9}, {"name": "Speed 10", "value": 10}, {"name": "Speed 11", "value": 11}, {"name": "Speed 12", "value": 12}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 14}, "elementRange": {"min": 0, "max": 13}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 14}, "elementRange": {"min": 0, "max": 13}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "backgroundLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "fanOscillateToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "fanToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "mainLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "reverseAirflowToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `backgroundLightToggle`, `diyScene`, `fanOscillateToggle`, `fanSpeedMode`, `fanToggle`, `lightScene`, `mainLightToggle`, `reverseAirflowToggle`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 14 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `subDevices`, `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys: `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `sta`, `wifiFuncList`.
- Seen in #105, #114.


#### H14C0 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `lightScene`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #131.


#### H1A42 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 1000, "max": 10000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Rhythm", "value": 1}, {"name": "Spectrum", "value": 2}, {"name": "Rolling", "value": 3}, {"name": "Separation", "value": 4}, {"name": "Hopping", "value": 5}, {"name": "Piano Keys", "value": 6}, {"name": "Fountain", "value": 7}, {"name": "Day and Night", "value": 8}, {"name": "Sprouting", "value": 9}, {"name": "Shiny", "value": 10}, {"name": "Splash", "value": 11}, {"name": "Orbit", "value": 12}, {"name": "UFO", "value": 13}, {"name": "Spring", "value": 14}, {"name": "Luminous", "value": 15}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Account (BFF) list: present — model-specific `deviceSettings` keys `segmentCount`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `result`, `sta`, `wifiFuncList`; `op.command` frame headers `aa05`, `aa11`, `aa12`, `aa23`, `aa40`, `aa41`, `aaa5`, `aaf1`.
- Seen in #261.


#### H6008 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`.
- Account (BFF) list: present — `deviceSettings` has `subDevices`, `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #131, #150, #158.


#### H6010 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #150.


#### H601A (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys: `color`, `colorTemInKelvin`.
- Seen in #131.


#### H601F (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 7}, "elementRange": {"min": 0, "max": 6}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 7}, "elementRange": {"min": 0, "max": 6}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 7 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys: `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `sta`.
- Seen in #159.


#### H6022 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 5}, {"name": "Rhythm", "value": 3}, {"name": "Spectrum", "value": 6}, {"name": "Rolling", "value": 4}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`, `musicMode`, `segmentedColorRgb`, `snapshot`.
- Segments: 15 (`size.max` and `elementRange` agree).
- Rejected: `musicMode={"musicMode": 1, "sensitivity": 44, "autoColor": 1} -> HTTP 200 Parameter value out of range`.
- Rejected: `musicMode={"musicMode": 1, "sensitivity": 50, "autoColor": 1} -> HTTP 200 Parameter value out of range`.
- Rejected: `musicMode={"musicMode": 1, "sensitivity": 77, "autoColor": 1} -> HTTP 200 Parameter value out of range`.
- Rejected: `musicMode={"musicMode": 1, "sensitivity": 78, "autoColor": 1} -> HTTP 200 Parameter value out of range`.
- Rejected: `musicMode={"musicMode": 1, "sensitivity": 79, "autoColor": 1} -> HTTP 200 Parameter value out of range`.
- Seen in #72, #186.


#### H6046 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Vivid", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Strike", "value": 3}, {"name": "Vibrate", "value": 4}, {"name": "Beat", "value": 5}, {"name": "Torch", "value": 6}, {"name": "RainbowCircle", "value": 7}, {"name": "Shiny", "value": 8}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Earlier captures (#126) had it in the account list only; the 2026-05 → 2026-11 captures show the Developer API returning it.
- Account (BFF) list: present; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `result`; `op.command` frame headers `aa05`, `aa11`, `aa12`, `aa23`, `aa33`, `aaa5`.
- Seen in #126, #241.


#### H6052 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Spectrum", "value": 1}, {"name": "Vibrate", "value": 2}, {"name": "Energic", "value": 3}, {"name": "Rhythm", "value": 4}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Account (BFF) list: present; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `result`; `op.command` frame headers `aa05`, `aa11`, `aa12`, `aa23`.
- Seen in #241.


#### H6054 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Vivid", "value": 0}, {"name": "Strike", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Vibrate", "value": 3}, {"name": "Beat", "value": 4}, {"name": "Torch", "value": 5}, {"name": "RainbowCircle", "value": 6}, {"name": "Shiny", "value": 7}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `lightScene`, `musicMode`, `snapshot`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push seen: acknowledgement only (`result`).
- Seen in #158.


#### H605A (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Rhythm", "value": 1}, {"name": "Windmill", "value": 2}, {"name": "Hooray", "value": 3}, {"name": "Sprouting", "value": 4}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 24}, "elementRange": {"min": 0, "max": 23}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 24}, "elementRange": {"min": 0, "max": 23}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "backLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "leftLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "rightLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `backLightToggle`, `diyScene`, `dreamViewToggle`, `gradientToggle`, `leftLightToggle`, `lightScene`, `musicMode`, `rightLightToggle`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 24 (`size.max` and `elementRange` agree).
- Seen in #85, #99.


#### H6061 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Calm", "value": 0}, {"name": "Dynamic", "value": 1}, {"name": "Energic", "value": 2}, {"name": "Hopping", "value": 3}, {"name": "Stacking", "value": 4}, {"name": "Rippling", "value": 5}, {"name": "Swiping", "value": 6}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 21}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 21}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Segments: `elementRange` 0–14 but `size.max` 21 — the count is clamped to 15 (see §13.6).
- Seen in #72.


#### H6072 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Dynamic", "value": 1}, {"name": "Calm", "value": 2}, {"name": "Bounce", "value": 3}, {"name": "Hopping", "value": 4}, {"name": "Strike", "value": 5}, {"name": "Vibrate", "value": 6}, {"name": "Skittles", "value": 7}, {"name": "Torch", "value": 8}, {"name": "CandyCrush", "value": 9}, {"name": "Fusion", "value": 10}, {"name": "Luminous", "value": 11}, {"name": "Separation", "value": 12}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 8}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 8}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Segments: `elementRange` 0–14 but `size.max` 8 — the count is clamped to 8 (see §13.6).
- Seen in #60.


#### H6076 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2200, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Dynamic", "value": 1}, {"name": "Calm", "value": 2}, {"name": "Bounce", "value": 3}, {"name": "Hopping", "value": 4}, {"name": "Strike", "value": 5}, {"name": "Vibrate", "value": 6}, {"name": "Skittles", "value": 7}, {"name": "Torch", "value": 8}, {"name": "CandyCrush", "value": 9}, {"name": "Fusion", "value": 10}, {"name": "Luminous", "value": 11}, {"name": "Separation", "value": 12}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 7}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 7}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: `elementRange` 0–14 but `size.max` 7 — the count is clamped to 7 (see §13.6).
- Seen in #60, #104.
- Direct BLE, plaintext, characteristic `…2b11` (#385; hardware 3.01.01, firmware 1.04.08): power `33 01 00/01` and brightness `33 04 <1-100>` confirmed by `aa 01` / `aa 04` read-back; values above 100 are ignored. Colour needs the segmented frame `33 05 15 01 RR GG BB 00 00 00 00 00 FF 7F` (checked by eye); `33 05 02` is ignored. The lamp answers `33 xx 00` even to frames it ignores, so that reply proves nothing.
- BLE advertisement: name `Govee_H6076_XXXX`, manufacturer data `0x8802` = `ec 00 01 01 <power>`. It changes only with the power state, so the SKU is in `BLE_STATIC_ADVERT_SKUS`. Colour temperature and single segments are untested over BLE.


#### H607C (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2200, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Touching", "value": 0}, {"name": "Rhythm", "value": 1}, {"name": "Hopping", "value": 2}, {"name": "Blend", "value": 3}, {"name": "Luminous", "value": 4}, {"name": "Fantasy", "value": 5}, {"name": "Stippling", "value": 6}, {"name": "Splash", "value": 7}, {"name": "Spring", "value": 8}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 16}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 16}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "baseLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "pillarLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `baseLightToggle`, `diyScene`, `dreamViewToggle`, `gradientToggle`, `lightScene`, `musicMode`, `pillarLightToggle`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: `elementRange` 0–14 but `size.max` 16; the integration clamps to 16.
- Account (BFF) list: present — model-specific `deviceSettings` keys `dspVersionSoft`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `result`, `sta`; `op.command` frame headers `aa05`, `aa07`, `aa11`, `aa12`, `aa23`, `aa41`, `aaa4`, `aaa5`.
- Seen in #241, #306.

##### Music DreamView sync-centre frames (reporter-captured, issue #304; not implemented)

Android HCI capture of the Govee Home app driving an H607C as the Music DreamView sync centre (multi-device group sync, not the standalone `33 05 13` music mode). Reproduced through `govee.send_raw_ptreal`; visual verification of every effect is not claimed, and the integration does not implement these frames.

Effect select, 20 bytes, `CC` = XOR of the first 19:

```
33 60 02 GG II 00 VV SS 00 00 00 00 00 00 00 00 00 00 00 CC
```

| Byte | Meaning |
|---|---|
| `GG` | Group: `01` Lighting Show, `02` Carnival |
| `II` | Effect id (below) |
| `VV` | Variant: `00` Dynamic, `01` Soft, where the app offers it |
| `SS` | Sensitivity, `64` = 100 (captured default) |

| Group | Ids | Effects | Variants |
|---|---|---|---|
| Lighting Show | `00`-`03` | Rhythm, Sprouting, Shiny, Beat | Dynamic, Soft |
| Lighting Show | `04`-`0B` | Waves, Spectrum, Rolling, Starlight, Piano Keys, Jumping, Luminous, Hopping | single |
| Carnival | `20`-`29` | Brilliant, Pulsate, Dazzle, Fascination, Aspiring, Cadence, Revel, Fluctuate, Funny, Shimmer | Dynamic, Soft |

12 Lighting Show + 10 Carnival effects, 36 selectable combinations. Example (Rhythm, Dynamic): `33 60 02 01 00 00 00 64 00×11 34`.

Eight-colour palette: 24 bytes of RGB split over two frames, `A3 00 01 02 51 08 <13 RGB bytes> <XOR>` then `A3 FF <11 RGB bytes> 00×6 <XOR>`. Fewer than eight colours are repeated by the reporter's automation to fill the slots (not confirmed as the app's behaviour). Carnival effects may also need extra `A3 00 01 02 55 02 …` configuration frames before the select frame; the reporter has the full mapping.



#### H6088 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Shiny", "value": 1}, {"name": "Luminous", "value": 2}, {"name": "Rolling", "value": 3}, {"name": "HeartBeating", "value": 4}, {"name": "Hopping", "value": 5}, {"name": "PianoKeys", "value": 6}, {"name": "Waves", "value": 7}, {"name": "Colorful", "value": 8}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 6}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 6}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`.
- Segments: `elementRange` 0–14 but `size.max` 6; the integration clamps to 6. Masked ptReal frames (color `33 05 15 01 …`, brightness `33 05 15 02 …`, bit i = segment i) work on hardware, several per message, over LAN and AWS IoT (`PTREAL_BATCH_SEGMENT_SKUS`).
- Account (BFF) list: present — model-specific `deviceSettings` keys `spec`; `lastDeviceData` keys `online`.
- Seen in #203.


#### H6095 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`, `snapshot`.
- Account (BFF) list: present — `deviceSettings` has `subDevices`, `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys: `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `sta`.
- LAN API reachable in at least one capture.
- Seen in #175.


#### H6097 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Rhythm", "value": 1}, {"name": "Spectrum", "value": 2}, {"name": "Rolling", "value": 3}, {"name": "Separation", "value": 4}, {"name": "Hopping", "value": 5}, {"name": "PianoKeys", "value": 6}, {"name": "Fountain", "value": 7}, {"name": "DayAndNight", "value": 8}, {"name": "Sprouting", "value": 9}, {"name": "Shiny", "value": 10}, {"name": "Energic", "value": 11}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 14}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 14}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Segments: `elementRange` 0–14 but `size.max` 14 — the count is clamped to 14 (see §13.6).
- Seen in #85.


#### H60A1 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2200, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 13}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 13}, "elementRange": {"min": 0, "max": 12}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: `elementRange` 0–14 but `size.max` 13 — the count is clamped to 13 (see §13.6).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #85, #104, #114.


#### H60A6 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.toggle", "instance": "backgroundLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "mainLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `backgroundLightToggle`, `diyScene`, `lightScene`, `mainLightToggle`, `snapshot`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push seen: acknowledgement only (`result`).
- LAN API reachable in at least one capture.
- Seen in #127, #159.


#### H60B0 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "DIY", "value": 0}, {"name": "Stippling", "value": 1}, {"name": "Hopping", "value": 2}, {"name": "Flowing Light", "value": 3}, {"name": "Luminous", "value": 4}, {"name": "Sprouting", "value": 5}, {"name": "Rhythm", "value": 6}, {"name": "Shiny", "value": 7}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "bottomLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "rippleLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "sideLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `online`; `""` for `bottomLightToggle`, `brightness`, `colorRgb`, `colorTemperatureK`, `diyScene`, `dreamViewToggle`, `lightScene`, `musicMode`, `powerSwitch`, `rippleLightToggle`, `segmentedBrightness`, `segmentedColorRgb`, `sideLightToggle`, `snapshot`.
- Segments: 15 (`size.max` and `elementRange` agree); other units report 8. The segments are the side light: color `33 05 2c 02 01 R G B 00 00 <mask>` and brightness `33 05 2c 02 02 <1-100> <mask>` (2-byte mask, bit i = segment i) work on hardware, several per message (`PTREAL_BATCH_SEGMENT_SKUS`); the `33 05 15` frames do nothing.
- Seen in #83.


#### H60B2 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Stippling", "value": 0}, {"name": "Rhythm", "value": 1}, {"name": "Hopping", "value": 2}, {"name": "Colorful", "value": 3}, {"name": "Luminous", "value": 4}, {"name": "Rolling", "value": 5}, {"name": "Sprouting", "value": 6}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 3}, "elementRange": {"min": 0, "max": 2}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 3}, "elementRange": {"min": 0, "max": 2}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "light1Toggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "light2Toggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "light3Toggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `light1Toggle`, `light2Toggle`, `light3Toggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 3 (`size.max` and `elementRange` agree).
- Seen in #104.


#### H60B3 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "DIY", "value": 0}, {"name": "Stippling", "value": 1}, {"name": "Hopping", "value": 2}, {"name": "Flowing Light", "value": 3}, {"name": "Luminous", "value": 4}, {"name": "Sprouting", "value": 5}, {"name": "Rhythm", "value": 6}, {"name": "Shiny", "value": 7}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "bottomLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "nebulaLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "sideLightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `bottomLightToggle`, `brightness`, `colorRgb`, `colorTemperatureK`, `nebulaLightToggle`, `online`, `powerSwitch`, `sideLightToggle`; `""` for `diyScene`, `dreamViewToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 15 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push seen: acknowledgement only (`result`).
- Seen in #126.


#### H60C1 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Stippling", "value": 0}, {"name": "Hopping", "value": 1}, {"name": "Colorful", "value": 2}, {"name": "Luminous", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Piano Keys", "value": 5}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 3}, "elementRange": {"min": 0, "max": 2}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 3}, "elementRange": {"min": 0, "max": 2}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 3 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #131.


#### H612D (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot", "parameters": {"options": [{"name": "Matrix", "value": 2460679}]}},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Rhythm", "value": 0}, {"name": "Sprouting", "value": 1}, {"name": "Shiny", "value": 2}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 9}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 9}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 10 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys: `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `sta`.
- Seen in #159.


#### H612F (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Rhythm", "value": 0}, {"name": "Sprouting", "value": 1}, {"name": "Shiny", "value": 2}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 9}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 9}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 10 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys: `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `sta`.
- Seen in #159.


#### H6144 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot", "parameters": {"options": [{"name": "1", "value": 162729}]}},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Spectrum", "value": 1}, {"name": "Rolling", "value": 2}, {"name": "Rhythm", "value": 3}, {"name": "Separation", "value": 4}, {"name": "Hopping", "value": 5}, {"name": "PianoKeys", "value": 6}, {"name": "Fountain", "value": 7}, {"name": "DayAndNight", "value": 8}, {"name": "Sprouting", "value": 9}, {"name": "Shiny", "value": 10}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 15 (`size.max` and `elementRange` agree).
- Seen in #99.


#### H615A (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Rhythm", "value": 0}, {"name": "Sprouting", "value": 1}, {"name": "Shiny", "value": 2}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`, `musicMode`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #158.


#### H615B (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Rhythm", "value": 0}, {"name": "Sprouting", "value": 1}, {"name": "Shiny", "value": 2}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`, `musicMode`.
- LAN API reachable in at least one capture.
- Seen in #149.


#### H6163 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Spectrum", "value": 1}, {"name": "Rolling", "value": 2}, {"name": "Rhythm", "value": 3}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}}
]
```

- Seen in #60.


#### H6182 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Dynamic", "value": 1}, {"name": "Calm", "value": 2}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`.
- Segments: 15 (`size.max` and `elementRange` agree).
- Seen in #104.


#### H618A (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Spectrum", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Separation", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Fountain", "value": 8}, {"name": "DayAndNight", "value": 9}, {"name": "Sprouting", "value": 10}, {"name": "Shiny", "value": 11}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- LAN API: answered discovery in at least one capture.
- Account (BFF) list: present; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `result`; `op.command` frame headers `aa05`, `aa11`, `aa12`, `aa23`, `aa41`, `aaa5`.
- Seen in #281, #57.


#### H618E (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Spectrum", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Separation", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Fountain", "value": 8}, {"name": "DayAndNight", "value": 9}, {"name": "Sprouting", "value": 10}, {"name": "Shiny", "value": 11}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 15 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #134.


#### H618F (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Spectrum", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Separation", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Fountain", "value": 8}, {"name": "DayandNight", "value": 9}, {"name": "Sprouting", "value": 10}, {"name": "Shiny", "value": 11}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 15 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #131.


#### H6199 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Spectrum", "value": 2}, {"name": "Rolling", "value": 3}, {"name": "Rhythm", "value": 4}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Segments: 15 (`size.max` and `elementRange` agree).
- Seen in #60.


#### H619A (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Spectrum", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Separation", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Fountain", "value": 8}, {"name": "DayAndNight", "value": 9}, {"name": "Sprouting", "value": 10}, {"name": "Shiny", "value": 11}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 15 (`size.max` and `elementRange` agree).
- Seen in #104.


#### H61A0 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Spectrum", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Separation", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Fountain", "value": 8}, {"name": "DayAndNight", "value": 9}, {"name": "Sprouting", "value": 10}, {"name": "Shiny", "value": 11}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 18}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 18}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: `elementRange` 0–14 but `size.max` 18 — the count is clamped to 15 (see §13.6).
- Seen in #104.


#### H61A2 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Spectrum", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Separation", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Fountain", "value": 8}, {"name": "DayandNight", "value": 9}, {"name": "Sprouting", "value": 10}, {"name": "Shiny", "value": 11}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 15 (`size.max` and `elementRange` agree).
- Seen in #104.


#### H61B5 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Spectrum", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Separation", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Fountain", "value": 8}, {"name": "DayAndNight", "value": 9}, {"name": "Sprouting", "value": 10}, {"name": "Shiny", "value": 11}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Earlier captures (#128) had it in the account list only; the 2026-05 → 2026-11 captures show the Developer API returning it.
- Account (BFF) list: present — model-specific `deviceSettings` keys `ic_sub_1`, `ic_sub_2`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `result`, `sta`, `wifiFuncList`; `op.command` frame headers `aa05`, `aa11`, `aa12`, `aa23`, `aa40`, `aa41`, `aaa5`.
- Seen in #128, #241.


#### H61BE (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Spectrum", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Separation", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Fountain", "value": 8}, {"name": "DayandNight", "value": 9}, {"name": "Sprouting", "value": 10}, {"name": "Shiny", "value": 11}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 20}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 20}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: `elementRange` 0–14 but `size.max` 20 — the count is clamped to 15 (see §13.6).
- Seen in #83.


#### H61E1 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot", "parameters": {"options": [{"name": "Cabs - Christmas", "value": 3184326}, {"name": "Cabs - Valentines", "value": 3475534}, {"name": "Cabs - StPatricks", "value": 3658872}, {"name": "Cabs - Ordanary Time", "value": 3810570}]}},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Spectrum", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Separation", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Fountain", "value": 8}, {"name": "DayAndNight", "value": 9}, {"name": "Sprouting", "value": 10}, {"name": "Shiny", "value": 11}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 15 (`size.max` and `elementRange` agree).
- Seen in #83.


#### H61F2 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Rhythm", "value": 2}, {"name": "Spectrum", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Separation", "value": 5}, {"name": "Hopping", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Fountain", "value": 8}, {"name": "DayAndNight", "value": 9}, {"name": "Sprouting", "value": 10}, {"name": "Shiny", "value": 11}, {"name": "Splash", "value": 12}, {"name": "Orbit", "value": 13}, {"name": "UFO", "value": 14}, {"name": "Spring", "value": 15}, {"name": "Luminous", "value": 16}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 4}, "elementRange": {"min": 0, "max": 3}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 4}, "elementRange": {"min": 0, "max": 3}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 4 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys: `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `sta`.
- Seen in #159.


#### H66A1 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2200, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.movie_setting", "instance": "movieMode", "parameters": {"fields": [{"fieldName": "moveMode", "options": [{"name": {"de": "Spiel", "ja": "\u30b2\u30fc\u30e0", "en": "Game", "it": "Gioco", "fr": "Jeu", "key": "Game", "es": "Juego"}, "value": 0}]}]}},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Rhythm", "value": 1}, {"name": "Spectrum", "value": 2}, {"name": "Rolling", "value": 3}, {"name": "Separation", "value": 4}, {"name": "Hopping", "value": 5}, {"name": "Piano Keys", "value": 6}, {"name": "Fountain", "value": 7}, {"name": "Day and Night", "value": 8}, {"name": "Sprouting", "value": 9}, {"name": "Splash", "value": 10}, {"name": "Spring", "value": 11}, {"name": "Color Painting", "value": 12}, {"name": "Beat", "value": 13}, {"name": "Windmill", "value": 14}, {"name": "Flowing Light", "value": 15}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 14}, "elementRange": {"min": 0, "max": 13}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 14}, "elementRange": {"min": 0, "max": 13}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `gradientToggle`, `lightScene`, `movieMode`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 14 (`size.max` and `elementRange` agree).
- Seen in #104.


#### H6811 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "MeteorShower", "value": 1}, {"name": "Crossing", "value": 2}, {"name": "DreamColor", "value": 3}, {"name": "FloatingMist", "value": 4}, {"name": "Spectrum", "value": 5}, {"name": "FallingSand", "value": 6}, {"name": "ColorFlip", "value": 7}, {"name": "ChristmasNight", "value": 8}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Seen in #85.


#### H6840 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Meteor Shower", "value": 1}, {"name": "Crossing", "value": 2}, {"name": "Dream Color", "value": 3}, {"name": "Floating Mist", "value": 4}, {"name": "Spectrum", "value": 5}, {"name": "Separation", "value": 6}, {"name": "Cadence", "value": 7}, {"name": "Dancing Lines", "value": 8}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Seen in #60.


#### H6871 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Rhythm", "value": 1}, {"name": "Separation", "value": 2}, {"name": "Hopping", "value": 3}, {"name": "Piano Keys", "value": 4}, {"name": "Fountain", "value": 5}, {"name": "Day and Night", "value": 6}, {"name": "Flow", "value": 7}, {"name": "Spin", "value": 8}, {"name": "Blend", "value": 9}, {"name": "Spring", "value": 10}, {"name": "Ripple", "value": 11}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Account (BFF) list: present; `lastDeviceData` keys `online`.
- Seen in #306.


#### H7020 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Spectrum", "value": 2}, {"name": "Rolling", "value": 3}, {"name": "Rhythm", "value": 4}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 30}, "elementRange": {"min": 0, "max": 29}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 30}, "elementRange": {"min": 0, "max": 29}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`.
- Segments: 30 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #131.


#### H702B (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Rhythm", "value": 0}, {"name": "Sway", "value": 1}, {"name": "Flow", "value": 2}, {"name": "Star", "value": 3}, {"name": "Twinkle", "value": 4}, {"name": "Hopping", "value": 5}, {"name": "Rolling", "value": 6}, {"name": "Day and Night", "value": 7}, {"name": "Piano Keys", "value": 8}, {"name": "Separation", "value": 9}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 30}, "elementRange": {"min": 0, "max": 29}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 30}, "elementRange": {"min": 0, "max": 29}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Account (BFF) list: present — model-specific `deviceSettings` keys `segmentCount`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `result`, `sta`; `op.command` frame headers `aa05`, `aa11`, `aa12`, `aa23`, `aa40`, `aa41`.
- Seen in #281.


#### H7037 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Hopping", "value": 1}, {"name": "BouncingBall", "value": 2}, {"name": "Rhythm", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Loop", "value": 5}, {"name": "Separation", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Alternate", "value": 8}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Segments: 15 (`size.max` and `elementRange` agree).
- Seen in #85.


#### H7039 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Hopping", "value": 1}, {"name": "BouncingBall", "value": 2}, {"name": "Rhythm", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Loop", "value": 5}, {"name": "Separation", "value": 6}, {"name": "PianoKeys", "value": 7}, {"name": "Alternate", "value": 8}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 45}, "elementRange": {"min": 0, "max": 44}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 45}, "elementRange": {"min": 0, "max": 44}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 45 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #150.


#### H7045 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Cover", "value": 0}, {"name": "Flowing Light", "value": 1}, {"name": "Color Painting", "value": 2}, {"name": "Fire", "value": 3}, {"name": "Light Waves", "value": 4}, {"name": "Smudge", "value": 5}, {"name": "Rhythm", "value": 6}, {"name": "Sway", "value": 7}, {"name": "Hopping", "value": 8}, {"name": "Flow", "value": 9}, {"name": "Separation", "value": 10}, {"name": "Luminous", "value": 11}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: none captured.
- LAN API: answered discovery in at least one capture.
- Account (BFF) list: present — model-specific `deviceSettings` keys `segmentCount`, `spec`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys `result`; `op.command` frame headers `3305`, `a358`.
- Seen in #239.


#### H705A (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Shiny", "value": 2}, {"name": "HeartBeating", "value": 3}, {"name": "Hopping", "value": 4}, {"name": "Luminous", "value": 5}, {"name": "Rolling", "value": 6}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Segments: 15 (`size.max` and `elementRange` agree).
- Seen in #85.


#### H705E (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 1}, {"name": "Shiny", "value": 2}, {"name": "HeartBeating", "value": 3}, {"name": "Hopping", "value": 4}, {"name": "Luminous", "value": 5}, {"name": "Rolling", "value": 6}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 27}, "elementRange": {"min": 0, "max": 26}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 27}, "elementRange": {"min": 0, "max": 26}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Segments: 27 (`size.max` and `elementRange` agree).
- Seen in #85.


#### H7060 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 4}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 4}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}}
]
```

- Segments: `elementRange` 0–14 but `size.max` 4 — the count is clamped to 4 (see §13.6).
- Seen in #85.


#### H7068 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Rhythm", "value": 1}, {"name": "Shiny", "value": 2}, {"name": "Luminous", "value": 3}, {"name": "Hopping", "value": 4}, {"name": "Sprouting", "value": 5}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Segments: 15 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #85, #114.


#### H7070 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`, `snapshot`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #150.


#### H7073 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}}
]
```

- Readback: real values for `brightness`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`, `snapshot`.
- Account (BFF) list: present; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `result`, `sta`, `wifiFuncList`; `op.command` frame headers `aa05`, `aa11`, `aa12`, `aa23`, `aa41`, `aa42`, `ac00`, `acff`.
- Seen in #240.


#### H7076 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot", "parameters": {"options": [{"name": "standard lighting", "value": 3998000}]}},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Stippling", "value": 0}, {"name": "Rhythm", "value": 1}, {"name": "Hopping", "value": 2}, {"name": "Luminous", "value": 3}, {"name": "Beat", "value": 4}, {"name": "Heart Beat", "value": 5}, {"name": "Starlight", "value": 6}, {"name": "Separation", "value": 7}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 15}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 15 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys: `brightness`.
- LAN API reachable in at least one capture.
- Seen in #160.


#### H707C (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Rhythm", "value": 0}, {"name": "Hopping", "value": 1}, {"name": "Luminous", "value": 2}, {"name": "Beat", "value": 3}, {"name": "Touching", "value": 4}, {"name": "Fusion", "value": 5}, {"name": "Dance Stage", "value": 6}, {"name": "Overlap", "value": 7}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 24}, "elementRange": {"min": 0, "max": 23}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 24}, "elementRange": {"min": 0, "max": 23}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Segments: 24 (`size.max` and `elementRange` agree).
- Seen in #60.


#### H7086 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Rhythm", "value": 0}, {"name": "Cover", "value": 1}, {"name": "Meteor shower", "value": 2}, {"name": "Party", "value": 3}, {"name": "Smudge", "value": 4}, {"name": "Rolling", "value": 5}, {"name": "Flowing Light", "value": 6}, {"name": "Torch", "value": 7}, {"name": "Energic", "value": 8}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 4}, "elementRange": {"min": 0, "max": 3}, "elementType": "INTEGER"}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 4}, "elementRange": {"min": 0, "max": 3}, "elementType": "INTEGER"}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- LAN API: answered discovery in at least one capture.
- Account (BFF) list: present — model-specific `deviceSettings` keys `discriminator`, `manualCode`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys `brightness`, `color`, `colorTemInKelvin`, `mode`, `onOff`, `result`, `sta`, `wifiFuncList`; `op.command` frame headers `aa05`, `aa11`, `aa12`, `aa23`, `aa41`, `aaa5`.
- Seen in #239.


#### H7087 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2700, "max": 6500, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Hopping", "value": 0}, {"name": "Colorful", "value": 1}, {"name": "Waves", "value": 2}, {"name": "Piano Keys", "value": 3}, {"name": "Rolling", "value": 4}, {"name": "Luminous", "value": 5}, {"name": "Shiny", "value": 6}]}, {"unit": "unit.percent", "fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"unit": "unit.percent", "range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 3}, "elementRange": {"min": 0, "max": 2}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 3}, "elementRange": {"min": 0, "max": 2}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: 3 (`size.max` and `elementRange` agree).
- Account (BFF) list: present — model-specific `deviceSettings` keys `spec`; `lastDeviceData` keys `online`.
- Seen in #298.


#### H70B6 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Floating Mist", "value": 0}, {"name": "Spectrum", "value": 1}, {"name": "Separation", "value": 2}, {"name": "Meteor shower", "value": 3}, {"name": "Hopping", "value": 4}, {"name": "Shrink", "value": 5}, {"name": "Sound Wave", "value": 6}, {"name": "Falling Sand", "value": 7}, {"name": "Color Flip", "value": 8}, {"name": "Christmas Night", "value": 9}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Seen in #85.


#### H70C2 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Rhythm", "value": 1}, {"name": "Spectrum", "value": 2}, {"name": "Rolling", "value": 3}, {"name": "Separation", "value": 4}, {"name": "Hopping", "value": 5}, {"name": "PianoKeys", "value": 6}, {"name": "Fountain", "value": 7}, {"name": "DayAndNight", "value": 8}, {"name": "Sprouting", "value": 9}, {"name": "Shiny", "value": 10}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: `elementRange` 0–14 but `size.max` 10 — the count is clamped to 10 (see §13.6).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #150.


#### H70C4 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Rhythm", "value": 1}, {"name": "Hopping", "value": 2}, {"name": "Piano Keys", "value": 3}, {"name": "Fountain", "value": 4}, {"name": "Day and Night", "value": 5}, {"name": "Flow", "value": 6}, {"name": "Spin", "value": 7}, {"name": "Spring", "value": 8}, {"name": "Ripple", "value": 9}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: `elementRange` 0–14 but `size.max` 10 — the count is clamped to 10 (see §13.6).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #150.


#### H70C5 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Rhythm", "value": 1}, {"name": "Hopping", "value": 2}, {"name": "Piano Keys", "value": 3}, {"name": "Fountain", "value": 4}, {"name": "Day and Night", "value": 5}, {"name": "Flow", "value": 6}, {"name": "Spin", "value": 7}, {"name": "Spring", "value": 8}, {"name": "Ripple", "value": 9}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: `elementRange` 0–14 but `size.max` 10 — the count is clamped to 10 (see §13.6).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #83, #114, #150.


#### H70C9 (`devices.types.light`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.color_setting", "instance": "colorTemperatureK", "parameters": {"range": {"min": 2000, "max": 9000, "precision": 1}}},
  {"type": "devices.capabilities.dynamic_scene", "instance": "diyScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "lightScene"},
  {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot"},
  {"type": "devices.capabilities.music_setting", "instance": "musicMode", "parameters": {"fields": [{"fieldName": "musicMode", "options": [{"name": "Energic", "value": 0}, {"name": "Rhythm", "value": 1}, {"name": "Hopping", "value": 2}, {"name": "Piano Keys", "value": 3}, {"name": "Fountain", "value": 4}, {"name": "Day and Night", "value": 5}, {"name": "Flow", "value": 6}, {"name": "Spin", "value": 7}, {"name": "Spring", "value": 8}, {"name": "Ripple", "value": 9}]}, {"fieldName": "sensitivity", "range": {"min": 0, "max": 100, "precision": 1}}, {"fieldName": "autoColor", "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedBrightness", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}]}},
  {"type": "devices.capabilities.segment_color_setting", "instance": "segmentedColorRgb", "parameters": {"fields": [{"fieldName": "segment", "size": {"min": 1, "max": 10}, "elementRange": {"min": 0, "max": 14}}, {"fieldName": "rgb", "range": {"min": 0, "max": 16777215, "precision": 1}}]}},
  {"type": "devices.capabilities.toggle", "instance": "dreamViewToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.toggle", "instance": "gradientToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `brightness`, `colorRgb`, `colorTemperatureK`, `online`, `powerSwitch`; `""` for `diyScene`, `dreamViewToggle`, `gradientToggle`, `lightScene`, `musicMode`, `segmentedBrightness`, `segmentedColorRgb`, `snapshot`.
- Segments: `elementRange` 0–14 but `size.max` 10 — the count is clamped to 10 (see §13.6).
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #150.


**Plugs and sockets**


#### H5080 (`devices.types.socket`)

```json
[
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `online`, `powerSwitch`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #131, #181.


#### H5083 (`devices.types.socket`)

```json
[
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `online`, `powerSwitch`.
- Seen in #62.


**Thermometers and hygrometers**


#### H5053 (`devices.types.thermometer`)

```json
[
  {"type": "devices.capabilities.property", "instance": "sensorHumidity"},
  {"type": "devices.capabilities.property", "instance": "sensorTemperature"}
]
```

- Readback: real values for `online`, `sensorHumidity`, `sensorTemperature`.
- Seen in #173.


#### H5075 (`devices.types.thermometer`)

```json
[
  {"type": "devices.capabilities.property", "instance": "sensorHumidity"},
  {"type": "devices.capabilities.property", "instance": "sensorTemperature"}
]
```

- Readback: real values for `online`, `sensorHumidity`, `sensorTemperature`.
- Account (BFF) list: present — `deviceSettings` has `fahOpen`, `battery`, `wifiFuncList`; `lastDeviceData` keys `avgDayHum`, `avgDayTem`, `hum`, `lastTime`, `online`, `tem`.
- Seen in #83, #99, #102, #132, #159.


#### H5100 (`devices.types.thermometer`)

```json
[
  {"type": "devices.capabilities.property", "instance": "sensorHumidity"},
  {"type": "devices.capabilities.property", "instance": "sensorTemperature"}
]
```

- Readback: real values for `online`, `sensorHumidity`, `sensorTemperature`.
- Gateway-bridged via `H5151`.
- Account (BFF) list: present — model-specific `deviceSettings` keys `battery`, `criticalOnOff`, `delayPushTime`, `emailWarningOnOff`, `fahOpen`, `gatewayId`, `gatewayInfo`, `gatewayVersionHard`, `gatewayVersionSoft`, `gwSubType`, `humCali`, `humMax`, `humMin`, `humWarning`, `netWaring`, `normalPushOnOff`, `temCali`, `temMax`, `temMin`, `temWarning`, `uploadRate`, `wifiLevel`; `lastDeviceData` keys `avgDayHum`, `avgDayTem`, `hum`, `lastTime`, `online`, `tem`.
- Seen in #209, #246.


#### H5102 (`devices.types.thermometer`)

```json
[
  {"type": "devices.capabilities.property", "instance": "sensorHumidity"},
  {"type": "devices.capabilities.property", "instance": "sensorTemperature"}
]
```

- Readback: real values for `online`, `sensorHumidity`, `sensorTemperature`.
- Gateway-bridged via `H5151`.
- Account (BFF) list: present — model-specific `deviceSettings` keys `battery`, `bdType`, `criticalOnOff`, `delayPushTime`, `emailWarningOnOff`, `fahOpen`, `gatewayId`, `gatewayInfo`, `gatewayVersionHard`, `gatewayVersionSoft`, `gwSubType`, `humCali`, `humMax`, `humMin`, `humWarning`, `netWaring`, `normalPushOnOff`, `temCali`, `temMax`, `temMin`, `temWarning`, `uploadRate`, `wifiLevel`; `lastDeviceData` keys `avgDayHum`, `avgDayTem`, `hum`, `lastTime`, `online`, `tem`.
- Seen in #209.


#### H5110 (`devices.types.thermometer`)

```json
[
  {"type": "devices.capabilities.property", "instance": "sensorHumidity"},
  {"type": "devices.capabilities.property", "instance": "sensorTemperature"}
]
```

- Readback: real values for `online`, `sensorHumidity`, `sensorTemperature`.
- Gateway-bridged via `H5044`.
- Account (BFF) list: present — `deviceSettings` has `fahOpen`, `battery`, `gatewayInfo`, `wifiFuncList`; `lastDeviceData` keys `avgDayHum`, `avgDayTem`, `hum`, `lastTime`, `online`, `tem`.
- Seen in #83, #102, #114, #132.


#### H5111 (`devices.types.thermometer`)

```json
[
  {"type": "devices.capabilities.property", "instance": "sensorTemperature"}
]
```

- Readback: real values for `online`, `sensorTemperature`.
- Gateway-bridged via `H5151`.
- Account (BFF) list: present — `deviceSettings` has `fahOpen`, `battery`, `gatewayInfo`, `wifiFuncList`; `lastDeviceData` keys `avgDayHum`, `avgDayTem`, `hum`, `lastTime`, `online`, `tem`.
- Seen in #83, #134, #144.


#### H5112 (`devices.types.thermometer`)

```json
[
  {"type": "devices.capabilities.property", "instance": "sensorHumidity"},
  {"type": "devices.capabilities.property", "instance": "sensorTemperature"}
]
```

- Readback: real values for `online`; `""` for `sensorHumidity`, `sensorTemperature`.
- Gateway-bridged via `H5044`.
- Account (BFF) list: present — `deviceSettings` has `fahOpen`, `battery`, `gatewayInfo`, `wifiFuncList`; `lastDeviceData` keys `avgDayHum`, `avgDayTem`, `hum`, `lastTime`, `online`, `tem`, `tem2`.
- Seen in #150.


#### H5220 (`devices.types.thermometer`)

```json
[
  {"type": "devices.capabilities.property", "instance": "sensorHumidity"},
  {"type": "devices.capabilities.property", "instance": "sensorTemperature"}
]
```

- Readback: real values for `online`, `sensorHumidity`, `sensorTemperature`.
- Gateway-bridged via `H5044`.
- Account (BFF) list: present — `deviceSettings` has `fahOpen`, `battery`, `gatewayInfo`, `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #114, #128.


**Sensors**


#### H5058 (`devices.types.sensor`)

```json
[
  {"type": "devices.capabilities.event", "instance": "bodyAppearedEvent"}
]
```

- Gateway-bridged via `H5043`.
- Account (BFF) list: present — `deviceSettings` has `battery`, `gatewayInfo`, `wifiFuncList`; `lastDeviceData` keys `gwonline`, `lastTime`, `online`, `read`.
- Seen in #134.


**Air purifiers**


#### H7126 (`devices.types.air_purifier`)

```json
[
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.property", "instance": "airQuality"},
  {"type": "devices.capabilities.property", "instance": "filterLifeTime"},
  {"type": "devices.capabilities.work_mode", "instance": "workMode", "parameters": {"fields": [{"fieldName": "workMode", "options": [{"name": "gearMode", "value": 1}, {"name": "Custom", "value": 2}, {"name": "Auto", "value": 3}]}, {"fieldName": "modeValue", "options": [{"name": "gearMode", "value": null}, {"name": "Custom", "value": null}, {"name": "Auto", "value": null}]}]}}
]
```

- Readback: real values for `airQuality`, `filterLifeTime`, `online`, `powerSwitch`; `""` for `workMode`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push seen: acknowledgement only (`result`).
- Seen in #114, #150.


#### H7129 (`devices.types.air_purifier`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.mode", "instance": "nightlightScene", "parameters": {"options": [{"name": "Forest", "value": 1}, {"name": "Ocean", "value": 2}, {"name": "Wetland", "value": 3}, {"name": "Relax", "value": 4}, {"name": "Asleep", "value": 5}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.property", "instance": "airQuality"},
  {"type": "devices.capabilities.property", "instance": "filterLifeTime"},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.toggle", "instance": "nightlightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.work_mode", "instance": "workMode", "parameters": {"fields": [{"fieldName": "workMode", "options": [{"name": "gearMode", "value": 1}, {"name": "Sleep", "value": 5}, {"name": "Auto", "value": 3}, {"name": "Turbo", "value": 7}]}, {"fieldName": "modeValue", "options": [{"name": "gearMode", "value": null}, {"name": "Auto", "value": null}, {"name": "Sleep", "value": null}, {"name": "Turbo", "value": null}]}]}}
]
```

- Readback: real values for `airQuality`, `brightness`, `filterLifeTime`, `nightlightToggle`, `online`, `powerSwitch`, `workMode`; `""` for `colorRgb`, `nightlightScene`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- AWS IoT push `state` keys: `onOff`, `sta`.
- Seen in #150.


**Humidifiers**


#### H7141 (`devices.types.humidifier`)

```json
[
  {"type": "devices.capabilities.event", "instance": "lackWaterEvent"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "humidity", "parameters": {"range": {"min": 40, "max": 70, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.work_mode", "instance": "workMode", "parameters": {"fields": [{"fieldName": "workMode", "options": [{"name": "Manual", "value": 1}, {"name": "Custom", "value": 2}, {"name": "Auto", "value": 3}]}, {"fieldName": "modeValue", "options": [{"name": "Manual", "value": null}, {"name": "Custom", "value": null}, {"name": "Auto", "value": null}]}]}}
]
```

- Readback: real values for `online`, `powerSwitch`, `workMode`; `""` for `humidity`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #150.


#### H7142 (`devices.types.humidifier`)

```json
[
  {"type": "devices.capabilities.event", "instance": "lackWaterEvent"},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.range", "instance": "humidity", "parameters": {"range": {"min": 40, "max": 70, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.work_mode", "instance": "workMode", "parameters": {"fields": [{"fieldName": "workMode", "options": [{"name": "Manual", "value": 1}, {"name": "Custom", "value": 2}, {"name": "Auto", "value": 3}]}, {"fieldName": "modeValue", "options": [{"name": "Manual", "value": null}, {"name": "Custom", "value": null}, {"name": "Auto", "value": null}]}]}}
]
```

- Readback: real values for `online`, `powerSwitch`, `workMode`; `""` for `humidity`.
- Account (BFF) list: present — `deviceSettings` has `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #150.


#### H714E (`devices.types.humidifier`)

```json
[
  {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "parameters": {"range": {"min": 0, "max": 16777215, "precision": 1}}},
  {"type": "devices.capabilities.event", "instance": "lackWaterEvent"},
  {"type": "devices.capabilities.mode", "instance": "nightlightScene", "parameters": {"options": [{"name": "Forest", "value": 1}, {"name": "Ocean", "value": 2}, {"name": "Wetland", "value": 3}, {"name": "Leisurely", "value": 4}, {"name": "Sleep", "value": 5}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.property", "instance": "sensorHumidity"},
  {"type": "devices.capabilities.range", "instance": "brightness", "parameters": {"range": {"min": 1, "max": 100, "precision": 1}}},
  {"type": "devices.capabilities.range", "instance": "humidity", "parameters": {"range": {"min": 40, "max": 80, "precision": 1}, "unit": "unit.percent"}},
  {"type": "devices.capabilities.toggle", "instance": "nightlightToggle", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.work_mode", "instance": "workMode", "parameters": {"fields": [{"fieldName": "workMode", "options": [{"name": "Manual", "value": 1}, {"name": "Custom", "value": 2}, {"name": "Auto", "value": 3}]}, {"fieldName": "modeValue", "options": [{"name": "Manual", "value": null}, {"name": "Custom", "value": null}, {"name": "Auto", "value": null}]}]}}
]
```

- Seen in #85.


**Heaters**


#### H7135 (`devices.types.heater`)

```json
[
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.property", "instance": "sensorTemperature"},
  {"type": "devices.capabilities.temperature_setting", "instance": "targetTemperature", "parameters": {"fields": [{"fieldName": "autoStop", "options": [{"name": "Auto Stop", "value": 1}, {"name": "Maintain", "value": 0}]}, {"fieldName": "temperature", "range": {"min": 5, "max": 30, "precision": 1}}, {"fieldName": "unit", "options": [{"name": "Celsius", "value": "Celsius"}, {"name": "Fahrenheit", "value": "Fahrenheit"}]}]}},
  {"type": "devices.capabilities.work_mode", "instance": "workMode", "parameters": {"fields": [{"fieldName": "workMode", "options": [{"name": "gearMode", "value": 1}, {"name": "Fan", "value": 9}, {"name": "Auto", "value": 3}]}, {"fieldName": "modeValue", "options": [{"name": "gearMode", "value": null}, {"name": "Fan", "value": null}, {"name": "Auto", "value": null}]}]}}
]
```

- Readback: real values for `online`, `powerSwitch`, `sensorTemperature`, `targetTemperature`, `workMode`.
- Account (BFF) list: present — `deviceSettings` has `fahOpen`, `wifiFuncList`; `lastDeviceData` keys `online`.
- Seen in #131.


**Kettles**


#### H717A (`devices.types.kettle`)

```json
[
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}},
  {"type": "devices.capabilities.property", "instance": "sensorTemperature"},
  {"type": "devices.capabilities.temperature_setting", "instance": "sliderTemperature", "parameters": {"fields": [{"fieldName": "temperature", "range": {"min": 40, "max": 100, "precision": 1}}, {"fieldName": "unit", "options": [{"name": "Celsius", "value": "Celsius"}, {"name": "Fahrenheit", "value": "Fahrenheit"}]}]}},
  {"type": "devices.capabilities.work_mode", "instance": "workMode", "parameters": {"fields": [{"fieldName": "workMode", "options": [{"name": "M1", "value": 2}, {"name": "M2", "value": 3}, {"name": "M3", "value": 4}, {"name": "M4", "value": 5}]}, {"fieldName": "modeValue", "options": [{"name": "M1", "value": null}, {"name": "M2", "value": null}, {"name": "M3", "value": null}, {"name": "M4", "value": null}]}]}}
]
```

- Seen in #63.


**Aroma diffusers**


#### H7161 (`devices.types.aroma_diffuser`)

```json
[
  {"type": "devices.capabilities.event", "instance": "lackWaterEvent"},
  {"type": "devices.capabilities.mode", "instance": "presetScene", "parameters": {"options": [{"name": "Bach", "value": 171396}, {"name": "W\u00e4rme am Kamin", "value": 171397}, {"name": "Morgen", "value": 171398}, {"name": "Gutenachtkuss", "value": 171399}, {"name": "Nachtlicht", "value": 171400}]}},
  {"type": "devices.capabilities.on_off", "instance": "powerSwitch", "parameters": {"options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}]}}
]
```

- Readback: real values for `online`, `powerSwitch`; `""` for `presetScene`.
- Seen in #99.


### 9.8 Per-SKU workarounds in the integration

Model-specific behaviour is kept in named allow-lists, all in `custom_components/govee/const.py` unless noted, matched against the SKU exactly as the Developer API reports it (upper case). Device-class sets that decide what a device *is* rather than work around it (leak sensors and hubs, presence sensors, dehumidifier and kettle frame decoders, the BFF thermometer sets, probe counts) live in `models/device.py` and `api/probe_thermometer.py` and are not listed here. Each entry needs an issue with a capture; most are deliberately narrow (verified models only).

| Constant | SKUs | What the integration does | Issue |
|----------|------|---------------------------|-------|
| `MQTT_COLOR_SKUS` | H7073 | The Platform API lists no `colorRgb` though the AWS IoT push reports `color`; with IoT credentials the capability is synthesised and colour is sent over AWS IoT | #240 |
| `BRIGHTNESS_REPORT_SCALE_SKUS` | H6054 (20-254) | Reported brightness (REST poll and AWS IoT push) is on a raw 20-254 scale; it is mapped back onto the device range. A null or empty value is not re-mapped | #307 |
| `LAN_POWER_OFF_EXCLUDED_SKUS` | H60A6 | Never sends a LAN power-off (firmware 1.00.48 reboots and comes back on); power-off goes via the cloud, every other LAN command stays on LAN | #308 |
| `FAHRENHEIT_REPORTING_SKUS` | 20 thermometer, monitor and kettle SKUs | In `auto` unit mode, the fallback list of models whose Developer-API temperature is °F with no unit field; the account's `fahOpen` preference wins when known. See the unit caveat under §8.5 H5103/H5107/H5109 | #72, #78, #91, #96, #115, #116, #128, #157, #173, #209 |
| `HEATER_AUTO_STOP_STRUCT_SKUS` | H7130 | Auto Stop writes the `targetTemperature` STRUCT's `autoStop` field; `thermostatToggle` (never reported back) is its own switch | #265 |
| `MQTT_OSCILLATION_SKUS` | H7105, H7107 | REST `oscillationToggle` is a no-op; oscillation goes as a ptReal `33 1D` frame (or its `3A 1D` multiSync twin) over AWS IoT, the ON frame copying the swing-range bytes from the fan's `aa 1d` status | PR #176 |
| `LEAK_DUAL_PROBE_SKUS` | H5059 | Adds upper- and lower-probe binary sensors from bytes 13/14 of the hub `ee 34` frame, beside the aggregate leak sensor | #224 |
| `MQTT_MUSIC_MODE_SKUS` | H6022, H612F | REST `musicMode` reaches the light as a zeroed `33 05 01` frame; the integration sends the app's `33 05 13 <effect> <sensitivity>` frame over ptReal, REST as fallback | #186, #215 |
| `MULTI_OUTLET_MQTT_SKUS` | H5160 (3), H5161 (3) | The API lists only the master `powerSwitch`; per-outlet switches send an AWS IoT `turn` with value `((1 << i) << 4) \| ((1 << i) if on else 0)`. Account login only; optimistic | #184 |
| `SKU_SEGMENT_OVERRIDES` | H1232, H1A42, H7026, H7075, H7076 | Pins the segment count; see §9.6 | #160, #161, #208, #223, #261 |
| `BFF_SEGMENT_COUNT_SKUS` | H3A53 | Segment count read from BFF `deviceSettings.segmentCount`, ranked above the overrides; see §9.6 | #301 |
| `PTREAL_SEGMENT_SKUS` | H1232, H1252, H1A42, H7038 | Segment colour and brightness go as masked `33 05 15` ptReal frames, reaching segments the API cannot (H1232) or that the API accepts and ignores (H1A42). The colour and colour-temp frames carry a 4-byte LE mask (data bytes 12-15); the brightness frame keeps a 3-byte LE mask (data bytes 5-7). H7038 has 30 bulbs, verified by the reporter on hardware: masks `FF 7F 00 00` / `00 80 FF 00` / `00 00 00 3F` cover bulbs 1-15 / 16-24 / 25-30 | #223, #261, #310 |
| `PTREAL_ONLY_SEGMENT_SKUS` | H1811 (6) | The Platform API lists no segment capability and rejects `segmentedColorRgb`, and the masked `33 05 15` and `33 05 0b` frames do nothing. With IoT credentials the segment capabilities are synthesised; every write uploads all six lights and the bubble flow rate over AWS IoT ptReal (layout below), with no REST fallback. Lights and flow are read back from `aa a5` and `aa 05 0c` | #326 |
| `BUBBLE_LIGHT_SEGMENT_INDEX` | H1811 (index 5) | That segment entity is named "Bubble light"; indices 0-4 are the ambient lights | #326 |
| `PTREAL_MAIN_PANEL_BIT` | H1232, H1252 (bit 16), H1310 (bit 0) | The main light is its own segment, addressed by that bit of the same mask: the 17th internal segment on the Ceiling Light Pro, segment 0 on the H1310 | #223 |
| `PTREAL_RING_MASKS` | H1252 (`0xFFFF`), H1310 (`0x01FE`) | The ring as one fixed mask, never carrying the main light's bit | #223 |
| `PTREAL_LIGHT_ZONE_SKUS` | H1252 (`0x30`), H1310 (`0x36`) | `mainLightToggle` / `backgroundLightToggle` go as `33 <opcode> <zone> <on>` instead of REST, over LAN when healthy, else AWS IoT (the H1252 always AWS IoT: `LAN_PTREAL_EXCLUDED_SKUS`), and one status query follows (`LIGHT_ZONE_CONFIRM_DELAY`). On the H1252 the REST toggles are accepted and ignored and zones report as `aa 30 <main> <ring>`; on the H1310 they work but only through the cloud, and the fan pushes no status for a single light | #223 |
| `LIGHT_ZONE_FRAME_SKUS` | H1252, H60A6 | The main/background light switches follow the `aa 30 <main> <ring>` frame of the AWS IoT push. The H60A6 keeps its REST toggles (they work) and reports `00 00` while powered off | #223 |
| `DREAMVIEW_STATE_FROM_FRAMES_SKUS` | H605C, H66A0, H6099 | The DreamView switch follows the light's own `aa 05 <mode>` report instead of optimistic state | #213, #241 |
| `FRAME_DREAMVIEW_SKUS` | H6099 | Video mode is read from the light's own `aa 05` status frame (`aa 05 00 …` = video on, identical in two users' captures); the account list carries no DreamView state | #241 |
| `PTREAL_DREAMVIEW_SKUS` | H605C, H66A0, H6099 | REST `dreamViewToggle` is skipped; ON sends the video-mode frame over AWS IoT, OFF restores the last colour. ON (the H66A0's `33 05 00 01 00 64` frame) is unverified on hardware, and on the H6099 unverified too; the H605C's six ON frames are verified by read-back | #213, #241, #382 |
| `DREAMVIEW_OFF_VIA_COLOUR_SKUS` | H605B | DreamView OFF over REST is accepted but the light stays in video mode; OFF is rerouted to the colour-restore path, ON stays on REST | #220 |
| `MQTT_STATUS_QUERY_EXCLUDED_SKUS` | H5074, H5075, H5108, H5110, H5111, H5220 | Never sent an AWS IoT status query: these BLE/gateway-bridged sensors have a topic they never answer, and AWS closes the session on each query. Readings still come through the cloud poll | #195, #197, #237 |
| `MAIN_LIGHT_TOGGLE_SKUS` | H1270 | `mainLightToggle` / `backgroundLightToggle` are inert and `powerSwitch` is whole-fixture; a dedicated main-panel light entity switches the panel through the whole-device colour channel (`GoveeMainLightEntity`, `light.py`) | #131 |
| `MOVIE_MODE_DREAMVIEW_SKUS` | H2A41 | Screen sync is advertised as `movie_setting` / `movieMode`; it is detected as DreamView and driven by the normal DreamView path | #199 |
| `POWER_QUIRK_SKUS` (`api/mqtt_control.py`) | H5080, H5083 | Native MQTT `turn` uses `17` / `16` instead of `1` / `0`, and power is never sent over LAN (`api/lan_control.py`), so on/off goes via the cloud; see §3.8 | — |

**Projector light upload (H1811).** One ptReal message holds `33 05 0c 01 01 <flow 0-100> <direction> 01` (direction `00` sinking, `01` rising; firmware 1.00.06 and earlier had no direction byte, and 1.00.07 leaves the lights dark if it is missing), the `a3` packets and `33 05 0c 00`, each padded to 20 bytes with an XOR checksum. An `a3` packet is `a3 <index> <17 data bytes>`; indices count from `00` and the last is `ff`. The joined data is `01 <packet count> 40 <record count>` then the records, zero padded. A colour record is `00 <n> R G B <n light indices>`; a brightness record is `01 <n> <0-100> <n light indices>`. Lights 0-4 are the ambient lights clockwise from 12 o'clock, 5 the bubble light. Status: `aa a5 <01|02>` carries four `<brightness> R G B` slots per group, and `aa 05 0c 01 <flow> <direction> 01` the flow rate. The constant `01` bytes around the flow rate are not decoded. The layout comes from two Tap-to-Run captures. Uploads built by `api/projector.py` were verified on an H1811 over AWS IoT (#326): single and several lights, per-light brightness (the bubble light included, which the app has no control for), flow rate, off as black, and a light change after a whole-projector colour. The projector applies uploads one at a time, so the integration merges changes made within `PROJECTOR_BATCH_SECONDS` (0.1 s), or while an upload is going out, into one.

**Bubble light white.** The bubble light has a separate white emitter that only exactly `FF FF FF` lights; `FE` on any channel switches to mixed RGB. `BUBBLE_LIGHT_WHITE_MIN_CHANNEL` sends a bubble light colour with every channel at 250 or above as `FF FF FF`.

**Named light toggles.** `NAMED_LIGHT_TOGGLE_SPECS` in `switch.py` lists the `*LightToggle` instances that become their own switch: `mainLightToggle`, `backgroundLightToggle`, `nebulaLightToggle`, `rippleLightToggle`, `sideLightToggle`, `bottomLightToggle`, `ambientLightToggle`, `wallWashingLightToggle`, `deskLightToggle` (H2800), `leftLightToggle`, `rightLightToggle`, `backLightToggle` (H605A/H605B) and `pillarLightToggle`, `baseLightToggle` (H607C) (#241, #306). Any other light-toggle instance is logged at debug level and skipped. These toggles are write-only: Govee reads them back as `""`. Ceiling-fan combos (`aa 42` / `aa 36`) and the `LIGHT_ZONE_FRAME_SKUS` ceiling lights (`aa 30`) report them in their AWS IoT push instead.

**Ripple flow speed (H60B0).** The app sets the ripple lens speed with the ptReal frame `33 05 2c 01 03 <0-100>` (0 stops it). The Platform API has no capability for it and nothing reports it back. `RIPPLE_FLOW_SKUS` gates a "Ripple flow" number (`GoveeRippleFlowNumber`) that sends it through `async_set_ripple_flow`, over LAN when healthy, else the AWS IoT passthrough, and restores the last value set. The frame is from the H60B0 table posted on #211; verified on an H60B0 over LAN (2026-11): 10 slowed the ripple and 0 stopped it.

**Light limits.** Some lamps light only so many parts at once and switch one off themselves when another comes on. `LIGHT_TOGGLE_LIMITS` in `const.py` lists them by SKU with the part each switch-on turns off: the H60B0 lights any two of ripple, side and bottom (checked on the lamp, 2026-12); over the limit, ripple on turns bottom off, bottom on turns ripple off, and side on turns bottom off. The coordinator mirrors that in `state.toggles` whenever a toggle is switched on. The earlier "Light mode" select (bottom or ripple) assumed the two could never be on together and was removed; setup deletes it. Other SKUs, the H60B3 included, keep independent switches.


## 10. Scene & DIY Modes

### 9.1 Scene Types

| Type | Source | Description |
|------|--------|-------------|
| **Dynamic Scenes** | Official API | Pre-built animations |
| **DIY Scenes** | Official API | User-created via app |
| **Light Effect Library** | app2 API | Full scene catalog |

### 9.2 Fetching Scenes (Official API)

```http
POST /router/api/v1/device/scenes

{
  "requestId": "uuid",
  "payload": {
    "sku": "H618E",
    "device": "8C:2E:9C:04:A0:03:82:D1"
  }
}
```

### 9.3 Fetching Full Scene Catalog (Undocumented)

```http
GET https://app2.govee.com/appsku/v1/light-effect-libraries?sku=H6072
```

Response includes:
- Category organization
- Scene codes for BLE activation
- Animation parameters

### 9.4 Activating Scenes

**Via API:**
```json
{
  "type": "devices.capabilities.dynamic_scene",
  "instance": "lightScene",
  "value": {"id": 3853, "paramId": 4280}
}
```

**Via BLE:**
```
33 05 04 [code_low] [code_high] 00...00 [XOR]
```

### 9.5 DIY Mode Creation

DIY modes use multi-packet BLE sequences:

1. **Start packet:** `A1 02 00 [count] ...`
2. **Color data:** `A1 02 [num] [style] [mode] [speed] ...`
3. **End packet:** `A1 02 FF ...`
4. **Activate:** `33 05 0A ...`

DIY Styles:
- `0x00` = Fade
- `0x01` = Jumping
- `0x02` = Flicker
- `0x03` = Marquee
- `0x04` = Music reactive

### 9.6 SKU Segment Count Overrides

The Govee API exposes RGBIC segment counts through three different shapes
inside `devices.capabilities.segment_color_setting.parameters`:

1. A direct `segmentCount` integer.
2. `fields[].elementRange.max` — a **0-based** max index (so `max = 14` ⇒ 15
   segments).
3. `fields[].size.max` — the protocol-level array-size ceiling.

For most SKUs the parser picks the first shape that yields a value, and
`elementRange.max + 1` is what the device actually has. **A handful of SKUs
over-report in `elementRange` while `size.max` matches the physical sections.**
The H7075 is the first observed case: `elementRange.max = 14` (so the
parser would return 15) but `size.max = 3` and the device really only has
3 physical sections. Spawning 15 segment entities on a 3-section wall light
produces 12 phantom `light.<name>_segment_{3..14}` entities that the
cloud silently rejects, which then get stuck on whatever color the
optimistic state happened to set.

The integration resolves the count in `GoveeDevice.segment_count`
(`custom_components/govee/models/device.py`; `segment_count_resolution`
records which tier won, as `source`, for diagnostics). Highest priority first:

0. **BFF count** (`source: bff`). For SKUs in `BFF_SEGMENT_COUNT_SKUS`
   (H3A53, whose count follows the installed length, 9 → 11; #301) a
   positive `deviceSettings.segmentCount` from the account list wins over
   everything below. Without an account login, or with no positive value,
   resolution falls through.
1. **Override** (`source: override`) — step 2 below.
2. **Clamp** (`source: size_max`) — step 1 below, when it lowers the count.
3. **API count** (`source: api`) — the parser's `elementRange.max + 1` (or `segmentCount`).

The two correction layers below the BFF tier are:

1. **Defensive clamp on the API count.** When `fields[].size.max` is
   present, the parser-derived count is clamped with
   `min(api_count, size.max)`. This is the *automatic* safety net — it
   catches any SKU that follows the H7075 over-reporting pattern without
   requiring a manual dict entry. The H7075 itself would already come
   out at 3 from this clamp alone; the override (step 2) makes the
   intent explicit and survives API shape changes.

   **Caveat.** `size.max` is documented in the API as the maximum array
   *length* accepted in one command, not the segment count. On every
   capture we hold, the two agree (`size.max == elementRange.max + 1`),
   so the clamp only fires on the inconsistency that signals the bug.
   Should a device ever advertise a genuine per-command batch limit
   below its real segment count, the clamp would remove working
   entities — pin the true count in `SKU_SEGMENT_OVERRIDES` to override
   it.

2. **Authoritative override.** `SKU_SEGMENT_OVERRIDES` (in
   `custom_components/govee/const.py`) maps a SKU to the physical
   segment count, compared case-insensitively against `GoveeDevice.sku`.
   When a SKU is present, the override wins over any clamp-derived
   value. The shipped entries are:

   | SKU | Count | Why | Issue |
   |-----|-------|-----|-------|
   | H1232 | 16 | API reports 13; the ring has 16 segments (plus a main panel), the extra ones reachable only by masked ptReal frames (`PTREAL_SEGMENT_SKUS`) | #223 |
   | H1A42 | 5 | API reports 15; only indices 0-4 light anything | #261 |
   | H7026 | 16 | 30 bulbs, but the Platform API only addresses 0-15; 16-29 recolour the whole string | #208 |
   | H7075 | 3 | API reports 15 (`elementRange.max = 14`); 3 physical sections | #161 |
   | H7076 | 4 | API reports 15 and `size.max` 15; only indices 0-3 do anything | #160 |

**When the clamp can't help.** The H7076 Outdoor Up/Down Wall Light is
the counter-case to the H7075: it reports `elementRange.max = 14` *and*
`size.max = 15`, so the two agree and the clamp is a no-op. Only indices
0–3 physically move the light — `0` = top, `1` = bottom, `2` = part of
the left side, `3` = everything else — while `4`–`14` are accepted with
HTTP 200 `"success"` and do nothing (#160). A SKU like this can only be
corrected by an explicit override entry.

Note that the override caps entities at the count the *cloud API* can
address, which is not necessarily what the Govee app can reach. The
H7076's app exposes 17 selectable segments per side over BLE; the cloud
`segmentedColorRgb` capability collapses all of that into 4 indices, and
no integration change can recover the finer granularity while the
capability is the only channel available.

The `govee.set_segment_color` service also validates its `segments` list
against the same effective `segment_count`: an out-of-range index raises a
`ServiceValidationError` with translation key `segment_out_of_range`
(`services.py`), instead of dispatching a command the cloud would refuse.

**Adding a new SKU.** When you observe a SKU whose `elementRange.max` is
higher than its physical section count, open a GitHub issue with the
SKU, the captured API response, and the confirmed section count from the
official Govee Android app. The change is a one-line entry in
`SKU_SEGMENT_OVERRIDES` (with a rationale comment matching the H7075
style), a test case in `TestSegmentCountOverride`, and a release note.
Follow the same workflow as `FAHRENHEIT_REPORTING_SKUS` in the same
file (issues #115 / #128 / #129 are precedents).

**Orphan entities after upgrading.** Orphan cleanup (`__init__.py`,
`_segment_index_out_of_range`) removes `_segment_N` entities whose index
is at or beyond the device's count, after a complete discovery, but only
when the count came from an `override` or the `size_max` clamp. A count
from the BFF tier or straight from the API is never trusted for deletion,
since a transient bad response would otherwise delete live entities; any
leftovers in that case have to be deleted by hand from **Settings →
Devices & Services → Entities**.

Reference: #160 (H7076), PR #161 (H7075), #208 (H7026), #223 (H1232), #261 (H1A42), #301 (H3A53).

---

## 11. PCAP Analysis Details

### 11.1 Capture Information

**Primary Capture (January 24, 2026):**

| Field | Value |
|-------|-------|
| **File** | `docs/PCAPdroid_24_Jan_16_00_31.pcap` |
| **Size** | 29,311,903 bytes (28 MB) |
| **Packets** | 7,157 total |
| **Duration** | 683 seconds (~11 minutes) |
| **Source** | PCAPdroid (Android) |

**Reference Capture (January 9, 2026):**

| Field | Value |
|-------|-------|
| **File** | `logs/PCAPdroid_09_Jan_19_27_26.pcap` |
| **Size** | 7,091,980 bytes (6.8 MB) |
| **Packets** | 3,281 total |
| **Duration** | ~5 minutes |

### 11.2 Traffic Breakdown

| Protocol | Packets | Bytes | Purpose |
|----------|---------|-------|---------|
| HTTPS (443) | 6,348 | ~29 MB | App API, CDN, Firebase |
| MQTT (8883) | 761 | ~200 KB | AWS IoT real-time |
| DNS (53) | 48 | ~5 KB | Name resolution |

### 11.3 Server IPs Observed

**app2.govee.com (Auth + Internal API):**
| IP | TLS Connections |
|----|-----------------|
| 52.0.106.177 | 15 |
| 18.208.241.196 | 7 |
| 100.49.147.20 | 7 |
| 54.165.11.166 | 6 |
| 3.93.134.192 | 1 |

**AWS IoT MQTT (aqm3wd1qlc3dy-ats.iot.us-east-1.amazonaws.com):**
| IP | Purpose |
|----|---------|
| 98.88.204.61 | Primary MQTT endpoint |
| 35.169.219.171 | Failover/load-balanced |
| 13.223.152.107 | Failover/load-balanced |
| 3.231.7.138 | Failover/load-balanced |

**CDN / Static Assets:**
| IP | Service |
|----|---------|
| 3.161.193.104 | app-h5-manifest.govee.com |
| 99.84.237.29 | d1f2504ijhdyjw.cloudfront.net |
| 99.84.237.110 | d1f2504ijhdyjw.cloudfront.net |
| 99.84.237.10 | d1f2504ijhdyjw.cloudfront.net |

**Analytics:**
| IP | Service |
|----|---------|
| 74.125.136.94 | firebase-settings.crashlytics.com |
| 216.239.36.223 | firebaselogging-pa.googleapis.com |

### 11.4 TLS SNI Hostnames

| Hostname | Purpose |
|----------|---------|
| `aqm3wd1qlc3dy-ats.iot.us-east-1.amazonaws.com` | AWS IoT MQTT |
| `app2.govee.com` | Authentication & Internal API |
| `app-h5-manifest.govee.com` | H5 app resources/manifests |
| `d1f2504ijhdyjw.cloudfront.net` | CDN for static assets |
| `firebase-settings.crashlytics.com` | Crash reporting |
| `firebaselogging-pa.googleapis.com` | Firebase analytics |

### 11.5 TLS Cipher Suites

All connections use Perfect Forward Secrecy (PFS), preventing decryption with private keys alone:

| Service | Cipher Suite |
|---------|--------------|
| AWS IoT MQTT (8883) | `TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256` |
| app2.govee.com | `TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256` |
| CloudFront CDN | `TLS_AES_128_GCM_SHA256` (TLS 1.3) |
| Google/Firebase | `TLS_AES_256_GCM_SHA384` (TLS 1.3) |

*Note: To decrypt TLS traffic, use SSLKEYLOGFILE during capture or configure a MITM proxy.*

### 11.6 AWS IoT MQTT Session Analysis

| Metric | Value |
|--------|-------|
| Session Duration | 679 seconds |
| Total Packets | 761 |
| Total Bytes | 200,786 |
| Outbound Packets | 377 |
| Inbound Packets | 384 |
| Outbound Bytes | 64,444 |
| Inbound Bytes | 136,342 |
| Avg Outbound Gap | 4.99 seconds |
| Avg Inbound Gap | 3.81 seconds |
| Max Idle Period | 151 seconds |

**Packet Size Distribution:**
- Outbound: min=31, max=1,271, avg=300 bytes
- Inbound: min=31, max=5,392, avg=573 bytes

### 11.7 Connection Patterns

**MQTT Session:**
- Multiple AWS IoT IPs used (load balancing observed)
- Connection maintained for entire capture duration
- State updates arrive within seconds of app changes
- Keepalive maintains connection during idle periods

**API Patterns:**
- Heavy initial burst: scene libraries, device list
- Large asset downloads from CloudFront CDN (~4 MB)
- Multiple reconnections to app2.govee.com (15 TLS sessions)
- Firebase analytics sent periodically

---

## 12. References

### Official Documentation
- [Govee Developer Platform](https://developer.govee.com/)
- [API Reference PDF v2.0](https://govee-public.s3.amazonaws.com/developer-docs/GoveeDeveloperAPIReference.pdf)
- [LAN API Guide](https://app-h5.govee.com/user-manual/wlan-guide)

### Community Projects
- [wez/govee2mqtt](https://github.com/wez/govee2mqtt) - Rust, AWS IoT + LAN
- [homebridge-govee](https://github.com/homebridge-plugins/homebridge-govee) - Homebridge plugin (first to implement 2FA)
- [egold555/Govee-Reverse-Engineering](https://github.com/egold555/Govee-Reverse-Engineering) - BLE docs
- [BeauJBurroughs/Govee-H6127-Reverse-Engineering](https://github.com/BeauJBurroughs/Govee-H6127-Reverse-Engineering)

### 2FA Authentication References
- [homebridge-govee 2FA commit](https://github.com/homebridge-plugins/homebridge-govee/commit/25f9e52b32c80e4c22d561d43e5f16753f91f71f) - Reference implementation
- [homebridge-govee 2FA wiki](https://github.com/homebridge-plugins/homebridge-govee/wiki/AWS-Control#two-factor-authentication-2fa) - Flow explanation
- [govee2mqtt #628](https://github.com/wez/govee2mqtt/issues/628) - "Service not enabled" after auth changes
- [govee2mqtt #637](https://github.com/wez/govee2mqtt/issues/637) - "App version too low" crash
- [homebridge-govee #1253](https://github.com/homebridge-plugins/homebridge-govee/issues/1253) - Accessories not displaying

### Reverse Engineering
- [coding.kiwi - Reverse Engineering Govee](https://blog.coding.kiwi/reverse-engineering-govee-smart-lights/)
- [XDA - Govee Reverse Engineering](https://www.xda-developers.com/reverse-engineered-govee-smart-lights-smart-home/)
- [LAN API Gist](https://gist.github.com/mtwilliams5/08ae4782063b57a9b430069044f443f6)

### Home Assistant Community
- [Govee Integration Thread](https://community.home-assistant.io/t/govee-integration/228516)
- [Govee LAN API Announcement](https://community.home-assistant.io/t/govee-news-theres-a-local-api/460757)

---

## 13. Findings from Submitted Diagnostics (2026-03 → 2026-11)

Two passes over the diagnostics downloads (and inline dumps) attached to issues and pull requests: 67 files from 2026-03-06 → 2026-09-06, and 86 readable files from 2026-05-24 → 2026-11-24 (109 attachments; the rest were logs, exports, a LAN-discovery excerpt, and five files their uploaders had deleted). The windows overlap, so counts below are per pass and are not added together. The per-model results are in [`device-catalog.md`](device-catalog.md) (148 SKUs). The cross-cutting facts, which apply beyond any one model:

### 13.1 Instances the Developer API never reads back

`/device/state` returns `""` for these instances on essentially every capture that advertises them, so an integration must keep its own state for them (optimistic + `RestoreEntity`) and must not treat `""` as "off" or "none":

| Instance | Captures returning `""` (03→09) | (05→11) | Notes |
|---|---|---|---|
| `lightScene`, `diyScene` | 45 each | 41 each | on every light seen — the active scene is never reported |
| `snapshot` | 36 | 38 | |
| `segmentedColorRgb`, `segmentedBrightness` | 34 / 33 | 31 / 29 | per-segment colour is write-only |
| `musicMode` | 33 | 29 | |
| `gradientToggle` | 24 | 22 | |
| `dreamViewToggle` | 16 | 14 | |
| `mainLightToggle`, `backgroundLightToggle` | 5 each | 13 each | ceiling-fan lights (H1250/H1270/H1310/H1370) and the H60A6 |
| `fanToggle`, `fanSpeedMode`, `reverseAirflowToggle` | 2 each | 4 each | H1310, H1370 — see §13.4 |
| `fanOscillateToggle` | — | 2 | H1370 |
| zone toggles | — | 1–2 each | `leftLightToggle`/`rightLightToggle`/`backLightToggle` (H605A, H605B), `light1Toggle`–`light3Toggle` (H60B2), `pillarLightToggle`/`baseLightToggle` (H607C), `rippleLightToggle`/`sideLightToggle`/`bottomLightToggle` (H60B0): every zone toggle seen is write-only |
| `movieMode` | — | 2 | H66A0, H66A1 |
| `nightlightScene`, and `colorRgb` on purifiers | — | 3 | H7124, H7129: the purifier nightlight never reads back, even online |
| `workMode` | — | 2 | H7126, online (other purifiers and humidifiers read it back) |
| `presetScene` | — | 1 | H7161 aroma diffuser |
| `thermostatToggle` | — | 1 | H7130 heater |
| `sensorTemperature`, `sensorHumidity` | 2 each | 11 / 7 | only battery thermometers reporting `online=false` (H5075, H5111, H5112, H5179) |
| `humidity` | — | 3 | humidifiers H7140/H7141/H7142, all `online=false` |

An offline device returns `""` for everything, core values included: the H6008 (#150) and H60B0 (#83) answered `""` for `powerSwitch`, `brightness`, `colorRgb` and `colorTemperatureK` with `online=false`. Online, everything else (`powerSwitch`, `brightness`, `colorRgb` on lights, `colorTemperatureK`, `online`, `workMode` on purifiers/humidifiers other than the H7126, property sensors) reads back with a real value.

### 13.2 Models the account list knows but the Developer API does not return

Seen in the account list with no Developer-API entry, in a capture that lists every device the API returned: **H3351, H3500, H3510, H5086, H5104, H5122, H5126, H5129, H6006, H605C, H616C, H7057, H7075, H7094, H7105, H7162, H805C, H8057**. For these the public API is not a path; support needs the account channels (AWS IoT / BFF) or BLE. The H616C case (#122) was confirmed by Govee support as "not enabled for the Developer API"; the others have not been asked about.

The list is not fixed. The H6046 (#126) and H61B5 (#128) were on it after the first pass; in the 2026-05 → 2026-11 captures (#241) the Developer API returns both as full RGBIC lights with segments and music modes (§9.7). Another 17 models in the newer captures appear only in the account list of captures that hold just the devices the integration created; those can't distinguish "not returned" from "returned but unsupported", and the catalog marks them "presence unknown".

### 13.3 Gateway-bridged sensors

Every gateway relationship observed, from `deviceSettings.gatewayInfo` and the integration's account-list census:

| Sensor | Gateway | Seen in |
|---|---|---|
| H5058 | H5043 | #134 |
| H5059 | H5044 | #87, #101 |
| H5109 | H5042 | #62, #83, #96, #132, #134 |
| H5110 | H5044 | #83, #102, #114, #132, #214 |
| H5110 | H5151 | #102 |
| H5112 | H5044 | #150 |
| H5220 | H5044 | #102, #114, #128, #214 |
| H5310 | H5044 | #86, #97, #150, #157 |
| H5111 | H5042 | #83 |
| H5111 | H5151 | #83, #134, #144, #236 |
| H5075 | H5151 | #102 |
| H5100 | H5151 | #209 |
| H5102 | H5151 | #209 |

A model is not tied to one gateway: the H5110 and H5111 each appear behind two different gateways (H5044/H5151 and H5042/H5151) on different accounts.

`lastDeviceData` keys seen across all thermometer/hygrometer entries: `tem`, `tem2`, `hum`, `online`, `gwonline`, `lastTime`, `logTime`, `logType`, `read`, `bind`, `avgDayTem`, `avgDayHum`. `tem2` only appears on dual-probe models (H5112). The account's °C/°F preference (`fahOpen`) sits in `deviceSettings` for thermometers listed there.

Since 2026-06 the account list's `deviceSettings` for every Wi-Fi device also carries an app-wide key set that says nothing about the model, kettle notification flags included (`boilWaterCompletedNotiOnOff`, `completionNotiOnOff`, `autoShutDownOnOff` on lights), alongside `appVersion`, `language`, `playState`, `wifiMac` and `wifiName`. Model-specific keys seen beyond it: `segmentCount` (H1A42, H6062, H6099, H7020, H702B, H7039, H7045, H707A, H707B, H707C, H805C; present but 0 on the H6603 and H7033), `sceneSeg` (H707A, H707B, H707C, H805C), `shapes` (H6061, H6063, H6065), `subDevices` (multi-part devices such as the H1310/H1370 fan lights, H60B2, H66A0/H66A1, H7105, H7152), `mcuHardVersion`/`mcuSoftVersion` (purifiers, heaters, humidifiers, dehumidifiers), `dspVersionSoft` (H6063, H607C, H60B3, H61F2, H6603, H6604, H707C, H70C2), `waterShortageOnOff` (humidifiers), `filterExpireOnOff` (H7124, H7126, H7129), `powerOffMemory` (H1250, H60A6), `installType` (H3500), `ic_sub_1`/`ic_sub_2` (H612D, H612F, H61B5), `ecoModeOnOff` and a second set of Wi-Fi fields, `wifiHardVersionV2`/`wifiSoftVersionV2`/`wifiMacV2` (H6020), and `discriminator`/`manualCode` (Matter pairing data, §4.3b).

### 13.4 AWS IoT push shapes

The `state` object of a device push carried only these keys across every capture: `onOff`, `brightness`, `color`, `colorTemInKelvin`, `mode`, `sta` (`stc` string, undecoded), `result`, `wifiFuncList`, plus `wifiHardVersion` and `bleHardVersion` in five captures of the newer pass (H605B, H6099, H6199, H66A0, H70B6). Nothing device-class-specific (no fan, toggle, sensor or segment fields) travels in `state`; that information rides as BLE-format frames in `op.command` (§6.4.1) — the H1310's `aa 31`/`aa 42`/`aa 36` fan and light frames, the H7107's `aa 1d` swing arc, the H5192's `0x24`/`0x12`/`0x0F` probe frames, and light strips' `aa 05`/`aa 13`/`aa a5` status packets all arrive that way. Since 2026.9.0 the integration attaches them to diagnostics as `last_mqtt_message._op_frames`; the per-model catalog lists the frame headers each model sent.

Hub `multiSync` frames observed: header `ee 34` (16 captures in the first pass, 18 in the second — leak and thermometer sub-device reports), `ee 35` (2 captures, #87 — the H5059 wet alarm variant), and `3a 05` (1 capture, #214, on an account with H5220 thermometers behind an H5044; 20 bytes, `3a 05 03 00 00 <2 bytes> …`, undecoded).

### 13.5 Rejected and unconfirmed control commands

Every non-success answer to a control write in the captures (`recent_commands` in diagnostics since 2026.9; logs for the rest):

| SKU | Command | Answer |
|---|---|---|
| H6022 | `musicMode={"musicMode": 1, ...}` | HTTP 200, `Parameter value out of range` — the H6022 advertises modes 3/4/5/6 only (#186; first fixed in v2026.9.2 by sending the first advertised mode; the #306 capture on 2026.11.0 has no rejection). Even an accepted `musicMode` reaches the H6022/H612F as a zeroed `33 05 01` frame, so for `MQTT_MUSIC_MODE_SKUS` the integration now sends the app's `33 05 13 <effect> <sensitivity>` frame as ptReal over AWS IoT, with REST as the fallback when AWS IoT is down or the effect has no known code (#186, #215) |
| H6159 | `powerSwitch`, `brightness` over LAN | `device reported a different value than was sent` — the LAN readback disagrees with the write (#149) |
| H60B0 | `powerSwitch`, `brightness`, `colorRgb` over LAN | same LAN read-back disagreement (#83) |
| H1270 | `colorRgb`, `colorTemperatureK` over LAN | same LAN read-back disagreement (#246) |
| H60A6 | `powerSwitch` over LAN | `no readback within the confirm window`; the following AWS IoT write was delivered. The H60A6 reboots on a LAN power-off (#308), so the integration no longer sends power-off over LAN to it |
| H1270 | `brightness`, `colorRgb` over BLE | connect failed: no Bluetooth adapter or proxy slot could reach the device (#246) — a host-side failure, not a device answer |
| H6008, H619A | any control | HTTP 401, empty body, `Invalid API key` (#272 log) — an account-level failure; every write on the entry fails the same way until the key is replaced |

Govee's cloud otherwise answered `200 success` to everything — including commands the device then ignored (H6054 colour in #158, phantom segment indices in #160/#143). A `success` body is not evidence the device acted.

### 13.6 Capability shapes worth knowing

- `segment` fields carry both `size {min,max}` (max array length per command) and `elementRange {min,max}` (index range). **They usually do not agree.** `elementRange` is `0–14` on almost every RGBIC model regardless of how many segments it has, while `size.max` varies per model and tracks the physical count. Captures with `elementRange 0–14` and a different `size.max`: H605B (24), H6061 (21), H61BE (20), H61A0 (18), H607C (16), H6097 and H6099 (14), H60A1 (13, brightness field only), H70C2/H70C4/H70C5/H70C9 (10), H6072 (8), H6076 (7), H6088 (6), H7060 (4). `GoveeDevice.segment_count` therefore clamps the `elementRange`-derived count to `size.max`; `SKU_SEGMENT_OVERRIDES` exists for the case where both numbers are wrong (H7076: both say 15, four segments respond — #160; H7075: 15 vs 3 — #161; H1A42: both say 15, five respond — #261). A `size.max` *above* `elementRange.max + 1` (H605B, H6061, H61BE, H61A0, H607C) means the device accepts more indices per call than it advertises indices — the count is still `elementRange.max + 1` there.
- `musicMode` option value sets differ per model and are not contiguous: H1270 offers 0–11 named effects, H6054 0–7, H6022 {3,4,5,6}, H6046 and H618A start at 1. Never assume `0` or `1` exists.
- `workMode` on purifiers/humidifiers/dehumidifiers advertises `modeValue` options with `None` values for named modes (gearMode/Custom/Auto) — the numeric range lives on the manual mode only.
- Ceiling-fan combos (H1250/H1270/H1310/H1370) report as `devices.types.light`; the fan is detectable only from `fanToggle` + `fanSpeedMode`.
- Groups (`BaseGroup`, `SameModeGroup`, `DreamViewScenic` in the device list) have numeric ids and a single capability, `on_off/powerSwitch`, in every capture of both passes; `/device/state` returns 400 for them.

### 13.7 OpenAPI events channel

Captures with the official events channel connected (44 of the 51 newer captures that report it) show one event shape only: the H5054 water detector's `devices.capabilities.event` / `bodyAppearedEvent`, with state `{"name": "LEAKED", "value": 1, "message": "Leaked"}` and `{"name": "UN_LEAKED", "value": 2, "message": "Un_Leaked"}` (#62). No light, sensor reading or other model sent an event in any capture, so the channel is an alarm path for event-capability devices, not a state feed.

---

*This document is based on analysis of the Govee Android app via PCAP capture, community reverse engineering efforts, and diagnostics submitted by users. The undocumented APIs may change without notice.*
