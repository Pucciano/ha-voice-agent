"""Evaluate the bathroom heating templates (issue #34) with controlled HA states.

Variables and template conditions are rendered like Home Assistant does; the
triggers themselves are not simulated.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from test_window_alert import Home, native

ROOT = Path(__file__).resolve().parents[2]
AUTOMATIONS = yaml.safe_load((ROOT / "config/homeassistant/bathroom_heating/automation.yaml").read_text())
WINDOW = yaml.safe_load((ROOT / "config/homeassistant/window_alert/automation.yaml").read_text())
CLIMATE = "climate.bathroom_thermostat"
BATH = "binary_sensor.bathroom_window_contact"
COMFORT = "input_boolean.bathroom_heating_comfort"


def run(name, home, trigger):
    config = next(a for a in AUTOMATIONS if a["id"] == name)
    env = home.environment()
    env.globals["has_value"] = lambda e: home.states(e) not in ("unknown", "unavailable")
    scope = {"trigger": trigger}
    for key, value in config["variables"].items():
        scope[key] = native(env.from_string(value).render(scope).strip()) if isinstance(value, str) else value
    met = all(env.from_string(c["value_template"]).render(scope).strip() == "True"
              for c in config["conditions"])
    return scope, met


def bath(**overrides):
    home = Home(**{
        CLIMATE: "heat", BATH: "off", COMFORT: "off", "binary_sensor.arbeitstag": "on",
        "input_number.bathroom_heating_comfort_temperature": "21.0",
        "input_number.bathroom_heating_standby_temperature": "17.5",
        **overrides})
    home.attributes[(CLIMATE, "temperature")] = 17.5
    return home


@pytest.mark.parametrize("trigger, workday, home_count, comfort, met", [
    ("workday_morning", "on", "2", "on", True),
    ("workday_morning", "off", "2", "keep", False),
    ("free_day_morning", "off", "1", "on", True),
    ("free_day_morning", "on", "1", "keep", False),
    ("workday_morning", "on", "0", "keep", False),
    ("night", "on", "2", "off", False),  # already off
])
def test_schedule(trigger, workday, home_count, comfort, met):
    scope, ok = run("bathroom_heating_schedule",
                    bath(**{"binary_sensor.arbeitstag": workday, "zone.home": home_count}),
                    SimpleNamespace(id=trigger))
    assert scope["comfort"] == comfort and ok is met


@pytest.mark.parametrize("trigger", ["night", "leaving"])
def test_night_and_leaving_switch_to_standby(trigger):
    scope, ok = run("bathroom_heating_schedule", bath(**{COMFORT: "on"}), SimpleNamespace(id=trigger))
    assert ok and scope["comfort"] == "off"


def test_apply_sets_comfort_target():
    scope, ok = run("bathroom_heating_apply", bath(**{COMFORT: "on"}), SimpleNamespace(id=None))
    assert ok and scope["target"] == 21.0


def test_apply_skips_when_already_at_target_or_window_open():
    assert not run("bathroom_heating_apply", bath(), SimpleNamespace(id=None))[1]
    assert not run("bathroom_heating_apply", bath(**{COMFORT: "on", BATH: "on"}), SimpleNamespace(id=None))[1]


def test_apply_turns_an_off_thermostat_back_on_to_standby():
    scope, ok = run("bathroom_heating_apply", bath(**{CLIMATE: "off"}), SimpleNamespace(id=None))
    assert ok and scope["target"] == 17.5


def test_apply_and_window_table_use_the_same_contacts():
    apply = next(a for a in AUTOMATIONS if a["id"] == "bathroom_heating_apply")
    room = WINDOW[0]["variables"]["rooms"]["bathroom"]
    assert apply["variables"]["contacts"] == list(room["contacts"])
    assert apply["triggers"][1]["entity_id"] == list(room["contacts"])
    assert room["restored_by"] == "automation.bathroom_heating_apply"
