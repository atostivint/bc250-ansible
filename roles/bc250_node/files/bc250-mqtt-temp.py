#!/usr/bin/env python3
"""Publish the BC-250 GPU temperature to Home Assistant over MQTT (discovery).

Runs as a short-lived job on a systemd timer. Publishing a retained discovery
payload means Home Assistant creates the sensor by itself, no YAML edit.
`expire_after` makes the sensor unavailable on the HA side when the board is
asleep, instead of showing a stale value forever.

The temperature is read straight from the amdgpu hwmon entries in sysfs: this
host is Vulkan-only (no ROCm), so forking `rocm-smi` every 15 s only ever cost a
failing process start before the very same sysfs read. The broker address comes
from the environment or from the 0600 credentials file on the board; this file
ships no address, no port of its own choosing beyond the MQTT default, and no
credential.
"""
import json
import os
import sys
import time
from pathlib import Path

ENV = Path.home() / ".config" / "bc250-mqtt.env"
DRM = Path("/sys/class/drm")
# One hwmon node per DRM card; temp1_input is the GPU "edge" temperature.
SENSOR_GLOB = "card*/device/hwmon/hwmon*/temp1_input"
HWMON_NAME = "name"
PREFERRED_HWMON = "amdgpu"
BROKER_ENV = "BC250_MQTT_BROKER"
PORT_ENV = "BC250_MQTT_PORT"
MQTT_PORT_DEFAULT = 1883
NODE = "bc250"
UID = "bc250_gpu_temp"
STATE_TOPIC = f"bc250/{NODE}/gpu_temp"
STATUS_TOPIC = f"bc250/{NODE}/status"
DISCOVERY_TOPIC = f"homeassistant/sensor/{NODE}/{UID}/config"


def load_env():
    """KEY=value pairs of the 0600 credentials file, empty when unreadable."""
    try:
        content = ENV.read_text(encoding="utf-8")
    except OSError as error:
        print(f"credentials file unreadable: {ENV}: {error}", file=sys.stderr)
        return {}
    cfg = {}
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cfg[key.strip()] = value.strip().strip('"').strip("'")
    return cfg


def _read_millidegrees(sensor):
    """Raw hwmon value in millidegrees Celsius, None when unreadable."""
    try:
        return int(sensor.read_text(encoding="utf-8").strip())
    except (OSError, ValueError) as error:
        print(f"unreadable sensor {sensor}: {error}", file=sys.stderr)
        return None


def _hwmon_name(sensor):
    try:
        return (sensor.parent / HWMON_NAME).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def read_temp():
    """Edge temperature in Celsius, read from sysfs with no process forked.

    The amdgpu hwmon node is tried first: its temp1_input is the GPU edge
    temperature. Any other hwmon node exposed on the card (acp, ...) is kept as
    a last resort so a kernel renaming its nodes does not silence the sensor.
    """
    sensors = sorted(DRM.glob(SENSOR_GLOB))
    for sensor in sorted(sensors, key=lambda path: _hwmon_name(path) != PREFERRED_HWMON):
        millidegrees = _read_millidegrees(sensor)
        if millidegrees is not None:
            return round(millidegrees / 1000.0, 1)
    return None


def broker_host(cfg):
    """Broker address from the environment, then the credentials file.

    Never a default: a private address baked in here would be published in the
    repository and would point a reinstalled board at the wrong broker.
    """
    return os.environ.get(BROKER_ENV) or cfg.get("MQTT_HOST")


def broker_port(cfg):
    """Broker port from the environment or the credentials file, 1883 if unset."""
    raw = os.environ.get(PORT_ENV) or cfg.get("MQTT_PORT") or str(MQTT_PORT_DEFAULT)
    try:
        return int(raw)
    except ValueError:
        print(f"invalid MQTT port: {raw!r}", file=sys.stderr)
        return None


def discovery_payload():
    return {
        "name": "GPU Temperature",
        "unique_id": UID,
        "object_id": UID,
        "device_class": "temperature",
        "unit_of_measurement": "\u00b0C",
        "state_class": "measurement",
        "state_topic": STATE_TOPIC,
        "value_template": "{{ value_json.temperature }}",
        "expire_after": 180,
        "availability_topic": STATUS_TOPIC,
        "payload_available": "online",
        "payload_not_available": "offline",
        "device": {
            "identifiers": [NODE],
            "name": "BC-250",
            "manufacturer": "AMD",
            "model": "BC-250 (Cyan Skillfish)",
        },
    }


def main():
    cfg = load_env()
    host = broker_host(cfg)
    if not host:
        print(
            f"no MQTT broker: export {BROKER_ENV} or set MQTT_HOST in {ENV}; "
            "this script ships no default address",
            file=sys.stderr,
        )
        return 2
    port = broker_port(cfg)
    if port is None:
        return 2

    temp = read_temp()
    if temp is None:
        print("no temperature reading", file=sys.stderr)
        return 1

    import paho.mqtt.client as mqtt

    payloads = [
        (DISCOVERY_TOPIC, json.dumps(discovery_payload())),
        (STATE_TOPIC, json.dumps({"temperature": temp, "ts": int(time.time())})),
        (STATUS_TOPIC, "online"),
    ]

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.username_pw_set(cfg["MQTT_USER"], cfg["MQTT_PASS"])
    client.connect(host, port, 30)
    client.loop_start()
    try:
        for topic, payload in payloads:
            info = client.publish(topic, payload, qos=1, retain=True)
            info.wait_for_publish(timeout=10)
            if not info.is_published():
                raise RuntimeError(f"publish failed for {topic}")
    finally:
        client.disconnect()
        client.loop_stop()

    print(f"published {temp} \u00b0C")
    return 0


if __name__ == "__main__":
    sys.exit(main())
