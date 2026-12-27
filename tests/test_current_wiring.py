"""Lock the deployable configuration to the rev-5 soldered wiring."""

from pathlib import Path

import yaml


PROJECT_ROOT = Path(__file__).parents[1]


def load_config() -> dict:
    with (PROJECT_ROOT / "src" / "config.yaml").open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def test_both_ultrasonic_sensors_are_enabled_on_rev5_pins():
    config = load_config()

    assert config["sensors"]["enabled"] == [1, 2]
    assert config["pins"]["sensor1_trigger"] == 23
    assert config["pins"]["sensor1_echo"] == 24
    assert config["pins"]["sensor2_trigger"] == 17
    assert config["pins"]["sensor2_echo"] == 27


def test_active_gpio_assignments_are_unique():
    config = load_config()
    pins = config["pins"]
    active = [
        pins["sensor1_trigger"],
        pins["sensor1_echo"],
        pins["sensor2_trigger"],
        pins["sensor2_echo"],
        pins["limit_switch"],
    ]

    assert len(active) == len(set(active))


def test_sh1106_uses_dedicated_i2c_bus_not_sensor_gpio():
    config = load_config()

    assert config["display"]["enabled"] is True
    assert config["display"]["type"] == "sh1106"
    assert config["display"]["i2c_bus"] == 1
    assert config["display"]["address"] == 0x3C
    assert config["sensor_layout"] == {"spacing_cm": 58.42, "zone_width_cm": 76.20}
