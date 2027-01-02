"""Constants for Govee integration."""

from typing import Final

DOMAIN: Final = "govee"

# Config entry keys
CONF_API_KEY: Final = "api_key"
CONF_EMAIL: Final = "email"
CONF_PASSWORD: Final = "password"

# Options keys
CONF_POLL_INTERVAL: Final = "poll_interval"
CONF_DAILY_REQUEST_BUDGET: Final = "daily_request_budget"
CONF_ENABLE_GROUPS: Final = "enable_groups"
CONF_ENABLE_SCENES: Final = "enable_scenes"
CONF_ENABLE_DIY_SCENES: Final = "enable_diy_scenes"
CONF_ENABLE_ONE_CLICKS: Final = "enable_one_clicks"
CONF_EXPOSE_TRANSPORT_ENTITIES: Final = "expose_transport_entities"
CONF_ENABLE_MQTT_CONTROL: Final = "enable_mqtt_control"
# H6104 advertises BLE, but its light command protocol is not hardware-verified.
CONF_ENABLE_H6104_BLE: Final = "enable_h6104_ble"
CONF_ENABLE_H6604_HDMI_SIGNAL: Final = "enable_h6604_hdmi_signal"
# Confirm light commands against the device's AWS IoT report and resend a
# dropped one once (command_confirm.py, #245).
CONF_CONFIRM_COMMANDS: Final = "confirm_commands"
CONF_ENABLE_LAN_SCENES: Final = "enable_lan_scenes"
# Display labels for H7175 custom slots, set in the options flow:
# {device_id: {"custom_1": "Herbal tea", ...}}. The mode state stays custom_N.
CONF_KETTLE_SLOT_LABELS: Final = "kettle_slot_labels"

# Standalone water-detector (H5054) leak-poll interval (seconds). These RF-only
# sensors deliver their trip only via the account warnMessage history (issue
# #62); a leak surfaces with up to this much latency. Configurable because the
# account API's rate limit is unverified (homebridge issue #543) — users with
# many detectors may want to back off, while a single detector can poll faster.
CONF_WATER_DETECTOR_POLL_INTERVAL: Final = "water_detector_poll_interval"
CONF_PROBE_POLL_INTERVAL: Final = "probe_poll_interval"

# Interval (seconds) for re-querying every MQTT-controlled device's own status
# over AWS IoT. Reverse-engineering the Govee Android app found that
# account-topic "status" pushes are overwhelmingly *replies* to an explicit
# per-device status query the app's device-list screen sends every ~30-60s
# while it is on screen (`AbsOnlyIotModel.checkIotOnline()`/`Iot.A()`) —
# devices are not reliably autonomous pushers. Without ever asking, this
# integration could go quiet the moment the Govee app was closed. Configurable
# so accounts with many devices can back off from the app's own cadence.
CONF_MQTT_STATUS_INTERVAL: Final = "mqtt_status_interval"

# Extra LAN discovery targets for devices the local multicast scan can't reach —
# e.g. Govee devices on a different VLAN/subnet than Home Assistant (issue #57).
# Free-text list (comma / newline / space separated) of device IPs, broadcast
# addresses, and CIDR subnets (≤ /24, unicast-swept since inter-VLAN firewalls
# usually drop directed broadcast). Empty = local multicast scan only.
#
# Also accepts ``device_id=ip`` (skip discovery, bind that device straight to
# an IP) and ``device_id=ip!`` (same, plus mark it write-only: skip the
# read-health gate and write-confirm readback for firmware that accepts LAN
# writes but never answers a scan or devStatus read — issue #164). See
# ``api.lan.parse_lan_device_overrides``.
CONF_LAN_TARGETS: Final = "lan_targets"
# Comma-separated device IDs / BLE MACs of devices to control over Bluetooth only,
# for devices the Govee Developer API does not list (e.g. an H6604 paired to Matter).
CONF_BLE_ONLY_DEVICES: Final = "ble_only_devices"

# Some Govee thermometer/hygrometer SKUs report temperatures in Fahrenheit via
# the Cloud API without unit metadata, while the native sensor unit is tagged
# Celsius — so a 101°F reading surfaces as 213.5°F in HA (issues #72, #78, #96).
# This option controls normalization:
#   "auto"       -> convert only for SKUs in FAHRENHEIT_REPORTING_SKUS (default)
#   "fahrenheit" -> always convert (treat API value as °F)
#   "celsius"    -> never convert (trust API value as °C)
CONF_API_TEMPERATURE_UNIT: Final = "api_temperature_unit"

# SKUs observed reporting sensorTemperature in Fahrenheit regardless of account
# locale. Used by the "auto" mode to convert out-of-the-box. Compared
# case-insensitively against GoveeDevice.sku.
#   H717A (smart kettle): reports its temperature in °F under the °C-tagged
#     native unit, so 187°F surfaced as 187°C — impossible for a kettle (water
#     boils at 100°C); real value ~86°C (issue #115).
#   H5106 / H5140 (air-quality / CO₂ monitors): report °F as a plain float
#     (e.g. 73.9°F ≈ 23.3°C), surfaced under the °C unit as a "wrong large
#     value". Confirmed by reporter diagnostics (issue #116) — they are NOT
#     centi-encoded, just Fahrenheit; same class as #72/#78/#96.
#   H5075 / H5100 (thermo-hygrometers): report °F as a plain float under the
#     °C-tagged unit (screenshots show 80.8°C / 70.7°C at normal room
#     temperature — i.e. the raw °F reading). Same class as #72/#78/#96
#     (issue #128).
#   H5220 (gateway-bridged thermo-hygrometer): same class — a captured BFF
#     sample shows the device itself configured for °F (`"fahOpen": true`),
#     and its sensorTemperature comes via the Developer API, same path as
#     H5075/H5100 (issue #128 follow-up).
#   H5111 (fridge/freezer thermometer, temperature-only): reports °F under the
#     °C-tagged unit — a ~6.1°F freezer reading surfaced as 43.3°F in HA. Same
#     BLE-bridged read path as H5110 (issue #83 findings: API returns °F with
#     no unit field).
#   H5310 (pool thermometer, gateway-bridged): a pool at 88°F surfaced as ~191°F
#     — the Developer API had returned 88.34 already in °F (issue #157). This
#     entry is only the fallback: when the account's own `fahOpen` preference is
#     known (BFF device list), that hint wins and a °C account is left alone.
#   H5053 (WiFi thermometer): reports sensorTemperature in °F under the
#     °C-tagged unit — six units on one account read ~162°F for a real ~72°F
#     (72.2 × 9/5 + 32 = 162.0), every one reversing to a plausible value for
#     its location. Developer-API path; the SKU is not in the BFF thermo sets,
#     so the account's fahOpen preference is never recorded for it and this
#     entry is the only signal (issue #173).
#   H5171 (WiFi thermo-hygrometer): same shape as the H5053 — the Developer
#     API returned `sensorTemperature: 71.06` with no unit field and HA showed
#     158.6°F, i.e. the °F reading converted a second time. Same path, same
#     gap: not in the BFF thermo sets, so the model list is its only signal
#     (issue #173 follow-up).
#   H5103 (WiFi thermo-hygrometer): same shape again — Auto showed 71.2 under
#     the °C unit while the Govee app (set to °C) showed 21.8°C, i.e. the raw
#     °F reading. The login-enabled BFF harvest returned no thermo-hygrometers
#     for the account, so no fahOpen hint exists and the model list is the only
#     signal. Also reported as #85, where the option was the workaround.
#   H5108 (fridge/freezer thermometer, temperature-only): same class as the
#     H5111. The raw_api_state of a fridge unit carried sensorTemperature 36.86 (a
#     plausible °F value, no unit field) and Auto read it as °C, so HA showed
#     98.3°F. Setting the Govee app to °C changed nothing: the API keeps
#     returning the same °F-scale numbers.
#   H5105 (thermo-hygrometer): same class. The raw_api_state carried
#     sensorTemperature 74.48 (plausible indoor °F, no unit field) and Auto read
#     it as °C, so HA showed 166.1°F.
#   H5102 (thermo-hygrometer, #209) and H5107 (thermometer, #91): same class.
#     The H5102's raw_api_state carried sensorTemperature 69.08-72.68 indoors
#     and the H5107's 84.2 in an attic, both °F-scale with no unit field. With
#     an account login the fahOpen preference decides; this list covers the
#     API-key-only case.
#   H5074 (thermo-hygrometer, #317): same class. A unit showed 146.3°F while the
#     app showed 63°F: 63.5°F read as °C is 146.3 exactly. The raw cloud value
#     is °F-scale with no unit field; the API temperature unit option remains
#     the override.
# SKUs whose Platform API listing omits colorRgb although the device reports a
# colour over AWS IoT (#240, H7073: only powerSwitch, brightness and scenes are
# listed, the status push carries ``color`` {r,g,b}). With IoT credentials the
# coordinator synthesises the capability and sends colour over AWS IoT.
MQTT_COLOR_SKUS: Final = frozenset({"H7073"})

