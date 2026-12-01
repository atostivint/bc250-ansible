#!/usr/bin/env python3
"""Publish the BC-250 GPU temperature to Home Assistant over MQTT (discovery).

Runs as a short-lived job on a systemd timer. Publishing a retained discovery
payload means Home Assistant creates the sensor by itself, no YAML edit.
`expire_after` makes the sensor unavailable on the HA side when the board is
asleep, instead of showing a stale value forever.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

ENV = Path.home() / ".config" / "bc250-mqtt.env"
NODE = "bc250"
UID = "bc250_gpu_temp"
STATE_TOPIC = f"bc250/{NODE}/gpu_temp"
STATUS_TOPIC = f"bc250/{NODE}/status"
DISCOVERY_TOPIC = f"homeassistant/sensor/{NODE}/{UID}/config"


def load_env():
    cfg = {}
    for line in ENV.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cfg[key.strip()] = value.strip().strip('"').strip("'")
    return cfg


def read_temp():
    """Edge temperature in C, from rocm-smi then hwmon as a fallback."""
    try:
        out = subprocess.run(
            ["rocm-smi", "--showtemp", "--json"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if out.returncode == 0 and out.stdout.strip():
            data = json.loads(out.stdout)
            devices = data if isinstance(data, list) else [data]
            for dev in devices:
                if not isinstance(dev, dict):
                    continue
                for key, value in dev.items():
                    if "Temperature" in key and "edge" in key.lower():
                        return round(float(value), 1)
    except Exception:
        pass

    for path in sorted(Path("/sys/class/drm").glob("card*/device/hwmon/hwmon*/temp1_input")):
        try:
            return round(int(path.read_text().strip()) / 1000.0, 1)
        except Exception:
            continue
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
    temp = read_temp()
    if temp is None:
        print("no temperature reading", file=sys.stderr)
        return 1

    import paho.mqtt.client as mqtt

    host = cfg.get("MQTT_HOST", "100.127.122.74")
    port = int(cfg.get("MQTT_PORT", "1883"))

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
