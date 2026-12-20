# Water leak alert

`config/homeassistant/leak_alert/automation.yaml` (`automation.water_leak_alert`,
"Wasseralarm") warns when one of these sensors turns on:

| Sensor | Device | Spoken place |
|---|---|---|
| `binary_sensor.laundry_leak_water_leak` | IKEA KLIPPBOK, "Wassermelder Waschküche" | in der Waschküche |
| `binary_sensor.kitchen_dishwasher_leak_water_leak` | "Wassermelder Spülmaschine" | bei der Spülmaschine in der Küche |

- time-sensitive push notification to both iPhones, at home or away;
- then one spoken warning on every available AIVI satellite.

It warns once per wet event; a sensor must report dry before it can warn
again. If both get wet, the warnings follow each other.

To add a sensor, add it to the trigger and to `places`.

## Deploy

Post the file as JSON to `/api/config/automation/config/water_leak_alert`,
with the two `notify.mobile_app_<…>` placeholders replaced by the real actions
from `~/.config/aivi/window_alert_phones.json` (see `window_alert.md`).