# SKUs whose Platform API listing omits colorTemperatureK although the device has
# white temperature (H80A1: only colorRgb is listed, yet ``colorwc`` with
# ``colorTemInKelvin`` over LAN is applied and read back). The value is the
# (min, max) Kelvin the device reports: requests outside it read back as the
# nearest bound. The coordinator synthesises the capability and sends colour
# temperature over LAN, falling back to AWS IoT.
LOCAL_COLOR_TEMP_SKUS: Final[dict[str, tuple[int, int]]] = {"H80A1": (2700, 6500)}

# SKUs whose power-off must not go over LAN up to and including the given
# firmware (#308, H60A6: 1.00.48 reboots on LAN ``turn`` value 0 and comes back
# on; 1.00.49 turns off normally, confirmed by two owners). The version is the
# LAN scan reply's ``wifiVersionSoft``; an unknown or unparsable version keeps
# the exclusion. Power-on and every other LAN command still go over LAN.
LAN_POWER_OFF_EXCLUDED_SKUS: Final[dict[str, str]] = {"H60A6": "1.00.48"}

# SKUs whose raw ptReal frames (``govee.send_raw_ptreal``) the device ignores
# over LAN but applies over AWS IoT (#346, H60A6 firmware 1.00.49: the UDP send
# succeeds and the colour never changes; the same frames work with LAN off).
LAN_PTREAL_EXCLUDED_SKUS: Final = frozenset({"H60A6"})

# SKUs whose catalog scenes go out over LAN as ptReal frames (the app's own scene
# upload) before the cloud API. A LAN scene write is never acknowledged, so a
# model that ignores it would silently lose its scenes: add one only once it
# reported a scene sent this way. All of these did, in answer to the mode report
# request (``aa 05 01``) each LAN scene is checked with: it is sent over LAN, the
# answer comes over AWS IoT, and the cloud API takes over when it is not the scene.
LAN_SCENE_SKUS: Final = frozenset({"H6022", "H6056", "H6095", "H6810", "H7037", "H705A", "H70C2", "H70C4", "H70C5"})
# Most frames sent in one LAN message, about 1 KB. An H6810 started a scene of 29
# and ignored ones of 31 and more. A bigger picture (``a4`` frames) is split over
# several messages; other scenes go to the cloud API. Sent 0.3 s apart or less, the
# H6810 missed parts and kept its previous scene; 0.5 s worked up to 9 messages.
LAN_SCENE_MAX_FRAMES: Final = 29
LAN_SCENE_MESSAGE_INTERVAL: Final = 0.5
# Seconds left for the light to start the scene before asking, and to answer. It is
# asked again once: several models left a first request unanswered.
LAN_SCENE_SETTLE_SECONDS: Final = 1.0
LAN_SCENE_REPORT_SECONDS: Final = 3.0
LAN_SCENE_REPORT_REQUESTS: Final = 2

# SKUs whose reported brightness (REST poll and AWS IoT push) is on a raw
# (low, high) scale instead of the 1-100 the API advertises: the H6054 reports
# 20-254 (set 50 -> reported 136, set 100 -> 254), so the coordinator maps the
# report back onto the device range (issue #307).
BRIGHTNESS_REPORT_SCALE_SKUS: Final[dict[str, tuple[int, int]]] = {"H6054": (20, 254)}

# SKUs that advertise over BLE from the address one above the MAC in their
# cloud ID: an H6008 with cloud ID ...:81:0C advertises as ...:81:0D. Confirmed
# on two H6008 bulbs.
BLE_ADDRESS_PLUS_ONE_SKUS: Final = frozenset({"H6008"})

# SKUs that take a BLE colour only in mode 0x0D. The H6008 answers the usual
# single-zone frame (mode 0x02) with an error and keeps its colour.
BLE_LEGACY_COLOR_SKUS: Final = frozenset({"H6008"})

FAHRENHEIT_REPORTING_SKUS: Final = frozenset(
    {
        "H5179",
        "H5310",
        "H5105",
        "H5108",
        "H5109",
        "H5110",
        "H5111",
        "H5053",
        "H5171",
        "H5103",
        "HS5108",
        "HS5106",
        "H717A",
        "H5106",
        "H5140",
        "H5075",
        "H5100",
        "H5220",
        "H5102",
        "H5107",
        "H5074",
    }
)


# Tower Fan 2 family whose oscillation obeys ONLY the AWS IoT ptReal/multiSync
# frames: the Platform-API oscillationToggle returns HTTP 200 and the sweep
# motor does not react (govee2mqtt #438/#709, disforw/goveelife #70 — all on
# the H7107). Gated to the SKUs with a hardware-confirmed frame: H7107 (PR
# #176 on real hardware + homebridge-govee v11.33.0) and H7105 (homebridge-
# govee v11.34.0, #1339). The H7106 reports plain on/off oscillation in
# homebridge's capability grouping, so it is a different protocol class, and
# the H7108 is unverified — both stay on the REST OscillationCommand, as does
# every other fan SKU. Compared case-insensitively against GoveeDevice.sku.
# Heaters that advertise both thermostatToggle (never reported by the device) and
# the targetTemperature STRUCT's autoStop field: Auto Stop drives the STRUCT field
# and the thermostat toggle is its own switch (#265).
HEATER_AUTO_STOP_STRUCT_SKUS: Final = frozenset({"H7130"})
MQTT_OSCILLATION_SKUS: Final = frozenset({"H7105", "H7107"})

# Leak sensors reporting independent upper/lower probe moisture bytes over
# MQTT (issue #224), in addition to the aggregate wet flag every leak sensor
# already exposes.
LEAK_DUAL_PROBE_SKUS: Final = frozenset({"H5059"})

# Lights whose Platform-API musicMode is accepted (HTTP 200) but reaches the
# device as an empty frame: Govee relays it over AWS IoT as `33 05 01 00 ...`,
# with the effect and sensitivity zeroed, whatever was sent, so the light goes
# dark or does nothing (H612F #215, H6022 #186). For these the integration writes
# the app's own `33 05 13` frame over ptReal instead, falling back to REST when
# AWS IoT is not connected. Compared case-insensitively against GoveeDevice.sku.
MQTT_MUSIC_MODE_SKUS: Final = frozenset({"H6022", "H612F"})


# Multi-outlet plugs whose Developer API capability list carries only the
# master powerSwitch (no socketToggle{N}) but whose outlets homebridge-govee
# drives individually over AWS IoT with a bitmask `turn` value:
# ((1 << i) << 4) | ((1 << i) if on else 0) — 17/16, 34/32, 68/64 for the
# three outlets, 119/112 for all (lib/device/switch-triple.js). The public
# REST API rejects anything other than 0/1 here, so these switches exist only
# with account login and are optimistic until the plug's own onOff readback
# is decoded (issue #184). SKU -> outlet count.
MULTI_OUTLET_MQTT_SKUS: Final = {"H5160": 3, "H5161": 3}


