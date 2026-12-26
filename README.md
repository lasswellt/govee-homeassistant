<div align="center">

# Govee Cloud Integration for Home Assistant

**Control Govee lights, plugs, fans, humidifiers, heaters, thermometers, air‑quality & CO₂ monitors, presence & leak sensors — with optional real‑time push over Govee's AWS IoT MQTT and automatic local LAN control for devices that support it.**

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5?style=flat-square)](https://github.com/hacs/integration)
[![Release](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/lasswellt/govee-homeassistant/badges/release.json)](https://github.com/lasswellt/govee-homeassistant/releases)
![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2024.11+-41BDF5?style=flat-square&logo=home-assistant&logoColor=white)
![Quality scale](https://img.shields.io/badge/quality%20scale-platinum-556674?style=flat-square)
[![License](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/lasswellt/govee-homeassistant/badges/license.json)](LICENSE.txt)

[![Active installs](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/lasswellt/govee-homeassistant/badges/installs.json)](https://analytics.home-assistant.io/)
[![Govee API status](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/lasswellt/govee-homeassistant/badges/api-status.json)](#-live-status)
[![Stars](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/lasswellt/govee-homeassistant/badges/stars.json)](https://github.com/lasswellt/govee-homeassistant/stargazers)

</div>

> **Hub (cloud)** · IoT class `cloud_push` (MQTT + polling) · UI‑only config, no YAML

**Contents:** [What this is](#what-this-is) · [Supported devices](#supported-govee-devices) · [Install](#how-to-install-govee-in-home-assistant) · [Set up](#set-up) · [Options](#configuration-options) · [Real-time & LAN](#real-time-updates--local-lan-control) · [Segments](#rgbic-segment-control) · [Scenes](#scenes-diy-music--dreamview) · [Sensors](#thermometers--sensors) · [Limitations](#known-limitations) · [Services](#services) · [Examples](#example-automations) · [Removal](#removing-the-integration) · [Troubleshooting](#troubleshooting) · [Diagnostics](#diagnostics--debug-logging)

---

## 📊 Live status

<div align="center">

<img alt="Active installs trend" src="https://raw.githubusercontent.com/lasswellt/govee-homeassistant/badges/installs-trend.svg?v=3" width="49%" />
&nbsp;
<img alt="Govee API uptime" src="https://raw.githubusercontent.com/lasswellt/govee-homeassistant/badges/api-uptime.svg?v=3" width="49%" />

<img alt="Installs by version" src="https://raw.githubusercontent.com/lasswellt/govee-homeassistant/badges/versions.svg?v=3" width="99%" />

<img alt="GitHub star growth" src="https://raw.githubusercontent.com/lasswellt/govee-homeassistant/badges/stars-trend.svg?v=1" width="99%" />

</div>

<sub>**Active installs** counts only versions **released by this repository** — other `govee` forks and legacy installs sharing the same domain are excluded — and reflects Home Assistant instances opted into Usage‑level analytics, so true usage is higher. **Govee API status** pings `openapi.api.govee.com` and `app2.govee.com` hourly: round of red bars on the right = an outage today, not a problem with your setup. Both graphs update automatically via GitHub Actions ([uptime](.github/workflows/uptime.yml) · [install‑stats](.github/workflows/install-stats.yml)).</sub>

---

## What this is

A custom component that talks to Govee's cloud. Add your Govee API key and your devices show up in Home Assistant. Add your Govee account email/password as well and you also get **real‑time updates** (push) instead of polling alone, plus support for **hub‑based leak sensors**. Devices with Govee's **LAN API** enabled are additionally controlled **locally, automatically** — with the cloud as fallback.

It is **capability‑based**: entities are created from the capabilities Govee reports for each device, not a hard‑coded SKU list — so new models in a known device class generally work without an update. A handful of things Govee's API can't express are keyed to specific models (leak sensors and their hubs, presence sensors, thermometers absent from the developer API, and models that report Fahrenheit without saying so); everything else is derived from what the device advertises.

> **Cloud / WiFi devices only.** Bluetooth‑only devices (e.g. a standalone H5075 thermometer with no gateway) don't appear in Govee's cloud API. For those, use Home Assistant's first‑party [**Govee Bluetooth (`govee_ble`)**](https://www.home-assistant.io/integrations/govee_ble/) integration. The two can run side by side.

---

## How this compares

Govee in Home Assistant has several integrations, and it's easy to pick one that can't control your devices. Quick orientation:

| Integration | How it talks to Govee | Scenes / RGBIC segments | Non‑light devices | Notes |
|---|---|---|---|---|
| **This integration** | Cloud API v2 **+ AWS IoT MQTT push + local LAN (auto)** | ✅ Yes | Plugs, fans, humidifiers, heaters, sensors, leak hubs | Full feature set; push updates; LAN‑enabled lights controlled locally with cloud fallback; handles Govee's 2026 email‑2FA login |
| [`govee_light_local`](https://www.home-assistant.io/integrations/govee_light_local/) (HA built‑in) | LAN UDP | ❌ No | Lights only | Fast & local, but on/off + brightness + color only, and only models with LAN control enabled |
| [`govee_ble`](https://www.home-assistant.io/integrations/govee_ble/) (HA built‑in) | Bluetooth | ❌ No | Sensors only | Read‑only sensors — **no light control** |
| [govee2mqtt](https://github.com/wez/govee2mqtt) | LAN + cloud + MQTT | ✅ Yes | Wide | Most capable, but requires a separate MQTT broker/add‑on to run |
| [goveelife](https://github.com/disforw/goveelife) | Cloud OpenAPI v2 | ✅ Yes | Best for appliances | Polling‑only; strong on heaters/fans/humidifiers |

**Why pick this one:**

- **Full control of cloud‑only WiFi devices.** Many bulbs/strips (e.g. H6099) have **no LAN API** and **no light control over BLE** — the cloud path is the only way to get scenes, RGBIC segments, music mode and DreamView. The HA built‑in LAN/BLE integrations can't do this; people often conclude "Govee + HA is broken" when really they're using the wrong integration for the device.
- **MQTT push, not just polling.** Real‑time state arrives over AWS IoT, which also eases the Govee cloud rate limits (100 req/min, 10,000/day) that poll‑only integrations can hit on larger setups.
- **Local LAN control, zero setup.** Devices with Govee's LAN API enabled are discovered automatically and get local reads plus verified local writes (power, brightness, color, color temperature) — no toggle to flip, no broker to run. Every LAN write is confirmed by reading the device back; if it doesn't confirm, the command falls through to MQTT/REST so a device is never stranded. This also rescues devices whose color changes Govee's cloud accepts and then never delivers.
- **Resilient account login.** Govee added mandatory email **2FA** in 2026, which silently broke older account‑login integrations at startup. This one handles 2FA in an interactive setup/reconfigure flow and caches IoT credentials across reloads.
- **No extra infrastructure.** Full features without standing up a separate MQTT broker the way a bridge‑style setup (govee2mqtt) requires.

---

## Supported Govee devices

| Category | Examples | Entities you get |
|---|---|---|
| **Lights** (strips, bulbs, bars, TV backlights, sync boxes) | H619x, H61xx, H6058, H6099, H66A0, H6604 | Light (on/off, brightness, RGB, color temp), scene & DIY selectors, music‑mode switch, DreamView switch; sync boxes return to their HDMI/Video source when you clear the scene, and the H6604 can report its HDMI signal (opt-in) |
| **RGBIC lights** | H619C, H6198, H60A6, H1270 | Everything above **plus** per‑segment color control (see [Segments](#rgbic-segment-control)); Ceiling Light Pro (H60A6) adds main‑light and ambient/backlight‑ring switches that show the light's own report with account login (optimistic with an API key only), and the H1270 gets an independently switchable main panel |
| **Bubble projector** | H1811 | Whole‑projector light, scene selectors and, with account login, five ambient lights and a **Bubble light** (color and brightness each) plus **Bubble flow** and **Bubble direction** controls (see [H1811 projector](#h1811-bubble-projector)) |
| **Multi‑zone lamps** | H60B0, H60B2, H60B3 | Per‑zone on/off switches (Light Zone 1/2/3); the H60B3 uplighter adds Nebula/Side/Bottom light switches, the H60B0 Ripple and Side lights (color, color temperature, brightness) and a Bottom light (color temperature, brightness), any two on at once as on the lamp |
| **Smart plugs / sockets** | H5080, H5083, H5089, H5160, H5161 | Switch; outlet extenders (H5089) expose each outlet separately **plus** an RGB Night Light; three‑outlet strips (H5160/H5161) get per‑outlet switches with account login that follow the strip’s own outlet reports |
| **Ceiling fan + light combos** | H1310, H1370 | Separate Main Light & Background Light **and** a Fan entity (on/off, speed, reverse, oscillation). Govee's cloud never reports the fan's state, so with account login the integration reads it from the fan's own push frames — the entity follows the remote and the app; without it, state is what HA last sent |
| **Tower / pedestal fans** | H7101, H7102, H7106, H7107 | Fan (speed, oscillation, preset modes); on the Tower Fan 2 (H7107) oscillation needs account login — see below |
| **Air purifiers** | H7120–H7127 | Fan / work modes, filter‑life sensor, air‑quality (AQI) sensor, optional nightlight |
| **Humidifiers & dehumidifiers** | H7140, H7141, H7150, H7151, H7152 | Modes + target‑humidity setpoint; dehumidifiers add a **Water Tank Full** sensor (real‑time event push, API key only) with a paired **Clear Water Alert** button; with account login the H7150's sensor instead follows the bucket switch in its AWS IoT push and clears itself, so it gets no button. The H7150, H7151 and H7152 get live **Temperature** / **Humidity** (the unit's own sensor) decoded from that push — account login required (they stay unknown with an API key only), and they update when the device pushes; an H7150 in Bluetooth range also reads them locally every minute, with or without account login ([details](#h7150-dehumidifier-over-bluetooth)). The pump model (H7152) also gets a **Pump State** problem sensor and a **Mode** (Pump / Water Tank) sensor |
| **Aroma diffusers** | H7161 | Power switch + light/mist scene selector |
| **Space heaters** | H7130, H7131, H713B, H721C | Power switch, target‑temperature number, auto‑stop switch; temperature unit follows what the device itself reports |
| **Kettles** | H717A, H7170, H7175, H7173 | Water heater (target, brew modes, power), Brew mode selector, power switch, water‑temperature and status sensors; H717A keep warm, preset temperatures and beep (unit follows what the kettle declares); see [Kettles](#kettles) |
| **Thermometers / hygrometers** | H5053, H5075, H5103, H5107, H5109, H5110, H5111, H5112, H5179, H5220, H5301, H5310 | Temperature & humidity sensors, **Battery** (account login) + a "Last Changed" timestamp; gateway‑bridged models (H5301/H5310 via an H5044) nest under the hub; models that report °F without saying so are converted automatically |
| **Probe (cooking) thermometers** | H5192 | Core and ambient temperature per probe, plus the four alarm limits as editable numbers. These are **pull** devices — they answer a read and otherwise stay silent — so a **Live polling** switch (off by default, to spare the battery) controls whether readings update |
| **Air‑quality & CO₂ monitors** | H5106, H5140 | CO₂ (ppm), air‑quality (AQI), temperature & humidity sensors |
| **Presence sensors** | H5127 | Occupancy binary sensor, updated in real time over MQTT |
| **Leak sensors** | H5054, H5055, H5058, H5059 (via an H5040/H5043/H5044 hub) | Moisture binary sensor, battery, sensor/gateway connectivity, last‑wet timestamp, button‑press event; standalone detectors (H5054) also get a **Clear leak alert** button (account login) |

Don't see your device, or a capability is missing? [Open an issue](https://github.com/lasswellt/govee-homeassistant/issues) with a diagnostics download (see [Diagnostics](#diagnostics--debug-logging)).

---

## How to install Govee in Home Assistant

### HACS (recommended)

1. HACS → **⋮** → **Custom repositories**
2. Repository: `https://github.com/lasswellt/govee-homeassistant`, Category: **Integration**
3. Install **Govee Cloud Integration**, then **restart Home Assistant**

### Manual

Copy `custom_components/govee/` into your Home Assistant `config/custom_components/` directory and restart.

---

## Set up

### 1. Get a Govee API key

In the **Govee Home** app: **Profile → Settings (gear) → Apply for API Key**. You'll receive it by email, usually within minutes.

### 2. Add the integration

**Settings** > **Devices & services** > **Add integration** > **Govee Cloud Integration**, then paste your API key. Each Govee API key can be added once; adding the same key again is refused.

The API key alone gives you device control and **polling** for state.

If a Govee device is advertising over Bluetooth near your Home Assistant host, the integration may also appear under **Settings** > **Devices & services** > **Discovered**. Selecting **Configure** there leads to the same API key step; **Ignore** hides the card if you don't want the integration.

### 3. (Optional but recommended) Add account login for real‑time updates

In the same setup flow you can enter your **Govee account email and password**. This enables:

- **Real‑time push updates** over AWS IoT MQTT (no waiting for the next poll)
- **Leak‑sensor support** (H5054 / H5055 / H5058 / H5059 via an H5040/H5043/H5044 hub)
- **Battery levels** on battery‑powered sensors — the developer API doesn't expose them at all
- **Thermometers the developer API doesn't return** (e.g. H5301, H5310), and readings for those it returns empty (e.g. H5179, H5112)
- **Oscillation on the Tower Fan 2 (H7107)** — the developer API's oscillation toggle is accepted but does nothing on this fan; with account login the integration sends the raw frame the fan actually obeys
- **MQTT‑based control**, if you turn it on in options

#### Two‑factor (email code)

Since 2026 Govee requires email verification for account login. If your account has it on, the flow will pause, Govee emails you a **code**, and you enter it to finish. The code expires in ~15 minutes. Credentials are stored in Home Assistant's config entry storage (never in YAML), and they are redacted from logs and diagnostics downloads.

> Account login is optional. Without it, the integration runs in polling‑only mode and everything except the features listed above still works. You can add or remove it later via **⋮ → Reconfigure** without losing your devices.

---

## Configuration options

After setup, open **Settings** > **Devices & services** > **Govee Cloud Integration** > **Configure**:

| Option | Default | What it does |
|---|---|---|
| **Polling interval (seconds)** | `60` | How often to poll the cloud for state (30–300). MQTT and LAN updates arrive between polls. |
| **Probe thermometer polling interval (seconds)** | `30` | How often an armed probe thermometer (H5192, with its **Live polling** switch on) is read over AWS IoT (10–600). Costs battery, not API quota; leave the switch off when you are not cooking. |
| **Leak sensor polling interval (seconds)** | `120` | How often standalone RF water detectors (e.g. H5054) are checked for a leak (60–3600). These have no push channel, so a leak surfaces with up to this much delay — lower reacts faster but makes more account API calls. Needs account login; ignored if you have no such detectors. |
| **MQTT status re-query interval (seconds)** | `300` | How often every device with a known AWS IoT topic is asked for its current status (60–3600, or `0` to turn it off). Devices mostly answer queries rather than push on their own — this mirrors what the Govee app does while its device list is on screen — so it is what keeps push‑only readings such as the H7152's pump state and temperature fresh without the app open. Queries go out one device per second; if AWS IoT closes the session right after the same device's query twice, that device is left out of the sweep until the next reload (a warning names it) so the other devices and real‑time updates keep working. Needs account login; ignored when MQTT is unavailable. |
| **Temperature unit from Govee API (thermometers)** | `Auto` | Govee returns thermometer values in the device's app unit with **no** unit metadata. **Auto** (default) reads your account's own °C/°F preference where Govee exposes it, falls back to converting the models known to report Fahrenheit, and trusts the rest; pick **Fahrenheit** if a reading still looks ~1.8× too high (e.g. 74 instead of 23), or **Celsius** to never convert. |
| **Enable group devices** | `off` | Surface the device groups you created in the Govee app as single light entities (on/off only; state is best‑effort). |
| **Enable scene selector** | `on` | Create a per‑device dropdown to activate Govee scenes. |
| **Tap-to-Run scenes** | `off` | Create a scene for each Tap-to-Run from the Govee app. Needs the Govee account email/password sign-in. See [Tap-to-Run](#tap-to-run). |
| **Enable DIY scene selector** | `on` | Create a per‑device dropdown for your DIY scenes. |
| **Expose per‑device transport connectivity sensors** | `off` | Add diagnostic binary sensors showing each device's MQTT/BLE/LAN reachability. |
| **Send power, brightness, and color over MQTT (faster, experimental)** | `off` | Routes those commands through Govee's MQTT channel instead of the REST API — lower latency, bypasses REST rate limits. Requires account login; falls back to REST automatically. Uses an undocumented channel, so leave off if commands misbehave. |
| **Confirm light commands and resend dropped ones** | `off` | After a power-off, brightness, colour or colour-temperature command to a light, waits a few seconds for the light's own AWS IoT report and resends the command once over the cloud API if it still shows the old value. See [Confirming light commands](#confirming-light-commands-confirm_commands). |
| **LAN device addresses / subnets (advanced)** | *(blank)* | Only needed when LAN‑enabled devices sit on a different subnet/VLAN than Home Assistant. Comma‑separated IPs, broadcast addresses, and/or CIDR subnets (/24 or smaller). Leave blank when everything shares HA's network — discovery is automatic. Enter `off` to disable LAN discovery and local control entirely. Pin a device with `device_id=ip` (for example `AA:BB:CC:DD:EE:FF:00:11=10.20.0.51`) when its scan reply cannot cross the VLAN; add a trailing `!` only for firmware that accepts LAN commands but never answers a status read, which turns off the LAN health checks for that device. |
| **Bluetooth-only devices (advanced)** | *(blank)* | Only for an H6604 AI Sync Box the Govee cloud no longer lists, for example after it was paired to Matter. Enter its Govee device ID (`AA:BB:CC:DD:EE:FF:00:11`) or Bluetooth MAC (`AA:BB:CC:DD:EE:FF`), comma‑separated. It gets a **DreamView** switch that returns it to video sync over Bluetooth, through a connectable adapter or ESPHome Bluetooth proxy in range. The box is never polled over the cloud, and an entry the cloud does list is ignored. |
| **Report H6604 HDMI signal over Bluetooth** | `off` | Adds an **HDMI signal** sensor to each H6604 AI Sync Box, read over Bluetooth. See [H6604 HDMI signal](#h6604-ai-sync-box-hdmi-signal-sensor). |

RGBIC devices get a second step after submitting, where you choose a **segment mode** for each device individually — see [Segments](#rgbic-segment-control).

---

## Real-time updates & local LAN control

With account login configured, the integration maintains an AWS IoT MQTT connection and applies state changes the moment they happen. Without it, state comes from polling on your configured interval. Devices you add to your Govee account later are picked up without a restart: the device list is re-read every 5 minutes and the integration reloads itself when a new device appears. A **"Govee Integration"** device exposes diagnostics for this: API rate‑limit remaining (with `requests_today`, `requests_last_24h`, `requests_per_hour` and `daily_limit` attributes — Govee never reports the daily figure, so it is counted locally as a lower bound), MQTT status, and a **"Last MQTT Received"** timestamp. The rate-limit and timestamp sensors are disabled by default; enable them from the device page when you need them.

Every device also gets two diagnostic timestamps — **Last Update Received** and **Last Command Sent**, disabled by default — plus a **Connectivity** binary sensor and a **Connection Mode** sensor that names the transport actually carrying the device (`ble`, `lan`, `mqtt`, `cloud_api` or `unavailable`). Turning on **Expose per‑device transport connectivity sensors** adds one reachability sensor per transport (Cloud API, MQTT, Bluetooth, LAN) for pinpointing which path a device is actually using.

**Local LAN control is automatic.** If a device has Govee's LAN API turned on (Govee Home app → device settings → LAN Control), the integration finds it via a periodic local discovery scan and starts using the LAN for state reads and for **power, brightness, color and color temperature** commands — no option to enable. Every LAN write is **verified by reading the device back**; an unconfirmed write falls through to MQTT/REST instantly, and a device that stops answering is demoted back to cloud transports until it reappears. Devices on another subnet/VLAN can be reached via the **LAN device addresses** option (see above).

This matters beyond speed: Govee's cloud sometimes answers a color command with `success` and never delivers it to the device (the light doesn't change, and nothing reports an error). Sending color locally sidesteps the cloud entirely — see [Colors don't apply](#troubleshooting).

**Command routing.** Each command takes the fastest eligible transport, falling back automatically on errors: **BLE → LAN → MQTT → cloud REST**. LAN carries power, brightness, color and color temperature — exactly the four values a device reports back, which is what makes verify‑by‑read possible. MQTT (opt‑in) carries power, brightness and color. Automatic direct BLE control is deliberately limited to the models confirmed to honour it: the H6199, the H6008, the H6076, the H1270 over the encrypted BLE transport its firmware requires, and the H6604 AI Sync Box over its own encrypted transport (colour and video mode; see below). An experimental H6104 opt-in is also available, as described below. Other models (the H6072 among them) advertise Bluetooth but silently drop writes, so they are never sent BLE commands. The H7150 dehumidifier's power, target and fan speed also go over Bluetooth when it is in range (see below). Everything else — scenes, segments, music mode, work modes (other than the H7150's Auto target and fan speed above), toggles — always goes over the cloud API, with one more exception: Tower Fan 2 (H7107) oscillation goes over the AWS IoT session when account login is configured, because the cloud toggle is a no-op on that fan.

### H6604 AI Sync Box: back to video sync over Bluetooth

The cloud API cannot put an H6604 back into video sync after a colour or scene: a cloud DreamView write doesn't restore it, and re-selecting the HDMI input leaves the scene running (#48). When a connectable Bluetooth adapter or ESPHome Bluetooth proxy can reach the box, the **DreamView** switch and clearing the scene send the box's own video-mode command over Bluetooth instead, and report failure if the box doesn't acknowledge it. The box only needs to be in Bluetooth range; it can be on Govee Wi-Fi or paired to Matter. A Matter-paired box disappears from the cloud device list, so add it under **Bluetooth-only devices** (above).

Only **colour and video sync** are hardware-verified over direct Bluetooth. Power and brightness retain their existing non-BLE transports; their H6604 BLE frames (including the brightness scale) are not enabled. Each successful BLE command reuses the connection and releases it after 120 seconds of inactivity, temporarily occupying a proxy slot and the box's single Bluetooth link.

When Bluetooth is ineligible (for example out of range or in retry backoff), cloud-listed boxes retain the previous REST/AWS IoT DreamView path and HDMI-source scene-clear fallback. Those paths are not proof that video sync was restored. An attempted BLE video write that fails does **not** fall back or clear the scene. Bluetooth-only boxes never fall back to the cloud: before their first connectable advertisement, or while Bluetooth is unavailable, commands raise a translated error. Their availability follows current Bluetooth presence/connection and retry backoff, not the last optimistic online flag.

The H6604-specific video frame also applies to AWS IoT passthrough when direct Bluetooth is not used. That passthrough frame has **not** been hardware-tested; only the direct-BLE colour/video path has.

### H6604 AI Sync Box: HDMI signal sensor

When its HDMI source stops (a PC or console asleep), the box stays powered on and in video mode and goes dark by itself, so power and DreamView keep reporting "on". Turn on **Govee → Configure → Report H6604 HDMI signal over Bluetooth** to add an **HDMI signal** binary sensor to each H6604: on while the selected HDMI input has a picture, off when it doesn't. It is the same flag behind the Govee app's "HDMI port is not connected to the playback source" notice.

- Needs a connectable Bluetooth adapter or ESPHome Bluetooth proxy in range. Works for cloud-listed and Bluetooth-only boxes.
- Read once per poll (60 s by default). A connection opened only for the read is released straight away, so the Govee app and other proxy users aren't locked out; a connection already open for a command is reused and not extended. While a connection is open the box also announces changes itself, and the sensor updates at once.
- Unknown until the first reply. A missed read keeps the last value; the sensor goes unavailable when Bluetooth can't reach the box or the last reading is older than three polls (at least five minutes). A missed read never counts as "no signal" and doesn't delay later commands.
- It reports whether the selected input has a picture, not whether the LEDs are lit (brightness, scenes and colour modes are separate).

Hardware-verified on one H6604 (firmware 1.01.02, paired to Matter, through an ESPHome proxy) with one HDMI input. Other firmware and inputs are untested.

### Experimental H6104 TV backlight Bluetooth control

Enable **Govee → Configure → Enable experimental H6104 Bluetooth control** to
use a connectable Home Assistant Bluetooth adapter or ESPHome Bluetooth proxy.
Keep the light in your Govee account for discovery and configuration. The
experimental option is disabled by default and applies only to H6104.

The H6104 uses its legacy FFE0/FFE1 Bluetooth UART for power, brightness, RGB,
TV/DreamView and music controls. The **DreamView** switch selects camera/TV mode;
selecting a solid color or music clears TV mode. **TV sensitivity** changes the
camera response, and **TV screen area** selects part or all of the screen. These
settings restore locally and are sent immediately if TV mode is active. They do
not change camera frame rate or calibration. Music effects and sensitivity use
the legacy device protocol and may vary with firmware.

The Bluetooth connection is released after five idle seconds to free the proxy
slot, and reconnects for commands and periodic status reads. Seeing Bluetooth
**Disconnected** while idle is expected. The Govee app or another controller can
compete for that connection. If the device ignores commands, disable the option
and collect integration diagnostics before trying a different protocol.

Status readback uses checksummed AA01 power, AA04 brightness, AA05 mode/color and
EE20 brightness reports. Received values correct optimistic state and temporarily
win over stale cloud readings; newer commands and MQTT changes take precedence.
Missing, unknown or malformed replies do not fabricate state. Kelvin values are
not inferred from tint replies. Firmware support varies; an all-zero OFF reply
is trusted only after an ON reply establishes power-read support, because OFF is
identical to an echoed query. Test ON before OFF after a reload.

Idle monitoring follows the integration polling cadence rather than maintaining
a continuous connection. Diagnostics include bounded accepted/candidate status
frames and per-query results. Command delivery alone does not establish physical
success. H6104 TV mode requires Bluetooth when this option is enabled; it cannot
fall back to the unsupported cloud DreamView toggle.

### H7150 dehumidifier over Bluetooth

When a connectable Bluetooth adapter or ESPHome Bluetooth proxy can reach an H7150, the integration also talks to it directly. No option is needed. The unit answers the same plaintext status frames it pushes to the cloud, so:

- **Readings every minute.** Once a minute it connects, reads power, the Auto target, temperature/humidity and the bucket switch, and disconnects at once. Mode and fan speed changes made on the unit or in the Govee app still arrive through the cloud. This holds a proxy slot for a few seconds per minute (longer when the signal is weak), not permanently. Temperature and humidity then move every minute instead of every ~5 minutes, and they work with an API key only (no account login).
- **Local commands.** Power, Auto with a target humidity, and fan speed (Low/High) are written over Bluetooth first, and count as done only when the unit acknowledges and a read-back shows the new value; otherwise the command goes to the cloud as before. The target is the one the unit itself reports, because the cloud's target write does not move the H7150's setpoint. Dryer mode stays on the cloud (not yet tested).
- **Diagnostics.** The **Connection Mode** sensor shows `ble` while the unit answers; the per-transport connectivity sensors show Bluetooth next to MQTT and the Cloud API. A **Last Bluetooth Reading** timestamp (disabled by default) and a `dehumidifier_ble` block in diagnostics show the last read, write and error.

The cloud stays in use for everything else, including real-time change pushes, which arrive within a second; the unit is found by its Wi-Fi MAC (its Bluetooth address is the next one). After three failed Bluetooth connections in a row the integration pauses the local reads for 5 minutes, doubling to 30. Power and fan speed use the cloud during a pause; a new target still tries Bluetooth first, because the cloud cannot change it.

Commands always use optimistic updates, so the UI reflects your action immediately and reconciles with the next confirmed state. MQTT publishes are acknowledged by the broker (QoS 1); an unacknowledged send falls through to REST rather than being reported as success.

### Confirming light commands (`confirm_commands`)

Govee's cloud occasionally answers a command with `success` and never delivers it, and an MQTT publish is never acknowledged by the device. LAN writes are already read back; turning on **Confirm light commands and resend dropped ones** gives cloud and MQTT commands to lights the same safety net:

- After a power-off, brightness, colour or colour-temperature command, the integration waits a few seconds for the light's own AWS IoT report and, if none arrives, sends it **one** status query (subject to the same rules as the periodic re-query).
- If the report still shows the value from before the command, the command is **resent once** over the cloud API. A resend is never confirmed again, and it is skipped when it would not fit the daily request budget or the per-minute reserve, or while a 429 back-off is active.
- If something else changed the light in the meantime (the app, a button), nothing is resent.
- **Lights only.** Kettles, heaters, humidifiers, fans and other appliances are never resent, groups are skipped, and a power-on is never resent.

The cost is one status query per light command and, only for a dropped command, one extra cloud request. It needs account login, and lights that have not reported over AWS IoT yet are left as they are. Counters (`confirmed`, `resent`, `unconfirmed`, `unverified`, `skipped_budget`, `superseded`) per light appear under `command_confirm` in the diagnostics download.

---

## RGBIC segment control

For RGBIC strips/bars you can control individual lighting segments. After saving the options you're asked which RGBIC devices to configure, then a mode for **each one separately** — so a 14‑segment strip can be Individual while a bar you only ever set as a whole is Grouped:

- **Individual** (default) — one light entity per segment, for maximum control.
- **Grouped** — a single "Segments" entity that sets all segments together.
- **Both** — the grouped entity alongside the individual ones, so you can paint segments and still switch them together.
- **Disabled** — no segment entities.

Segment colors aren't reliably returned by the API, so segment entities keep optimistic state and restore it across restarts. The [H1811 projector](#h1811-bubble-projector) is the exception.

**H8057 fourth segment:** the Platform API advertises brightness indices 0–3 but RGB indices 0–2;
RGB writes to index 3 are rejected with application-level 400 "Parameter value out of range."
The four existing segment entities keep their identities. Segment 4 color (including black for off)
uses the existing AWS IoT `ptReal` passthrough with mask `0x000008`, so configure Govee account login
and keep MQTT connected. Segments 1–3 retain their REST route; brightness routing is unchanged.
For a mixed `govee.set_segment_color` or grouped-entity request, lower indices go to REST first,
then index 3 goes to MQTT. Success requires both parts; a failure can leave a partially applied
request. If passthrough is unavailable or publishing fails, Home Assistant reports an error with
connection/retry guidance and never retries index 3 through REST. Lower-index writes remain usable.
Only Segment 4 RGB has been verified on H8057 hardware: the masked blue command independently
turned the fourth physical segment blue. This does not establish private support for other indices
or segment brightness.

There's also an action for automations. `device_id` accepts the Home Assistant device (what the device picker produces) or the Govee device ID:

```yaml
action: govee.set_segment_color
data:
  device_id: "AA:BB:CC:DD:EE:FF:00:11"
  segments: [0, 1, 2]
  rgb_color: [255, 0, 0]
```

### H1811 bubble projector

With the Govee account login, the H1811 gets Segments 1–5 (the ambient lights, clockwise from 12 o'clock), a **Bubble light**, a **Bubble flow** number (0–100) and a **Bubble direction** select (Rising or Sinking; the app calls these counterclockwise and clockwise; needs projector firmware 1.00.07, and stays unavailable until the projector reports a direction). Each light has its own color and brightness, and the segment modes above and `govee.set_segment_color` apply to them (the bubble light is index 5). These entities are not created with an API key only, because the developer API has no control for them.

- **Reported state.** The individual lights and Bubble flow show what the projector reports. The grouped "Segments" entity shows what Home Assistant last set.
- **White.** The bubble light has its own white emitter, used only for exact white. Setting it to a color with red, green and blue all at 250 or higher sends `255, 255, 255`. This applies to the Bubble light, the grouped entity and `govee.set_segment_color`, not to the whole‑projector light.
- **All lights are sent together.** The projector has no single‑light command, so each change sends all six lights, the flow rate and the direction. After changing the projector in the Govee app or with a Tap-to-Run, wait for its next status report, or run `govee.request_status`, before changing a light, the flow or the direction in Home Assistant; otherwise the older values can come back.
- **Changing several lights.** Changes that arrive within 0.1 seconds of each other, such as those from a Home Assistant scene or a light group, are sent together. Actions run one after another in a script each send their own update, which is slower; use one `govee.set_segment_color` action, a scene or parallel actions.
- **Power.** All six lights show as off while the projector is off. Turning one on powers the projector, which also lights the others that still have a color.
- **Scenes.** Changing a light or the flow rate is expected to end a running scene. If no flow rate has been reported since startup, a light change asks the projector for it first, and sends 50 only if none arrives within about 5 seconds.
- **Connection.** These controls use AWS IoT only, with no LAN or cloud API fallback. If the projector's current values are unknown, they are requested first; if none arrive, the action fails and can be retried.

---

## Scenes, DIY, music & DreamView

- **Scenes / DIY scenes** — activated through per‑device select dropdowns (toggle in options); scenes are also offered as **effects** on the light entity, so `light.turn_on` with `effect:` works in automations. The API doesn't reliably report the active scene, so the selection is preserved optimistically and cleared when you switch to another mode (color, color temp, music, etc.).
- **Music mode** — exposed as a switch on capable lights. Turning it on sends the first mode the device advertises, then remembers the one you last picked from the **Music Mode** select. The available modes are whatever Govee's API lists for the model — app‑only music scenes cannot be selected from HA.
- **DreamView / video sync** — exposed as a switch on capable backlights. On models whose cloud toggle is rejected (e.g. H605C), the switch engages video mode over the AWS IoT session; turning it off restores your last colour, which is how the device leaves video mode. The H6099 and H605C also get a **DreamView sync mode** select (H605C: Vivid, Smooth or Single color, each as Movie or Game); on the H605C it follows changes made in the Govee app.
- Use the **`govee.refresh_scenes`** service, or a device's **Refresh scenes** button, to re‑pull its scenes and DIY scenes without a reload (the service takes an optional `device_id`).

### Tap-to-Run

Turn on **Tap-to-Run scenes** in the options (it needs the account login) and each Tap-to-Run from the Govee app becomes a scene on the **Govee Integration** device, named `Tap-to-Run <name>`. Activate it with `scene.turn_on`. It sends the same stored commands the app sends, in order.

- The list refreshes every 24 hours; reload the integration to pick up changes sooner.
- Tap-to-Runs whose steps only work over Bluetooth, or that only use automations, are skipped.
- The scenes are unavailable while the MQTT connection is down.

---

## Device groups

Enable **group devices** in options to surface Govee‑app groups as single light entities. A command to a group is sent once and fanned out to all members by Govee's cloud, which syncs better than grouping the same lights with Home Assistant helpers (those fire separate commands that arrive at slightly different times). Group state is best‑effort (groups can't be polled), and group lights support on/off only, because Govee's API reports only `powerSwitch` for groups.

---

## Thermometers & sensors

Thermometer/hygrometer readings (H5103, H5107, H5109, H5179, …) come from Govee's **cloud**, which only refreshes them on its own schedule:

- **WiFi‑native sensors** (e.g. H5179): on the order of ~10 minutes.
- **Bluetooth sensors behind a gateway** (e.g. H5075/H5110 through an **H5151** WiFi gateway): the gateway batch‑uploads infrequently — often many minutes (observed ~15–60 min; the exact interval is Govee's, not guaranteed).

So a reading can look "frozen" while polling is perfectly healthy — it's the latest value Govee has. This is a Govee cloud limitation, not an integration bug (govee2mqtt and homebridge‑govee hit the same wall, and AWS IoT MQTT carries no thermometer data at all). Each thermometer exposes a **"Last Changed"** diagnostic timestamp so you can see how old the value is.

**Battery & gateway‑bridged sensors.** Battery level for battery‑powered sensors (thermometers, leak detectors) comes from your Govee **account** data, so it needs account login (email/password) — an API key alone can't see it. It's refreshed every 5 minutes, so give it a few minutes after a restart before assuming it's missing. Sensors that reach the cloud through a hub are handled two different ways, depending on how Govee exposes them. Models the developer API doesn't return at all (H5301, H5310) are discovered from the **account device list** and nested under their hub. Models it does return but with empty readings (H5179, H5112) are discovered normally and only their *values* are read from the account data.

Some gateway‑bridged sensors are listed by Govee with no reading attached. When that happens the integration keeps polling the regular cloud API for them rather than assuming the account data will fill in, and switches over automatically if it ever does — so a sensor isn't left permanently blank because of which source Govee happened to populate.

**Temperature unit.** Govee reports thermometer values with no unit field, so the integration defaults to an **Auto** mode. Auto first looks for your account's own °C/°F display preference, which Govee exposes per device and which the cloud API mirrors when it returns the reading; where that isn't available it falls back to converting the models known to report Fahrenheit, and trusts everything else. If a reading is still ~1.8× off, set the unit explicitly in ⚙️ Configure — see [Configuration options](#configuration-options).

**Other sensors.** Air‑quality/CO₂ monitors (H5106, H5140) expose CO₂ (ppm), AQI, temperature and humidity from the cloud poll (not MQTT). The H5127 presence sensor reports **occupancy** in real time over MQTT. Dehumidifiers surface a **Water Tank Full** sensor driven by Govee's official event push (API key only — no account login needed); it fires when the tank is full **or** the bucket is pulled out. Govee never sends a "cleared" event, so the alert latches — surviving HA restarts — until you press the paired **Clear Water Alert** button after emptying/re‑inserting the tank; the sensor's `changed_at` attribute carries the last event/clear time for custom automations. With account login the H7150 needs no button and gets none: its status push carries the bucket switch, so the sensor turns on when the bucket is full or out and off once it is back, even when the event never arrives, and `changed_at` marks each change. An install that already has its button keeps it until you disable or delete it, so automations that press it keep working. None of these expose a live PM2.5 or room temp/humidity beyond what's listed — those are Bluetooth‑only in the Govee app.

**Want real‑time (~2 s) readings?** Govee thermometers broadcast over Bluetooth:

1. Enable Home Assistant's first‑party [**Govee Bluetooth (`govee_ble`)**](https://www.home-assistant.io/integrations/govee_ble/) for any sensor within Bluetooth range of your HA host.
2. For distant sensors, add an [**ESPHome Bluetooth proxy**](https://esphome.io/components/bluetooth_proxy.html) nearby.

---

## Kettles

All kettles get a power switch and a water‑temperature sensor whose unit follows what the kettle declares, even when the API‑unit option is set.

**H7175, H7170 and H7173.** A **water heater** entity carries the target temperature, the brew modes and power; the existing power switch keeps its entity and is named "Power". Mode states are fixed keys, shown translated: `off`, `custom_1`–`custom_4`, `green_tea`, `oolong_tea`, `coffee`, `black_tea_boil` and `manual` (a target set directly, with no preset). Choosing a mode while the kettle is off switches it on in that mode; setting the target selects `manual`. A **Brew mode** selector offers the same keys and only selects the mode, as the Govee app does; its options are what automations and dashboard buttons should use (`select.select_option` with `option: green_tea`, ...).

A kettle starts heating on command but does not report until asked, so after a command the integration re‑reads it twice (after 5 and 20 seconds) and polls a heating kettle every cycle, both only while the daily request budget allows. A value the kettle pushed, or a command just set, is kept over a cloud read that still shows the old value for up to 45 seconds.

With account login the kettle's real‑time push updates the water temperature and adds a **Heating status** sensor, **Keep warm** and **On base** binary sensors, a **Button** event for the kettle's own button, and diagnostic **Keep warm duration**, **Keep warm remaining** and **DIY slot** sensors (the custom slot the Govee app marks "DIY"). The push carries no unit, so its temperatures are used only once a cloud poll has told the integration the kettle's unit; that poll is never skipped.

**Custom slot labels.** Govee's API only calls the custom slots Custom 1–4. In ⚙️ Configure → *Kettle slot labels* you can give them labels (for example the names from the Govee app). Labels are display text only: the mode stays `custom_1`–`custom_4`, so automations keep working when a label changes, and the labels appear in the water heater's and Brew mode selector's `labels` attribute for dashboards.

**H717A.** Its cloud capabilities give it the **water heater** and **Brew mode** selector, with the app's mode names (Black Tea/Boil, Green Tea, Oolong Tea, Coffee) and `manual` for a temperature set directly (workMode 1). With account login, its AWS IoT frames are decoded too (layout in `docs/research/2026-12-12_h717a-kettle-frames.md`): live mode, target and water temperature (its cloud poll lags), heating status, keep warm and minutes left, **On base**, **No water** (it switched itself off empty, until lifted), **Fault** (`temp_ctrlerr` other than 0, taken as the E1/E2 the manual says to unplug for; never seen), the **Scheduled start** set in the app, and controls for **Keep warm**, **Keep warm duration** (30–120 min, while keep warm is on), each preset's **temperature** (°F) and **Beep alert**. Those controls are written as frames over AWS IoT (confirmed on hardware) and show only what the kettle reports back. As in the Govee app, a preset's temperature can be changed only while the kettle is off (the presets show as unavailable while it is on), and the kettle then selects that preset. Choosing a Brew mode or a target temperature selects it without switching the kettle on (with account login; over the cloud API alone, the kettle starts). A beep or unit change made in the app shows after the kettle's next full status. No button event (not confirmed on this kettle). Its frames are also recorded in diagnostics (`recent_frames`) and by the `custom_components.govee.kettle.capture` logger at `debug`. The H7170 shares the H7175 frames (verified on hardware); its button events are not confirmed.

---

## Known limitations

- Everything runs through Govee's cloud unless a device supports the LAN API or is within Bluetooth range; there is no fully local mode.
- The developer API allows 100 requests per minute and 10,000 per day per key. Every state poll costs one request per device, so large installs should raise the polling interval and let MQTT push carry the updates.
- Govee does not report the active scene, per-segment colors (except on the H1811), or several appliance settings, so those entities keep the last value the integration sent (optimistic state) and restore it across restarts.
- Thermometer readings refresh on Govee's schedule, typically every 10 minutes for Wi-Fi sensors and up to an hour for Bluetooth sensors behind a gateway; see [Thermometers & sensors](#thermometers--sensors).
- Account login, real-time MQTT, LAN control, and Bluetooth passthrough use undocumented interfaces that can stop working when Govee changes them. The developer API path is the stable one.
- Tap-to-Run scenes skip Tap-to-Runs whose steps only work over Bluetooth. They rely on Govee's private app API, which can change without notice.
- Other Bluetooth-only devices are not supported here; use Home Assistant's built-in `govee_ble` integration for those. The H6604's opt-in **Bluetooth-only devices** option is the exception described above.
- One Govee account carries one real-time session: two Home Assistant installs signed in to the same account evict each other from AWS IoT in turn. Use separate accounts.

---

## Services

Actions raise an error when a device is unknown or Govee rejects the command, so a failed step shows up in automation traces instead of passing silently.

- `govee.refresh_scenes` re-fetches the scene catalog from Govee, for one device or for every device when `device_id` is omitted.
- `govee.set_segment_color` sets the RGB color of specific segments on an RGBIC device.
- `govee.request_status` asks a device to report its status over the real‑time connection (account login), once or every `interval` seconds for `duration` seconds. It spends no cloud API requests; use it to follow a heating kettle closely. For a gateway such as the H5044, or a sensor behind one, it asks the gateway.

`device_id` accepts the Home Assistant device or the Govee device ID for every action.

| Action | Field | Meaning |
|---|---|---|
| `govee.refresh_scenes` | `device_id` (optional) | The device to refresh; omit it to refresh every device. |
| `govee.set_segment_color` | `device_id` (required) | The RGBIC light. |
| | `segments` (required) | List of segment indices counted from 0; an index beyond the device's segment count is rejected. |
| | `rgb_color` (required) | `[R, G, B]`, each 0 to 255. |
| `govee.request_status` | `device_id` (required) | The device to ask. |
| | `duration` (optional) | Keep asking for this many seconds, up to 120; 0 (default) asks once. |
| | `interval` (optional) | Seconds between queries, at least 3 (default 5). |

```yaml
action: govee.refresh_scenes
data:
  device_id: "AA:BB:CC:DD:EE:FF:00:11"
```

---

## Use cases

- Sync a room: put every RGBIC strip in an area on one scene from a single automation, then let the per-segment entities paint accents.
- React to sensors: a Govee leak sensor or thermometer feeds a notification or a heater automation without the Govee app.
- Cheap local control: strips with Govee's LAN API turned on are controlled locally with the cloud as fallback, so lights keep working during an internet outage.
- Appliances in the dashboard: fans, humidifiers, purifiers, and heaters show up as native Home Assistant entities with their modes and targets.

---

## Example automations

Warm-white evening scene with a red accent on the first two segments:

```yaml
alias: Evening strip
triggers:
  - trigger: sun
    event: sunset
actions:
  - action: light.turn_on
    target:
      entity_id: light.living_room_strip
    data:
      color_temp_kelvin: 2700
      brightness_pct: 60
  - action: govee.set_segment_color
    data:
      device_id: "AA:BB:CC:DD:EE:FF:00:11"
      segments: [0, 1]
      rgb_color: [255, 0, 0]
```

Notify when a leak sensor trips and clear the water-tank alert after a dehumidifier is emptied:

```yaml
alias: Leak alert
triggers:
  - trigger: state
    entity_id: binary_sensor.kitchen_sink_moisture
    to: "on"
actions:
  - action: notify.mobile_app_phone
    data:
      message: "Water detected under the kitchen sink"
```

```yaml
alias: Dehumidifier emptied
triggers:
  - trigger: state
    entity_id: binary_sensor.basement_dehumidifier_water_tank_full
    to: "off"
    for: "00:05:00"
actions:
  - action: button.press
    target:
      entity_id: button.basement_dehumidifier_clear_water_alert
```

---

## Removing the integration

1. Open **Settings** > **Devices & services** > **Govee Cloud Integration**.
2. Select the three-dot menu of the entry and choose **Delete**.
3. To uninstall the files as well, remove the integration in HACS (or delete `custom_components/govee/`) and restart Home Assistant.

Removing the entry deletes its devices and entities. Your Govee API key and account credentials are stored only in that entry, so nothing else needs cleaning up. A device that Govee no longer reports can be deleted individually from its device page.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Devices not showing up | They must be WiFi/cloud devices. Bluetooth‑only devices need [`govee_ble`](https://www.home-assistant.io/integrations/govee_ble/). |
| **Color doesn't apply** — on/off and scenes work, color changes nothing | Govee's cloud sometimes accepts a color command and never delivers it. Turn on **LAN Control** for the device in the Govee Home app so color is sent locally; if the device has no LAN API, enable **Send power, brightness, and color over MQTT** in ⚙️ Configure (needs account login). If neither works, the device firmware is ignoring the command — attach diagnostics to an issue. |
| Thermometer reads ~1.8× too high (e.g. 74 vs 23) | Set **Temperature unit from Govee API → Fahrenheit** in ⚙️ Configure. |
| Thermometer value looks "frozen" | Expected — Govee's cloud refreshes on its own cadence. See [Thermometers & sensors](#thermometers--sensors). |
| Sensor shows **Unknown** and never updates | Gateway‑bridged sensors depend on data Govee may not be publishing for your account. Grab a diagnostics download and open an issue — the `bff_device_values` section shows whether the reading exists at all. |
| Leak alert arrives late | Standalone RF detectors (H5054) have no push channel and are polled; lower the **Leak sensor polling interval**. Hub‑attached sensors (H5058/H5059) push in real time and aren't affected. |
| Leak sensor stays wet after it dried | A standalone detector (H5054) reads wet until its leak alert is marked read. Press the sensor's **Clear leak alert** button (the same request as the Govee app's **Read** button). If it is still wet, a new alert latches it again. |
| Battery missing on a sensor | Battery comes from your Govee **account** data, so account login is required — an API key alone can't see it. It's fetched every 5 minutes, so allow a few minutes after a restart. |
| A **"Govee real‑time updates unavailable"** repair appears | Real‑time push is down; polling keeps everything working. The integration retries with backoff and clears the repair itself when the connection returns (this can take a few minutes after an outage). If it stays, open the repair and select **Submit**: that retries the account sign‑in and reconnects. If a second repair then asks you to reconfigure, the account needs a verification code or a new password. Two Home Assistant installs on one Govee account will kick each other off AWS IoT in turn — use separate accounts. |
| A **"Govee API rate limited for …"** repair appears | Polling is spending the API budget faster than Govee allows. Open the repair and select **Submit** to double the polling interval (up to 300 s), or raise it yourself under **Configure**. |
| No real‑time updates / no leak sensors | Add your Govee account email/password (enables MQTT). API key alone is polling‑only. |
| Tower Fan 2 (H7107) oscillation does nothing | Govee's cloud accepts the toggle and the motor ignores it. Add account login — the integration then sends the frame the fan actually obeys. |
| Ceiling fan entity (H1310/H1370) doesn't follow the remote or the app | The cloud never reports fan state. Add account login so the fan's own push frames are read; without it the entity only knows what HA last sent. |
| Per‑outlet switches on an H5160/H5161 are unavailable | They exist only over the AWS IoT session — add account login. They are optimistic: they show what HA last set, not what the buttons or the app did. |
| LAN sensor shows Disconnected / device not found locally | Enable **LAN Control** for the device in the Govee Home app. Across subnets/VLANs, add the device's IP or subnet under **LAN device addresses** in ⚙️ Configure. |
| A **"Govee account requires verification"** or **"Govee account sign-in expired"** repair appears, or you are re‑prompted for a 2FA code | Reconfigure the integration (⋮ → **Reconfigure**) and complete the email‑code step; codes expire in ~15 minutes. A changed account password lands here too. |
| Rate‑limit warnings | The Govee API allows 100 requests/min and 10,000/day. Increase the polling interval if you have many devices, and disable the entities of devices you no longer use from the cloud — a device whose entities are all disabled is no longer polled. |

If something's still wrong, grab a diagnostics download (below) and [open an issue](https://github.com/lasswellt/govee-homeassistant/issues).

---

## Diagnostics & debug logging

> Steps below are for **Home Assistant 2026.x**. Diagnostics auto‑redact your API key, account credentials, tokens, and device MAC addresses, so they're safe to attach to a GitHub issue.

### Download diagnostics (best for most reports)

**Whole integration:**

1. **Settings → Devices & Services**
2. Click **Govee Cloud Integration**
3. On the integration's entry, open the **⋮** (three‑dot) menu → **Download diagnostics**
4. Attach the downloaded JSON to your issue

**A single device** (when only one device misbehaves):

1. **Settings → Devices & Services → Govee Cloud Integration → _N_ devices**
2. Open the device
3. **⋮** (top‑right) → **Download diagnostics**

The download includes each device's parsed state, the verbatim cloud response, the last MQTT push (with the raw status frames it carried, as `_op_frames`), per‑transport health (including LAN discovery results), a ring buffer of recent OpenAPI event pushes (e.g. water‑tank‑full), the MQTT connection loop's failure streak and last error, and — for leak‑sensor, gateway‑sensor and probe‑thermometer troubleshooting — recent hub and probe packets and a privacy‑safe summary of what the account API returns for each device.

The most useful section for "I pressed the button and nothing happened" reports is **`recent_commands`**: every recent control command with the exact payload sent, which transport carried it (cloud, LAN, MQTT or BLE), and how the device or cloud answered — including *why* a local write wasn't confirmed. If a command shows `success` there and the device still didn't react, that's strong evidence the problem is on Govee's side rather than in Home Assistant.

### Capture a debug log (no YAML needed)

Home Assistant can record a scoped debug log with one click:

1. **Settings → Devices & Services → Govee Cloud Integration**
2. On the entry's **⋮** menu → **Enable debug logging**
3. **Reproduce the problem** (toggle the device, wait for an update, etc.)
4. Return to the **⋮** menu → **Disable debug logging** — Home Assistant **automatically downloads** the log file
5. Attach it to your issue

<details>
<summary>YAML alternative (advanced)</summary>

Add to `configuration.yaml`, restart, reproduce, then collect from **Settings → System → Logs → Download full log**:

```yaml
logger:
  default: warning
  logs:
    custom_components.govee: debug
    custom_components.govee.api.auth: debug   # add for login / leak‑sensor issues
    aiomqtt: debug                            # add for real‑time / MQTT issues
```
</details>

### What to include in an issue

- The device **SKU / model** (e.g. `H6199`) and what's wrong
- A **diagnostics download** (and a **debug log** if it's a control/connectivity problem)
- Your Home Assistant and integration versions

---

## Contributing

Issues and PRs welcome. Development quick start:

```bash
# Tests, type-check, lint, format
pytest          # or: tox
mypy custom_components/govee
flake8 .
black .
```

Some conventions worth knowing before you open a PR:

- **Capability-based, not SKU-based.** Entities come from the capabilities Govee reports. Add a SKU allowlist entry only when the API genuinely can't express the difference — and put the evidence in a comment, the way `FAHRENHEIT_REPORTING_SKUS` and `SKU_SEGMENT_OVERRIDES` do.
- **Explain the *why* in comments.** Most of this codebase works around undocumented Govee behaviour. A comment saying what the code does is redundant; one saying which capture or issue proved it is not.
- **Tests carry the evidence.** Where a fix comes from a real capture, the test uses the real bytes. `tests/test_mqtt_multisync.py` and `tests/test_dual_probe.py` are the pattern.
- **CI runs on pull requests, including from forks.** A first-time contributor's first run needs a one-click approval from a maintainer; after that they run automatically. `test (3.14)`, `mypy`, `Check style formatting` (`black --check`), `HACS Action` and `Home Assistant Validation` must pass before a PR can merge — running `pytest` and `flake8` locally first still saves a round trip. Tests and `mypy` run on Python 3.14 against the newest Home Assistant that `pytest-homeassistant-custom-component` supports; the style job also byte-compiles the integration on Python 3.12, the oldest Python a supported Home Assistant runs on.

---

## Credits

### Origin

This integration began as **[LaggAt/hacs-govee](https://github.com/LaggAt/hacs-govee)** by **[@LaggAt](https://github.com/LaggAt)** (Florian Lagg), first published in August 2020. That work is the foundation everything here is built on — the original API client, the config flow, and the HACS packaging — and it remains the copyright holder in [LICENSE](LICENSE.txt). The current codebase has been substantially rewritten (Govee API v2, MQTT push, LAN control, the non-light platforms), but it exists because that came first. The two dozen people who contributed to `hacs-govee` between 2020 and 2022 are credited in that repository's own history rather than here, since their pull requests live there — the work is still in this lineage.

### Contributors

People who have landed code here, alphabetically:

[@anant-j](https://github.com/anant-j) ·
[@andreuSignes](https://github.com/andreuSignes) ·
[@brian6932](https://github.com/brian6932) ·
[@chrisns](https://github.com/chrisns) ·
[@Danimal4326](https://github.com/Danimal4326) ·
[@DerJusty92](https://github.com/DerJusty92) ·
[@dkalweit](https://github.com/dkalweit) ·
[@DUC750](https://github.com/DUC750) ·
[@JohnAposto83](https://github.com/JohnAposto83) ·
[@maxi07](https://github.com/maxi07) ·
[@momousta](https://github.com/momousta) ·
[@phylix](https://github.com/phylix) ·
[@thephw](https://github.com/thephw) ·
[@TomK](https://github.com/TomK) ·
[@tonyrsutton](https://github.com/tonyrsutton) ·
[@ymickler](https://github.com/ymickler) ·
[@yyolk](https://github.com/yyolk)

### Investigation and hardware testing

Govee's cloud API is undocumented in the places that matter most, and several fixes here exist only because someone with the hardware did the work to prove what was actually happening. This is not a thank-you list — each of these produced a specific result:

- **[@Araknus13](https://github.com/Araknus13)** — decoded the gateway thermometer frame format by pairing 30 on-the-hour captures against their own logged history, establishing `T[°C] = (byte13 + 112) / 10` to within 0.1 K and identifying bytes 9–12 as a big-endian timestamp. Two earlier candidate formulas were both wrong; their data is what separated them. ([#151](https://github.com/lasswellt/govee-homeassistant/issues/151))
- **[@chrisns](https://github.com/chrisns)** — separated two LAN failures that looked identical, with an A/B test across subnets proving the same command works from the device's own VLAN and is silently ignored from another. That distinction is the whole design of the `device_id=ip[!]` override. ([#164](https://github.com/lasswellt/govee-homeassistant/issues/164), [#131](https://github.com/lasswellt/govee-homeassistant/issues/131))
- **[@Danimal4326](https://github.com/Danimal4326)** — traced silent leak-detection failures to Govee writing alert strings with non-breaking spaces, which the matcher stripped only as ASCII. Found it down to the byte. ([#145](https://github.com/lasswellt/govee-homeassistant/issues/145))
- **[@andreuSignes](https://github.com/andreuSignes)** — identified the `elementRange` / `size.max` split behind phantom RGBIC segment entities, and verified the fix end-to-end on four live H7075 units. ([#161](https://github.com/lasswellt/govee-homeassistant/pull/161))
- **[@thephw](https://github.com/thephw)** — captured and decoded the gateway BLE relay path for the H5901 water timer, including establishing that the account certificate is policy-denied from the gateway command topic. ([#135](https://github.com/lasswellt/govee-homeassistant/issues/135))
- **[@Eschwinm](https://github.com/Eschwinm)** — tested all 15 advertised H7076 segments individually to establish which four indices actually move the light. ([#160](https://github.com/lasswellt/govee-homeassistant/issues/160))
- **[@DerJusty92](https://github.com/DerJusty92)** — reverse‑engineered the H5192 probe thermometer end to end: proved it is a pull device (a 10 K change with the app closed produced zero frames), mapped its registers against values set in the app, and shipped the support with the captured frames as test fixtures. ([#174](https://github.com/lasswellt/govee-homeassistant/issues/174), [#185](https://github.com/lasswellt/govee-homeassistant/pull/185))
- **[@JohnAposto83](https://github.com/JohnAposto83)** — read `main` before filing and cited the exact lines behind two silent credential failures, then hardware‑verified the Tower Fan 2 oscillation frame and contributed the fix. ([#178](https://github.com/lasswellt/govee-homeassistant/issues/178), [#179](https://github.com/lasswellt/govee-homeassistant/issues/179), [#176](https://github.com/lasswellt/govee-homeassistant/pull/176))
- **[@dkalweit](https://github.com/dkalweit)** — caught the H5310 gateway frame's ninth temperature bit from a capture spanning the rollover, which explained a "flipping" reading nobody could reproduce. ([#180](https://github.com/lasswellt/govee-homeassistant/pull/180))
- **[@ymickler](https://github.com/ymickler)** — found that the DreamView passthrough frame was byte‑for‑byte the `Scene(Sunset)` packet, and verified the video‑mode opcode on an H605C. ([#187](https://github.com/lasswellt/govee-homeassistant/pull/187))
- **[@MicroDraco](https://github.com/MicroDraco)** and **[@aloke-gupta](https://github.com/aloke-gupta)** — one diagnostics download each that pinned down, respectively, the H1310's device‑wide `onOff` masquerading as the light and the H5053's unlabelled Fahrenheit. ([#181](https://github.com/lasswellt/govee-homeassistant/issues/181), [#173](https://github.com/lasswellt/govee-homeassistant/issues/173))
- **[@ThomasADavis](https://github.com/ThomasADavis)** — reproduced a reported brightness fault in the Govee app itself, which is what identified it as firmware rather than an integration bug. ([#159](https://github.com/lasswellt/govee-homeassistant/issues/159))
- **[@matteotomasoni](https://github.com/matteotomasoni)**, **[@thrstnbecker](https://github.com/thrstnbecker)**, **[@mikejhendricks](https://github.com/mikejhendricks)**, **[@ftremblay91](https://github.com/ftremblay91)**, **[@CrazyLukas98](https://github.com/CrazyLukas98)**, **[@PaulTubeTV](https://github.com/PaulTubeTV)**, **[@kayandwill0306-cyber](https://github.com/kayandwill0306-cyber)** — diagnostics downloads and patient re-testing across multiple releases. Several root causes in this integration were found in their attachments, not in the code.

If you filed an issue with a diagnostics download attached, you probably made something here work. That is genuinely the most useful thing a user can do.

### Protocol research

Govee publishes no specification for the account API, the AWS IoT topics, the BLE packet formats or the LAN protocol. Everything the integration does on those paths was reverse-engineered, much of it first by other projects. Where this codebase relies on their findings, the source is cited in the comment next to the code:

- **[homebridge-govee](https://github.com/homebridge-plugins/homebridge-govee)** — account login flow, AWS IoT credential exchange, and the leak-sensor warning-message path
- **[wez/govee2mqtt](https://github.com/wez/govee2mqtt)** — device-settings schemas, LAN protocol details, and independent confirmation of several API quirks
- **[Beshelmek/govee_ble_lights](https://github.com/Beshelmek/govee_ble_lights)** — BLE command frame formats used for the passthrough (`ptReal`) path
- **[disforw/goveelife](https://github.com/disforw/goveelife)** — real-device capability fixtures used to cross-validate the parser
- **[constructorfleet/homebridge-ultimate-govee](https://github.com/constructorfleet/homebridge-ultimate-govee)** — mmWave presence-report decoding
- **[Bluetooth-Devices/govee-ble](https://github.com/Bluetooth-Devices/govee-ble)** — BLE advertisement formats
- **[Galorhallen/govee-local-api](https://github.com/Galorhallen/govee-local-api)** — LAN UDP discovery and control, also used by Home Assistant's built-in `govee_light_local`
- **[TheOneOgre/govee-cloud](https://github.com/TheOneOgre/govee-cloud)** — client-id derivation and account-API behaviour
- **[egold555](https://github.com/egold555/Govee-Reverse-Engineering)** and **[BeauJBurroughs](https://github.com/BeauJBurroughs/Govee-H6127-Reverse-Engineering)** — early BLE protocol reverse-engineering that most later work builds on

Detailed findings, byte maps and API shapes are documented in [`docs/govee-protocol-reference.md`](docs/govee-protocol-reference.md). What Govee's APIs actually returned for every model seen in a submitted diagnostics download — capabilities, state readback, account-list data — is catalogued per SKU in [`docs/device-catalog.md`](docs/device-catalog.md).

---

## Disclaimer & license

This is an unofficial integration and is not affiliated with or endorsed by Govee. "Govee" is a trademark of its respective owner. Use at your own risk.

The undocumented account API, MQTT and LAN paths are reverse-engineered and can stop working whenever Govee changes them. The documented Developer API path is the stable one; everything built on top of it is best-effort by nature.

Licensed under the terms in [LICENSE](LICENSE.txt) — originally © 2021 Florian Lagg (@LaggAt), and maintained since under the same terms.
