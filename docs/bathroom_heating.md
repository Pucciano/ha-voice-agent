# Bathroom heating

The bathroom radiator has a Sonoff TRVZB thermostat (Zigbee2MQTT,
`climate.bathroom_thermostat`, firmware 1.4.4). Home Assistant runs its
schedule (issue #34). The configuration lives in
`config/homeassistant/bathroom_heating/`; the window logic lives in
`config/homeassistant/window_alert/` (see `docs/window_alert.md`).

## Behaviour

The thermostat always runs in mode `heat`. Its own weekly schedule (auto
mode) is not used. Home Assistant sets the target temperature:

| When | Target |
|---|---|
| Workday (`binary_sensor.arbeitstag`, no weekends or public holidays) at "Start Arbeitstag" (05:30) | comfort (21 °C) |
| Other days at "Start freier Tag" (08:00) | comfort |
| "Nachtabsenkung" (22:00) | standby (17.5 °C) |
| Last person leaves (`zone.home` to 0) | standby |
| "Badheizung Komfort" switched by hand | comfort / standby |
| A bathroom window opens | `off` (frost protection 7 °C, may fall below standby) |
| The window closes again | current comfort / standby target |

- The morning switch happens only while somebody is at home.
- A target set by hand on the thermostat or in the dashboard stays until
  the next change of comfort/standby or the next window close.
- If the thermostat was unreachable, it gets the current target when it
  comes back, and at every Home Assistant start.

## Room sensor

The thermostat sits at the radiator and read about 3 to 4 °C more than the
room sensor. A fixed offset would be wrong as soon as the radiator's
temperature changes, so the thermostat regulates on the room sensor
(`sensor.bathroom_climate_temperature`):

- `select.bathroom_thermostat_temperature_sensor_select` = `external`
- `bathroom_thermostat_room_sensor` writes the room temperature to
  `number.bathroom_thermostat_external_temperature_input` on every change,
  every 30 minutes and when the thermostat comes back.
- If the room sensor has no value for an hour, the automation switches to
  `internal`; with the next valid value it goes back to `external`.

`local_temperature_calibration` stays 0.

## Valve

The TRVZB calibrates its valve stroke itself after mounting and after a
restart (`closing_steps`, `idle_steps`; after the 1.4.4 update 305 / 201).
`valve_opening_degree` / `valve_closing_degree` limit how far the valve
opens while heating and closes while idle; both stay at 100 %. Lower values
only help against noise or for hydraulic balancing.

## Entities

| Entity | Name | Purpose |
|---|---|---|
| `input_boolean.bathroom_heating_comfort` | Badheizung Komfort | On: comfort, off: standby |
| `input_number.bathroom_heating_comfort_temperature` | Badheizung Komforttemperatur | 21 °C |
| `input_number.bathroom_heating_standby_temperature` | Badheizung Standbytemperatur | 17.5 °C |
| `input_datetime.bathroom_heating_workday_start` | Badheizung Start Arbeitstag | 05:30 |
| `input_datetime.bathroom_heating_free_day_start` | Badheizung Start freier Tag | 08:00 |
| `input_datetime.bathroom_heating_night` | Badheizung Nachtabsenkung | 22:00 |
| `automation.bathroom_heating_schedule` | Badheizung Zeitplan | Comfort/standby by time and leaving |
| `automation.bathroom_heating_apply` | Badheizung Sollwert | Target to the thermostat unless the window is open |
| `automation.bathroom_thermostat_room_sensor` | Badheizung Raumsensor | Room temperature to the thermostat |

None of them is exposed to Assist. Deploy as for the window alert: helpers
through `<domain>/create` with the key as the name, then `<domain>/update`
and the first values; automations through the automation config API.

## Wall displays

The climate rows of both wall displays show a chip left of the room
temperature for every area with a `climate` entity: a flame and the target
while the radiator heats, a radiator and the target while it is idle, "aus"
while it is off. A tap opens the thermostat (more-info). See
`docs/wall_display.md`.

## Testing

- `uvx --with pyyaml --with jinja2 pytest tests/homeassistant` covers the
  schedule decisions, the target and the window conditions.
- Live on 2026-11-11 after the OTA update: `heat` 25 °C gave
  `hvac_action: heating` and a motor run, `off` went to 7 °C idle; with the
  room sensor the measured value dropped from 23.2 to 20.1 °C; comfort on
  gave 21 °C heating, comfort off 17.5 °C idle.