# SKU-specific segment count overrides.
# Some Govee devices report a higher segment count via the API than
# the physical sections on the device. This dict pins the real count
# per SKU. Add a new entry when the API is observed to misreport.
#
# This is also the escape hatch for the size.max clamp in
# GoveeDevice.segment_count. That clamp reads fields[].size.max as a ceiling on
# the segment count, but the field is documented as the max array *length*
# accepted in one command. On every capture we hold the two agree
# (size.max == elementRange.max + 1), so the clamp only ever fires on the
# inconsistency that signals the bug. If a device ever reports a genuine
# per-command batch limit below its real segment count, the clamp would drop
# working entities — pin the true count here to override it.
SKU_SEGMENT_OVERRIDES: Final = {
    "H7075": 3,  # API reports 15 (elementRange.max=14), device has 3 physical sections
    # H7076 Outdoor Up/Down Wall Light: API reports 15 and size.max is 15 too,
    # so the clamp can't catch it. Indices 0-3 are the only ones that move the
    # light (0=top, 1=bottom, 2=part of the left side, 3=everything else);
    # 4-14 are accepted with HTTP 200 "success" and do nothing (issue #160).
    "H7076": 4,
    # H7026 Outdoor String Lights: 30 bulbs in the app and elementRange 0-29, but
    # the Platform API only addresses indices 0-15. 16-29 return HTTP 200 and
    # recolour the *whole string* instead of one bulb, so a grouped write that
    # reaches them overwrites the bulbs set before it. The device's AWS IoT status
    # frames (aa a5 01..08, four bulbs each) carry all 30, so a native write
    # path could lift this limit later (issue #208).
    "H7026": 16,
    # H1232 Ceiling Light Pro: API reports 13 (elementRange.max=12), but the
    # fixture has 17 internal segments (1-16 = RGBIC ring, 17 = main panel).
    # Ring segments 14-16 and the main panel are only reachable via the
    # masked ptReal frames in api/ble_packet.py (issue #223, reporter-verified
    # with send_raw_ptreal).
    "H1232": 16,
    # H1A42: API reports 15 (elementRange.max=14), but only indices 0-4 light
    # anything (LEDs 1-18, 19-30, 31-42, 43-54, 55-72); 5-14 are accepted and do
    # nothing (issue #261).
    "H1A42": 5,
}

# SKUs whose segment count follows the installed length, so no static count is
# right: the account's BFF ``deviceSettings.segmentCount`` is authoritative and
# ranks above SKU_SEGMENT_OVERRIDES (``GoveeDevice.bff_segment_count``).
# H3A53: count follows the install length (9 -> 11), read from BFF deviceSettings (issue #301).
# H706A / H706C Permanent Outdoor Lights Pro: the API advertises 15 for every
# length, the account and the status frames say 12 (100 ft) and 21 (200 ft) (#368).
BFF_SEGMENT_COUNT_SKUS: Final = frozenset({"H3A53", "H706A", "H706C"})

# Lowest account segment count the orphan cleanup acts on. A count below it is
# more likely a placeholder than a real install, and acting on it would delete
# live segment entities (#368).
BFF_SEGMENT_COUNT_CLEANUP_FLOOR: Final = 2

# SKUs whose RGBIC ring segments are addressable past the Platform API's
# advertised count via masked ptReal frames (``build_segment_color_ptreal`` /
# ``build_segment_brightness_ptreal`` in api/ble_packet.py). The true ring
# segment count lives in SKU_SEGMENT_OVERRIDES.
# Deliberately narrow: verified against real hardware on the H1232 and the
# H1252 (#223); the H60A6 (same fixture family) is plausibly identical. The
# H1252 already advertises all 16 ring segments over the API, so for it this
# only folds a multi-segment write into one frame.
# H1A42 (#261): the cloud segmentedColorRgb call returns 200 but does nothing;
# the reporter confirmed the raw frames over AWS IoT ptReal (first segment
# ``33 05 15 01 00 FF 00 00 00 00 00 00 01 00 00``, all 15 with mask ``FF 7F 00``).
# H7038 (#310): 30 bulbs; the reporter verified on hardware that a 4-byte mask
# (``FF 7F 00 00`` / ``00 80 FF 00`` / ``00 00 00 3F``) reaches bulbs 1-30.
PTREAL_SEGMENT_SKUS: Final = frozenset({"H1232", "H1252", "H1A42", "H7038"})

# SKUs whose lights the app sets one by one but the Platform API lists no
# segment capability for (a direct ``segmentedColorRgb`` call answers "devices
# not support this instance"). SKU -> light count. With IoT credentials the
# segment capabilities are synthesised, and colour and brightness go ONLY over
# AWS IoT ptReal, with no REST fallback. Every write uploads all the lights
# and the bubble flow rate together (api/projector.py).
# H1811 projector (#326): indices 0-4 are the ambient lights and 5 the bubble
# light. The masked ``33 05 15`` and ``33 05 0b`` frames do nothing on it.
PTREAL_ONLY_SEGMENT_SKUS: Final = {"H1811": 6}
# The index in those fixtures that is the bubble light rather than a segment.
BUBBLE_LIGHT_SEGMENT_INDEX: Final = {"H1811": 5}
# Bubble direction select options -> the upload's direction byte (the app calls
# rising counterclockwise and sinking clockwise). Firmware 1.00.07 added it.
BUBBLE_DIRECTIONS: Final = {"rising": 1, "sinking": 0}
# The bubble light has a separate white emitter that only exactly 255, 255, 255
# lights: 254 on any channel switches to mixed RGB (verified on hardware, #326).
# HA's colour picker produces near-whites (255, 254, 250), so a bubble light
# colour with every channel at or above this is sent as pure white.
BUBBLE_LIGHT_WHITE_MIN_CHANNEL: Final = 250

# SKUs whose segment colour AND brightness go as masked ptReal frames, with
# every change made within SEGMENT_BATCH_SECONDS of each other sent in one
# message (one frame per distinct value), over LAN when healthy, else AWS IoT.
# The cloud API takes one call per command, so a scene across all segments took
# seconds and could hit the rate limit. Falls back to REST when neither can
# carry it. SKU -> frame format (SEGMENT_FRAMES_*); bit i = segment index i.
SEGMENT_FRAMES_MASKED: Final = "masked"  # 33 05 15 01|02 ... <mask>
SEGMENT_FRAMES_SIDE_LIGHT: Final = "side_light"  # 33 05 2c 02 01|02 ... <mask>
PTREAL_BATCH_SEGMENT_SKUS: Final = {
    # H6088 wall sconces: masked colour frames (single and two in one message)
    # and the brightness frame verified on hardware; batches confirmed over AWS IoT.
    "H6088": SEGMENT_FRAMES_MASKED,
    # H60B0 floor lamp: its 8 segments are the side light. The #211 frame table's
    # side-light frames verified on hardware (single, two in one message,
    # brightness, segment 8 by bit 7), sent while its LAN was healthy; the
    # 33 05 15 frames do nothing on it.
    "H60B0": SEGMENT_FRAMES_SIDE_LIGHT,
}

# SKUs whose 17th internal segment is a separate main panel, not a ring
# segment, addressed by this bit in the same little-endian ptReal
# segment mask (bit i = internal segment i+1). Reporter-verified on the
# H1232 and the H1252 (#223).
PTREAL_MAIN_PANEL_BIT: Final = {"H1232": 16, "H1252": 16}

# The ring of those fixtures: internal segments 1-16, bits 0-15 of the mask.
# Fixed, never derived from a segment count, so a ring write can never carry
# the main panel's bit.
PTREAL_RING_MASK: Final = 0xFFFF

# SKUs whose mainLightToggle / backgroundLightToggle the Platform API accepts
# (HTTP 200 "success") but ignores, while the app's ``33 30 <zone> <on>``
# ptReal frame switches each zone (zone 0 = main panel, 1 = ring). The device
# reports both zones in an ``aa 30 <main> <ring>`` status frame. Verified on
# an H1252 (#223); the H1232's REST toggles work.
PTREAL_LIGHT_ZONE_SKUS: Final = frozenset({"H1252"})
# SKUs whose ``aa 30 <main> <ring>`` zone frame in the AWS IoT push is read
# back into the main/background light switches. A superset of
# PTREAL_LIGHT_ZONE_SKUS: the H60A6 Ceiling Light's REST toggles work, so it
# keeps the REST write path, but the poll returns "" for both toggles and the
# push frame is the only live report of each zone.
LIGHT_ZONE_FRAME_SKUS: Final = PTREAL_LIGHT_ZONE_SKUS | frozenset({"H60A6"})

# SKUs whose ripple light's flow speed the app sets with ``33 05 2c 01 03
# <0-100>`` over ptReal; the Platform API has no capability for it and reads
# nothing back. The frame is from the table posted on #211; verified on an
# H60B0 over LAN (2026-11: 10 slowed the ripple, 0 stopped it).
RIPPLE_FLOW_SKUS: Final = frozenset({"H60B0"})
# SKUs whose ripple light (the main bulb projecting the ripple) takes its own
# colour, colour temperature and brightness over ptReal: ``33 05 2c 01 01 R G B
# <Kelvin, 00 00 for a colour>`` and ``33 05 2c 01 02 <1-100>``. The Platform
# API's colorRgb changes the whole lamp. Frames from the #211 table (verified
# over LAN by their author); the side-light frames of the same table were
# confirmed on another H60B0 (2026-12).
RIPPLE_LIGHT_SKUS: Final = frozenset({"H60B0"})
# SKUs whose bottom (down) light takes its own colour temperature and
# brightness over ptReal: ``33 05 2c 03 01 <Kelvin>`` and ``33 05 2c 03 02
# <1-100>``. It is white only: per the #211 table's author, RGB bytes or a
# temperature outside 2700-6500 K black the lamp out until a valid one is sent.
BOTTOM_LIGHT_SKUS: Final = frozenset({"H60B0"})
# SKUs whose side light (the segmented ring) takes colour, colour temperature
# and brightness for all its segments at once over ptReal, with the segment
# frames of PTREAL_BATCH_SEGMENT_SKUS and every segment in the mask.
SIDE_LIGHT_SKUS: Final = frozenset({"H60B0"})

# SKUs whose speaker volume the app sets with ``33 32 <1-100>`` over ptReal and
# that report it in byte 6 of the ``aa 34`` push frame; the Platform API has
# no capability for it. Verified on an H6093 over AWS IoT (#366, 2026-12). The
# same models start and stop the sound with ``33 31`` (#378).
SOUND_VOLUME_SKUS: Final = frozenset({"H6093"})

# SKUs whose left and right sides the app switches with ``33 33 <val>`` over
# ptReal (#355, Glide Lively wall lights): low nibble = left, high nibble =
# right, so 0x11 is both on (the light's normal state), 0x01 left only, 0x10
# right only. Verified on an H610A over LAN ptReal. The status read ``aa 33``
# gets no reply, so the side switches are optimistic, restored, and default
# to on. The app swaps left and right when the light-position setting
# (``33 31``) is non-zero; HA does not read that setting, so the sides here
# are as seen with the default position.
SIDE_SWITCH_SKUS: Final = frozenset({"H610A"})
# ``GoveeDeviceState.toggles`` keys holding each side's last sent value: one
# shared place, so switching one side resends the other's current value.
TOGGLE_LEFT_SIDE: Final = "leftSideSwitch"
TOGGLE_RIGHT_SIDE: Final = "rightSideSwitch"
# SKUs whose DreamView switch follows the light's own ``aa 05 <mode>`` report
# (issue #213: the H66A0 kept HA's optimistic ON while the app ran another
# mode). Add a model only once a capture confirms its report (H605C: #382).
DREAMVIEW_STATE_FROM_FRAMES_SKUS: Final = frozenset({"H66A0", "H6099", "H605C"})

# Lights whose ``aa 05`` mode report in the AWS IoT push sets their scene / DIY
# state (#337, PR #365): a scene or DIY started in the Govee app then shows in
# Home Assistant. Only models with captured frames: H16B0 and H6022 (PR #365),
# H1AB1 (PR #332), H60A1 and H1A43 (#337), the H6093 (#377; it reports code 100,
# which its library does not list, for a scene started through the Developer API,
# so the scene chosen in Home Assistant stays), and the H66A0, whose aa 05 frames
# already drive its DreamView state.
SCENE_STATE_FROM_FRAMES_SKUS: Final = frozenset({"H16B0", "H6022", "H1AB1", "H60A1", "H1A43", "H6093", "H66A0"})

# Colour-temperature range of those zones, the fixture's whole-device
# colorTemperatureK range. The frame builder clamps to it.
PTREAL_ZONE_MIN_KELVIN: Final = 2700
PTREAL_ZONE_MAX_KELVIN: Final = 6500


def resolve_fahrenheit_conversion(sku: str, api_unit: str, device_unit_hint: str | None = None) -> bool:
    """Whether a Developer-API ``sensor_temperature`` should be treated as °F.

    Shared by the sensor entity (which converts °F→°C for display) and the
    coordinator's BFF reading path (which must store the value in the SAME
    unit the entity expects, so a true-°C BFF reading round-trips correctly
    instead of being double-converted) — issues #96, #83.

    ``device_unit_hint`` is explicit unit metadata reported by the device
    itself — heaters (e.g. H713B) carry a ``unit`` field in their
    temperature_setting STRUCT state and report ``sensorTemperature`` in that
    same unit. In "auto" mode the device's own metadata beats the static SKU
    allowlist, so Fahrenheit-configured heaters normalize out-of-the-box
    without a per-SKU entry (issue #129).
    """
    if api_unit == "auto":
        if device_unit_hint is not None:
            return device_unit_hint.lower() == "fahrenheit"
        return sku.upper() in FAHRENHEIT_REPORTING_SKUS
    return api_unit == "fahrenheit"


# Defaults
DEFAULT_POLL_INTERVAL: Final = 60  # seconds
# Bounds for the cloud polling interval (seconds). The lower bound keeps a
# large install inside Govee's 100/min budget; the upper bound keeps state
# reasonably fresh for devices without a push channel.
MIN_POLL_INTERVAL: Final = 30
MAX_POLL_INTERVAL: Final = 300
DEFAULT_ENABLE_GROUPS: Final = False
DEFAULT_ENABLE_SCENES: Final = True
DEFAULT_ENABLE_DIY_SCENES: Final = True
DEFAULT_ENABLE_ONE_CLICKS: Final = False
DEFAULT_SEGMENT_MODE: Final = "individual"  # "disabled", "grouped", or "individual"
DEFAULT_EXPOSE_TRANSPORT_ENTITIES: Final = False
DEFAULT_ENABLE_MQTT_CONTROL: Final = False
DEFAULT_ENABLE_H6104_BLE: Final = False
DEFAULT_ENABLE_H6604_HDMI_SIGNAL: Final = False
DEFAULT_CONFIRM_COMMANDS: Final = False
DEFAULT_ENABLE_LAN_SCENES: Final = True
DEFAULT_API_TEMPERATURE_UNIT: Final = "auto"
DEFAULT_LAN_TARGETS: Final = ""
DEFAULT_BLE_ONLY_DEVICES: Final = ""
# The SKU a Bluetooth-only device is added as: its BLE control needs nothing from the cloud.
BLE_ONLY_SKU: Final = "H6604"
# Only colour and video mode have been verified on hardware; not power/brightness.
BLE_COLOR_VIDEO_ONLY_SKUS: Final = frozenset({"H6604"})
# SKUs whose BLE advertisement never changes, or (H6076) changes only with the
# power state. Home Assistant only calls back when
# advertisement data changes, so for these, scanner presence (not callback age)
# decides whether BLE is still reachable.
BLE_STATIC_ADVERT_SKUS: Final = frozenset({"H6008", "H6076", "H6604"})
DEFAULT_WATER_DETECTOR_POLL_INTERVAL: Final = 120  # seconds (2 minutes)
# Probe thermometers are pull devices, so this interval is the entire
# update rate while cooking. 30 s keeps a roast legible without hammering
# the device; the poll only runs while its live-polling switch is on.
DEFAULT_PROBE_POLL_INTERVAL: Final = 30  # seconds
# Slower than the Govee app's own ~30-60s cadence on purpose: this integration
# queries every eligible device on every tick (the app only queries whatever
# is currently on screen), so a lower default would multiply request volume
# with device count. 5 minutes keeps most devices fresh without that.
DEFAULT_MQTT_STATUS_INTERVAL: Final = 300  # seconds (5 minutes)
# Power-monitoring outlets (H5086) only send their readings in answer to a
# status query, and their energy counter resets at midnight: whatever they
# used since the last reading before then is lost. So they are queried at the
# app's own cadence, whatever the interval for the other devices (issue #200).
POWER_MONITORING_STATUS_INTERVAL: Final = 60  # seconds
# Least time between two status queries to one device outside the sweep
# (govee.request_status, its bursts, kettle follow-ups), whichever sent them.
REQUEST_STATUS_MIN_INTERVAL: Final = 3  # seconds
# A connected AWS IoT session is checked this long after it came up: if status
# queries went out (at least MQTT_SILENT_MIN_QUERIES) and not one message came
# back, the session is silent (#222). It is reconnected once, then a repair
# asks the user to re-enter the account login.
MQTT_SILENT_CHECK_DELAY: Final = 1800  # seconds
MQTT_SILENT_MIN_QUERIES: Final = 3
# Without queries (an account whose only device is a gateway thermometer has
# none to send), readings that reached the cloud while the session got nothing
# are the prompt: this many of them count as silent too (#222).
MQTT_SILENT_MIN_MISSED_PUSHES: Final = 2
# A device the cloud reports offline still counts as reachable when a local
# transport (LAN, BLE) is healthy or AWS IoT carried a message from it this
# recently (#242): the Developer API's online flag lags or is wrong for some.
REACHABLE_PUSH_WINDOW: Final = 600  # seconds

# Bounds for the configurable water-detector poll interval (seconds). The lower
# bound keeps the unverified account-API rate limit at arm's length; the upper
# bound (1 hour) is the slowest that still makes a leak alert useful.
MIN_WATER_DETECTOR_POLL_INTERVAL: Final = 60
MAX_WATER_DETECTOR_POLL_INTERVAL: Final = 3600
MIN_PROBE_POLL_INTERVAL: Final = 10
# A probe thermometer answers only the first of several back-to-back requests,
# so packets go out this many seconds apart (#266), and the rarely changing
# limits are read on every Nth sweep instead of every one.
PROBE_PACKET_SPACING: Final = 1.0
PROBE_LIMITS_READ_EVERY: Final = 6
MAX_PROBE_POLL_INTERVAL: Final = 600

# Govee's documented developer-API quotas. The per-minute figure comes back
# in response headers; the daily one never does, so it is carried here so
# the rate-limit sensor can say how much of it an install has spent.
GOVEE_DAILY_REQUEST_LIMIT: Final = 10000
# How much of that daily allowance this integration is willing to spend on
# its own polling, leaving headroom for user commands, scene fetches, device
# rediscovery and the retries none of those count. The adaptive poll pacing
# in request_budget.py aims to land the day's spend on this figure.
DEFAULT_DAILY_REQUEST_BUDGET: Final = 9000
MIN_DAILY_REQUEST_BUDGET: Final = 500
MAX_DAILY_REQUEST_BUDGET: Final = GOVEE_DAILY_REQUEST_LIMIT
# Ceiling (seconds) the budget pacing may stretch the poll to. Fifteen
# minutes: slow enough to keep a large install inside the cap, fast enough
# that a device with no local transport is never more than that behind.
MAX_BUDGET_PACED_INTERVAL: Final = 900

# A LAN or MQTT reading that has been applied to a device's state carries the
# same power/brightness/colour fields as the /device/state poll, at no cost
# against Govee's quota, so a recent one makes that cycle's cloud read redundant.
# Only readings actually applied count: an outbound command, a LAN write to a
# device that never answers reads, or a readback that mismatched the command
# and was discarded are not readings of the device's state.
#
# "Recent" is a multiple of the poll interval rather than the interval itself:
# solicited LAN reads run at the tail of a poll cycle, so at the start of the
# next one they are a full interval old plus however long the tail took, and a
# window of exactly one interval would never admit them.
LOCAL_READING_FRESHNESS_FACTOR: Final = 1.5
# How many cloud reads in a row a device may skip on the strength of local
# readings before one is forced anyway. Five, so a device with a healthy
# local transport still reconciles against the cloud roughly every sixth
# cycle — cheap insurance against a local transport that reports confidently
# wrong values, and against cloud-only fields the local frames never carry.
MAX_LOCAL_FRESH_SKIPS: Final = 5

# Diagnostics: how many distinct pushed frames are kept per H7175 kettle.
KETTLE_FRAME_HISTORY: Final = 50
# H7175 follow-up reads: seconds after an accepted command at which the kettle
# is re-read (one cloud read, then a status query), skipped while fewer than
# KETTLE_FOLLOWUP_MIN_REMAINING requests are left in Govee's window.
KETTLE_FOLLOWUP_DELAYS: Final = (5, 20)
KETTLE_FOLLOWUP_MIN_REMAINING: Final = 10
# Without a heating status, an H7175 counts as heating (polled every cycle)
# while more than this many degrees (its own unit) below its target.
KETTLE_HEATING_TOLERANCE: Final = 2
# How long a value an H7175 pushed, or a command set, is kept over cloud
# reads that disagree (the cloud lags the kettle by several seconds).
KETTLE_PROTECT_SECONDS: Final = 45
# Diagnostics: per kind of H7175 status frame, how many of the latest
# distinct ones are kept.
KETTLE_FRAME_HISTORY_PER_KIND: Final = 10
# ...and how many kinds at most: the kind comes from the frame's first bytes,
# so a stream of unexpected frames must not grow the history without bound.
KETTLE_FRAME_KINDS_MAX: Final = 32

# How long a device must have been off with no observed state change before
# its poll cadence is stretched. Half an hour: long enough that a light
# someone is actively using never qualifies, short enough that a house's
# overnight devices drop off the fast cadence for most of the night.
IDLE_DEVICE_AFTER_SECONDS: Final = 1800
# Poll an idle device one cycle in this many. Four, so a device switched on
# outside Home Assistant is still noticed within four intervals, while
# costing a quarter of what it did.
IDLE_DEVICE_POLL_DIVISOR: Final = 4
# How long after a command a device stays on the fast cadence regardless of
# what it reports. Covers slow cloud propagation, so the poll that confirms
# a write actually landed is never the one that got skipped.
RECENT_COMMAND_WINDOW_SECONDS: Final = 300
# Bounds for the configurable MQTT status-poll interval (seconds). The lower
# bound matches the fastest cadence observed from the Govee app itself, so
# this integration can never out-poll what the app already does routinely.
MIN_MQTT_STATUS_INTERVAL: Final = 60
MAX_MQTT_STATUS_INTERVAL: Final = 3600
# Setting the option to this turns the re-query off entirely: no timer, no
# connect-time sweep, state comes only from what devices push on their own.
MQTT_STATUS_POLL_OFF: Final = 0
# Gap (seconds) between two devices' status queries in one sweep. AWS IoT
# answers a publish it refuses (an unauthorised topic, for instance) by closing
# the whole session, so a burst of queries to every device could not say which
# one caused it (issue #195). Paced one per second, a session that drops inside
# this gap is attributable to the device just queried; a typical round-trip is
# well under a fifth of that.
MQTT_STATUS_QUERY_SPACING: Final = 1.0
# How many times the session has to drop right after querying the same device
# before that device is quarantined from the sweep. Two, so a coincidental
# network drop during a sweep does not cost a device its status queries.
MQTT_STATUS_QUERY_QUARANTINE_STRIKES: Final = 2
# How many different SKUs the session has to drop right after querying, with
# no status query answered in between, before the drops are put down to the
# account rather than to any one device: AWS IoT is then refusing every status
# query the account publishes. Quarantining devices one at a time would cost
# two session drops per device, each reconnect backing off further, before
# push state settled. Counted per SKU, so several units of one model that
# refuses its query (the six H5075s above) still look like one model.
MQTT_STATUS_QUERY_ACCOUNT_REFUSAL_SKUS: Final = 3
# SKUs left out of the sweep outright, rather than learning the hard way via
# the quarantine above. Every one here is a BLE/LoRa gateway-bridged sensor
# (see FAHRENHEIT_REPORTING_SKUS): it has an AWS IoT topic on the account but
# never answers a direct status-query publish to it, so AWS closes the
# session every single time.
#   H5110 (thermo-hygrometer via H5044/H5151): confirmed on real hardware
#     with three units on one account, each independently burning through
#     the quarantine strikes on its own reconnect cycle before the session
#     stabilized (issue #195).
#   H5220 (thermo-hygrometer, same gateway family): confirmed via diagnostics
#     with three units on one account, all quarantined, still delaying
#     stabilization after H5110 alone was excluded (issue #195 follow-up).
#   H5111 (fridge/freezer thermometer, same BLE-bridged read path as H5110
#     per its FAHRENHEIT_REPORTING_SKUS entry above): confirmed via
#     diagnostics showing the identical quarantine signature (issue #197
#     follow-up).
#   H5075 (thermo-hygrometer): same class again — BLE-advertising, no network
#     stack of its own, listed on the account with a topic it never answers.
#     Confirmed on v2026.9.11 with six units on one account, each taking the
#     session down on its own reconnect cycle: the sweep at the 300s mark
#     dropped the session, and the five reconnects that followed died ~1s
#     after querying the next unit, so MQTT was effectively dead for 30
#     minutes after every restart while the six burned through their strikes
#     (issue #195 follow-up).
#   H5074 (thermo-hygrometer, the H5075's smaller sibling): the same class,
#     BLE-only with a topic on the account it never answers, so a status
#     query to it drops the session just as the H5075's did (issue #195).
#     In FAHRENHEIT_REPORTING_SKUS since #317.
#   H5108 (thermo-hygrometer): same class. Confirmed on v2026.10.0 with six
#     units on one account: a status query to any of them closed the session
#     within ~5s, and the two strikes apiece added up to ~35 minutes of
#     reconnect churn after every restart, during which the account's
#     MQTT-only readings (H5086 plug power) stopped arriving (issue #237).
#     Its readings still arrive through the cloud poll.
MQTT_STATUS_QUERY_EXCLUDED_SKUS: Final = frozenset({"H5110", "H5220", "H5111", "H5075", "H5074", "H5108"})

# Optimistic state handling
# Grace window (seconds) during which API polls do NOT overwrite optimistic
# power/brightness. Masks out-of-range BLE devices and slow cloud responses
# without producing the "UI flipflop" that longer windows would. MQTT push
# confirmations clear the window early.
OPTIMISTIC_GRACE_CAP_SECONDS: Final = 15

# How often (seconds) the coordinator re-checks the Govee account device list to
# pick up devices added after startup (issue #101). Throttled well above the
# poll interval to respect the 100/min, 10k/day API rate limits — a new device
# appears within this window without a manual reload.
DEVICE_REDISCOVERY_INTERVAL: Final = 300

# LAN transport constants (issue #57)
# Runtime tuning for the local UDP (:4002/:4003) transport. These are NOT
# user-facing options — the only LAN options are CONF_ENABLE_LAN_SCENES and
# CONF_LAN_TARGETS (above), which feeds extra cross-VLAN unicast scan targets. LAN auto-enables when a device
# answers the discovery scan and its scan MAC correlates to a coordinator
# device_id; there is no enable toggle.
#
# Wall-clock window (seconds) for one shared solicited read-batch collection.
# Bounds how long async_read_batch waits to gather devStatus replies.
LAN_READ_WINDOW: Final = 1.0
# Window (seconds) for the one retry of the devices that missed the first read
# in a poll. Wi-Fi power saving delays some replies past LAN_READ_WINDOW (#361).
LAN_READ_RETRY_WINDOW: Final = 2.0
# Timeout (seconds) for the verify-by-read confirm after a LAN write. A reply
# within this window confirms the write; otherwise the command falls through
# to MQTT/REST so a device is never stranded.
LAN_WRITE_CONFIRM_TIMEOUT: Final = 0.5
# Pause (seconds) before the one re-read that follows a confirm read which
# answered with a different value (#347). Some controllers (H61E6 COB strips)
# keep reporting the pre-command power state for a moment after the write, so
# a single early readback counted a miss on every toggle and tripped write
# suppression. A reply that still mismatches (or a silent re-read) counts the
# miss as before.
LAN_WRITE_CONFIRM_RETRY_DELAY: Final = 0.5
# How often (seconds) to re-run the LAN discovery scan and re-correlate scan
# MACs to device_ids. Re-promotes demoted devices and picks up new ones / IP
# reassignments. Mirrors DEVICE_REDISCOVERY_INTERVAL throttling.
LAN_RESCAN_INTERVAL: Final = 300
# While setup found no LAN device, the poll retries LAN setup starting at
# LAN_RESCAN_INTERVAL and doubling after each empty attempt up to this cap, so
# cloud-only installs don't scan every five minutes forever. An options change
# reloads the entry, which starts the backoff over.
LAN_SETUP_RETRY_MAX_INTERVAL: Final = 3600
# Consecutive solicited-read misses before a device is demoted out of the LAN
# device map so both reads and writes fall back to MQTT/REST.
LAN_READ_MISS_DEMOTE_THRESHOLD: Final = 3
# Consecutive LAN write-confirm failures (verify-by-read timeout OR value
# mismatch) before LAN write *attempts* are suppressed for a device. Issue #57:
# LAN transport health is READ-driven — a write whose readback does not confirm
# (a freshly-powered controller reporting its pre-command state late, or simply
# answering the confirm read after LAN_WRITE_CONFIRM_TIMEOUT) must NOT flip the
# lan_connectivity sensor off, which produced a flap synced to control activity
# (the reported symptom). Instead, after this many consecutive unconfirmed
# writes the device's writes skip the LAN attempt (and its confirm-read wait)
# and go straight to MQTT/REST for LAN_WRITE_SUPPRESS_SECONDS, while LAN reads
# keep working and the sensor stays Connected. A confirmed write or the cooldown
# expiry re-arms LAN writes.
LAN_WRITE_SUPPRESS_THRESHOLD: Final = 3
# Cooldown (seconds) after LAN writes are suppressed for a device before the next
# command probes the LAN write path again. Aligned with LAN_RESCAN_INTERVAL so a
# device that started confirming after a rescan/firmware change is re-tried at
# roughly the same cadence it would be re-correlated.
LAN_WRITE_SUPPRESS_SECONDS: Final = 300
# Age (seconds) past which a device's last successful LAN exchange is treated as
# stale, marking its 'lan' transport health unavailable. Set just above the 60s
# default poll so a single missed poll is tolerated. This is the floor: the
# coordinator scales the threshold with the current poll interval (see
# LAN_STALE_POLL_FACTOR), since budget pacing, the idle cadence and rate-limit
# back-off all stretch the poll past 60s.
LAN_STALE_SECONDS: Final = 90
# LAN reads happen once per coordinator poll, so staleness is judged in polls:
# a device is stale once its last read is older than this many current poll
# intervals (1.5 tolerates one missed read, as 90s does at the 60s default).
LAN_STALE_POLL_FACTOR: Final = 1.5
# How long (seconds) after a device's last LAN read a cloud power value which that
# read contradicted is still ignored while the cloud keeps repeating it (#345).
# Covers a run of missed LAN reads; after that the cloud is trusted again, so a
# light that left LAN for good cannot hold an old state forever.
LAN_CONTRADICTED_CLOUD_HOLD_SECONDS: Final = 1800
# Time-to-live (seconds) for a scan MAC↔IP correlation. A devStatus read is only
# applied for an IP whose correlation is fresher than this, guarding against
# DHCP IP reassignment mis-routing a read to the wrong device. Kept at or above
# LAN_RESCAN_INTERVAL so a correlation stays valid across a full rescan cycle.
LAN_CORRELATION_TTL_SECONDS: Final = 600

# SKUs whose two light zones (a central downlight panel and an RGBIC ring)
# cannot be separated by the obvious capabilities: ``mainLightToggle`` /
# ``backgroundLightToggle`` are inert on this hardware, and ``powerSwitch`` is
# whole-fixture — it kills the ring too, and leaves the firmware in a state
# where any later light command silently wakes the main panel back up. For
# these SKUs the integration adds a dedicated main-panel light entity that
# switches the panel via the whole-device colour channel instead. See
# ``GoveeMainLightEntity`` in ``light.py`` for the mechanism (issue #131).
#
# Deliberately narrow: only the H1270 has been verified against real hardware,
# though H1250/H60A6 (the other SKUs reported with inert light toggles) are
# plausibly the same fixture design.
MAIN_LIGHT_TOGGLE_SKUS: Final = frozenset({"H1270"})

# SKUs whose screen-sync (DreamView) is advertised as ``movie_setting`` /
# ``movieMode`` instead of the usual ``dreamViewToggle`` capability. The
# existing DreamView command path drives them unchanged, so the only gap was
# detection: the H2A41 TV Backlight 3 got no DreamView switch (issue #199).
# Deliberately narrow: only the H2A41 is verified against real hardware.
MOVIE_MODE_DREAMVIEW_SKUS: Final = frozenset({"H2A41"})

# SKUs with no DreamView capability in the Platform API whose video mode is
# read from the light's own ``aa 05`` status frame (issue #241: the H6099
# advertises no ``dreamViewToggle``). The switch is created from that alone;
# ON/OFF go through the ptReal path; ON uses the H6099 frame in
# ``DREAMVIEW_FRAME_OVERRIDES`` (api/ble_packet.py).
FRAME_DREAMVIEW_SKUS: Final = frozenset({"H6099"})

# SKUs that advertise ``dreamViewToggle`` but ignore it: Govee answers HTTP 200
# and the light never enters screen sync (issue #213). The REST toggle is
# skipped for them, so DreamView ON goes straight to the video-mode frame over
# AWS IoT and OFF restores the last colour. Unverified on hardware, except the
# H605C's ON frames (#382): Govee rejects its toggle, which carries no sync mode.
PTREAL_DREAMVIEW_SKUS: Final = frozenset({"H66A0", "H6099", "H605C"})

# SKUs that accept ``dreamViewToggle`` OFF over REST (HTTP 200) but stay in
# video mode: diagnostics for the H605B showed an MQTT op frame (``aa 05 00``)
# still driving the light 73s after the accepted toggle (issue #220). Only
# the OFF direction is rerouted to the colour-restore path below; ON keeps
# the normal REST path since it does enter video mode. Unverified on
# hardware beyond the reporter's diagnostics.
DREAMVIEW_OFF_VIA_COLOUR_SKUS: Final = frozenset({"H605B"})

# Fixtures that light at most a few of their named parts at once and switch one
# off themselves when another comes on over that limit. The integration mirrors
# that in the shared toggle state, so the other part's entity does not stay on.
# SKU -> (limit, {toggle switched on: toggle the fixture switches off}).
# H60B0 floor lamp (checked on the lamp, 2026-12): any two of ripple, side and
# bottom. Over the limit, ripple on turns bottom off, bottom on turns ripple
# off, and side on turns bottom off; the side light is never the one switched
# off. With side off, ripple and bottom stay on together.
LIGHT_TOGGLE_LIMITS: Final[dict[str, tuple[int, dict[str, str]]]] = {
    "H60B0": (
        2,
        {
            "rippleLightToggle": "bottomLightToggle",
            "bottomLightToggle": "rippleLightToggle",
            "sideLightToggle": "bottomLightToggle",
        },
    ),
}

# BLE constants
# Govee AWS/BLE advert manufacturer ID. Verified against
# Bluetooth-Devices/govee-ble (used by H5127 and related). Additional IDs
# remain unverified and are omitted until observed in the wild.
GOVEE_BLE_MANUFACTURER_IDS: Final = (0x8803,)  # 34819

# Options key holding the per-device segment mode map ({device_id: mode}).
CONF_SEGMENT_MODE_BY_DEVICE: Final = "segment_mode_by_device"

# The integration-level "Govee Integration" device that carries the hub-wide
# diagnostics (rate limit, MQTT status) is identified per config entry, so two
# accounts get two devices. Older installs used one shared identifier for every
# entry; setup migrates that device to the per-entry one.
LEGACY_HUB_DEVICE_IDENTIFIER: Final = "hub"
HUB_DEVICE_IDENTIFIER_SUFFIX: Final = "_hub"


def hub_device_identifier(entry_id: str) -> str:
    """Identifier of the diagnostics device that belongs to ``entry_id``."""
    return f"{entry_id}{HUB_DEVICE_IDENTIFIER_SUFFIX}"


# Segment mode options
SEGMENT_MODE_DISABLED: Final = "disabled"
SEGMENT_MODE_GROUPED: Final = "grouped"
SEGMENT_MODE_INDIVIDUAL: Final = "individual"
# Both the 12 individual segment entities AND one grouped entity that
# controls all of them together — the individual entities stay the source of
# truth per-segment; the grouped entity is a convenience "all segments" light
# on top, not a replacement for either the individual entities or a native HA
# Light Group helper (which needs no integration support at all).
SEGMENT_MODE_BOTH: Final = "both"

# Config entry schema version. Bumped to 2 in sprint-4 when IoT credentials
# moved from hass.data[DOMAIN] to entry.data (see async_migrate_entry).
CONFIG_VERSION: Final = 2

# Minimum gap between account re-login attempts after the BFF rejects the
# stored token (issue #132). Repeated logins are what trips Govee's own 2FA
# hardening, so a persistently failing account must back off rather than retry
# on every 5-minute poll.
IOT_RELOGIN_MIN_INTERVAL: Final = 900  # 15 minutes

# Background retry of an account login that failed at setup with a network
# error (network/DNS not ready at boot, connection reset, timeout). Starts at
# 5 minutes and doubles per failure up to 6 hours: every attempt that reaches
# Govee is a full password login, and repeated logins trip its 2FA hardening.
ACCOUNT_LOGIN_RETRY_INTERVAL: Final = 300  # 5 minutes
ACCOUNT_LOGIN_RETRY_MAX_INTERVAL: Final = 6 * 3600  # 6 hours

KEY_IOT_CREDENTIALS: Final = "iot_credentials"
KEY_IOT_LOGIN_FAILED: Final = "iot_login_failed"
# KEY_IOT_LOGIN_FAILED value stored when the account login needs a 2FA code.
LOGIN_FAILED_2FA: Final = "2FA verification required"

# Entity unique_id suffixes
# Used in entity creation and orphan cleanup to keep patterns consistent
SUFFIX_SEGMENT: Final = "_segment_"
SUFFIX_GROUPED_SEGMENT: Final = "_grouped_segments"
SUFFIX_SCENE_SELECT: Final = "_scene_select"
SUFFIX_SNAPSHOT_SELECT: Final = "_snapshot_select"
SUFFIX_DIY_SCENE_SELECT: Final = "_diy_scene_select"
SUFFIX_DIY_STYLE_SELECT: Final = "_diy_style_select"
SUFFIX_HDMI_SOURCE_SELECT: Final = "_hdmi_source_select"
SUFFIX_MUSIC_MODE_SELECT: Final = "_music_mode_select"
SUFFIX_REFRESH_SCENES: Final = "_refresh_scenes"
SUFFIX_NIGHT_LIGHT: Final = "_night_light"
SUFFIX_LIGHT_ZONE: Final = "_light_zone_"
SUFFIX_SOCKET: Final = "_socket_"
SUFFIX_MQTT_OUTLET: Final = "_mqtt_outlet_"
SUFFIX_MAIN_LIGHT: Final = "_main_light"
# Distinct from SUFFIX_MAIN_LIGHT (the switch backed by the cloud
# ``mainLightToggle`` capability) — this is the dedicated main-panel light
# entity added for MAIN_LIGHT_TOGGLE_SKUS (issue #131).
SUFFIX_MAIN_LIGHT_TOGGLE: Final = "_main_light_toggle"
# H1232 ptReal main panel light (#223); distinct from SUFFIX_MAIN_LIGHT_TOGGLE,
# which is used by the H1270 GoveeMainLightEntity.
SUFFIX_MAIN_PANEL: Final = "_main_panel"
# H1252 ptReal ring light (#223), the counterpart of SUFFIX_MAIN_PANEL.
SUFFIX_RING: Final = "_ring"
# H60B0 ripple light with colour and brightness; replaces the on/off switch (SUFFIX_RIPPLE_LIGHT),
# which setup removes from the registry.
SUFFIX_RIPPLE: Final = "_ripple"
# H60B0 bottom light with colour temperature and brightness; replaces SUFFIX_BOTTOM_LIGHT the same way.
SUFFIX_BOTTOM: Final = "_bottom"
# H60B0 side light over all its segments; replaces SUFFIX_SIDE_LIGHT the same way.
SUFFIX_SIDE: Final = "_side"
SUFFIX_BACKGROUND_LIGHT: Final = "_background_light"
SUFFIX_NEBULA_LIGHT: Final = "_nebula_light"
SUFFIX_RIPPLE_LIGHT: Final = "_ripple_light"
SUFFIX_SIDE_LIGHT: Final = "_side_light"
SUFFIX_BOTTOM_LIGHT: Final = "_bottom_light"
# H2800 Monitor Light Bar: three independently switchable parts.
SUFFIX_AMBIENT_LIGHT: Final = "_ambient_light"
SUFFIX_WALL_WASHING_LIGHT: Final = "_wall_washing_light"
SUFFIX_DESK_LIGHT: Final = "_desk_light"
# H605A/H605B light bars (left/right/back) and the H607C floor lamp (pillar/base).
SUFFIX_LEFT_LIGHT: Final = "_left_light"
SUFFIX_RIGHT_LIGHT: Final = "_right_light"
SUFFIX_BACK_LIGHT: Final = "_back_light"
SUFFIX_PILLAR_LIGHT: Final = "_pillar_light"
SUFFIX_BASE_LIGHT: Final = "_base_light"
# H610A left/right side switches (#355).
SUFFIX_LEFT_SIDE: Final = "_left_side"
SUFFIX_RIGHT_SIDE: Final = "_right_side"
SUFFIX_MUSIC_MODE: Final = "_music_mode"
SUFFIX_MUSIC_SENSITIVITY: Final = "_music_sensitivity"
SUFFIX_BUBBLE_FLOW: Final = "_bubble_flow"
SUFFIX_BUBBLE_DIRECTION: Final = "_bubble_direction"
SUFFIX_RIPPLE_FLOW: Final = "_ripple_flow"
SUFFIX_SOUND_VOLUME: Final = "_sound_volume"
SUFFIX_SOUND: Final = "_sound"
SUFFIX_DREAMVIEW: Final = "_dreamview"
SUFFIX_HEATER_TEMPERATURE: Final = "_heater_temperature"
SUFFIX_HEATER_FAN_SPEED: Final = "_heater_fan_speed"
SUFFIX_HEATER_AUTO_STOP: Final = "_heater_auto_stop"
SUFFIX_HEATER_OSCILLATION: Final = "_heater_oscillation"
SUFFIX_HEATER_THERMOSTAT: Final = "_heater_thermostat"
SUFFIX_PURIFIER_MODE_SELECT: Final = "_purifier_mode_select"
SUFFIX_PRESET_SCENE_SELECT: Final = "_preset_scene_select"
SUFFIX_NIGHTLIGHT_SCENE_SELECT: Final = "_nightlight_scene_select"
# The H60B0 Light mode select, replaced by its section lights; setup removes it.
SUFFIX_LIGHT_MODE_SELECT: Final = "_light_mode_select"
SUFFIX_DREAMVIEW_SYNC_MODE_SELECT: Final = "_dreamview_sync_mode"
# H7175 kettle. The water heater is suffixed so the kettle's existing power
# switch keeps its bare-device-id unique_id.
SUFFIX_KETTLE: Final = "_kettle"
SUFFIX_KETTLE_HEATING_STATUS: Final = "_kettle_heating_status"
SUFFIX_KETTLE_KEEP_WARM_STATUS: Final = "_kettle_keep_warm_status"
SUFFIX_KETTLE_KEEP_WARM_MINUTES: Final = "_kettle_keep_warm_minutes"
SUFFIX_KETTLE_KEEP_WARM_REMAINING: Final = "_kettle_keep_warm_remaining"
SUFFIX_KETTLE_DIY_SLOT: Final = "_kettle_diy_slot"
SUFFIX_KETTLE_BREW_MODE: Final = "_kettle_brew_mode"
SUFFIX_KETTLE_ON_BASE: Final = "_kettle_on_base"
SUFFIX_KETTLE_NO_WATER: Final = "_kettle_no_water"
SUFFIX_KETTLE_FAULT: Final = "_kettle_fault"
SUFFIX_KETTLE_BUTTON: Final = "_kettle_button"
SUFFIX_KETTLE_SCHEDULED_START: Final = "_kettle_scheduled_start"
SUFFIX_KETTLE_KEEP_WARM_SWITCH: Final = "_kettle_keep_warm_switch"
SUFFIX_KETTLE_KEEP_WARM_DURATION: Final = "_kettle_keep_warm_duration"
SUFFIX_KETTLE_BEEP: Final = "_kettle_beep"
SUFFIX_KETTLE_PRESET: Final = "_kettle_preset_"
SUFFIX_ICE_MAKER_SIZE: Final = "_ice_maker_size"
SUFFIX_ICE_MAKER_MODE: Final = "_ice_maker_mode"
SUFFIX_ICE_MAKER_PRECOOL: Final = "_ice_maker_precool"
SUFFIX_ICE_MAKER_ICE_FULL: Final = "_ice_maker_ice_full"
SUFFIX_ICE_MAKER_WATER_SHORTAGE: Final = "_ice_maker_water_shortage"
SUFFIX_ICE_MAKER_BIN_REMOVED: Final = "_ice_maker_bin_removed"
SUFFIX_ICE_MAKER_RUN_STATE: Final = "_ice_maker_run_state"
SUFFIX_ICE_MAKER_EVENT: Final = "_ice_maker_event"
