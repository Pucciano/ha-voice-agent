# Presence zones and work time

Home Assistant zones are global: every zone applies to every person, no matter
which user created it. Ownership ("whose work is this?") is expressed with
**labels** on the zone entities, never with separate per-person zones.

All names, addresses and coordinates live only in Home Assistant. This file uses
placeholders (`<person>`, `<work place>`).

## Zones

| Rule | Why |
| --- | --- |
| One zone per place, short display name | The zone name becomes the person state ("<person> is at <work place>") |
| Radius at least 100–150 m for work places, 75 m for home | iOS geofencing is unreliable below ~100 m |
| English entity IDs (`zone.parents_in_law`), German display names | Repository convention |
| Only places that are actually visited | The iOS app monitors about 20 regions at most |

Labels in use:

- `work_<person>`: work places of that person (one label per person)
- `family`: family places, not used for time tracking

Adding a work place: create the zone in the UI, rename the entity ID to English,
add the `work_<person>` label. Sensors and the automation pick it up on the next
person state change; nothing else needs editing.

## Entities per person

| Entity | Kind | Purpose |
| --- | --- | --- |
| `binary_sensor.<person>_at_work` | Template helper | On while the person is in a zone with label `work_<person>`; delay on/off 2 min |
| `sensor.<person>_work_time_today` | History stats helper | Hours at work since midnight |
| `sensor.<person>_work_time_week` | History stats helper | Hours at work since Monday |
| `calendar.<person>_work_time` | Local Calendar | One event per stay: summary = zone name, start = enter, end = leave |

Template of the binary sensor:

```jinja
{% set zones = label_entities('work_<person>') | select('match', 'zone\\.')
   | map('state_attr', 'friendly_name') | list %}
{{ states('person.<person>') in zones }}
```

## Automation `automation.work_time_log`

Triggers on any state change of the person entities that holds for 2 minutes.
If the previous state was one of the person's work zones, the stay lasted at
least 5 minutes, and the new state is not `unknown`/`unavailable`, it calls
`calendar.create_event` on `calendar.<person>_work_time` with the real enter
and leave times (`from_state.last_changed` and `to_state.last_changed`).

The recorder keeps state history for 10 days only; the calendar is the durable
record and can be exported as `.ics`.

## Dashboard `dashboard-work-time` ("Arbeitszeit")

A storage-mode dashboard built from
`config/homeassistant/dashboards/work_time.yaml` and the shared wall display
templates by `scripts/wall_display_deploy.py`, so it follows the wall display
look. It has one card per person (two slots):

- Persons are found at runtime: every `person.<id>` with a
  `calendar.<id>_work_time` gets a slot, in the order of the entity ids. The
  work zones are the zones labelled `work_<id>`. The file holds no names,
  places or entity ids of persons.
- Each card shows the current week, the last four weeks and the latest stays,
  read from the calendar over the REST API, plus a running stay while the
  person is in a work zone.
- The cache is renewed when the person changes state, 150 s after that (the
  automation writes the event 2 minutes after leaving), and otherwise every
  5 minutes.
- The pure date and sum functions are tested by
  `tests/wall_display/test_work_time_logic.py` (`make wall-display-test`).

## Known limits

- Times come from phone geofencing and can be off by a few minutes. They are a
  personal record, not an official time sheet.
- A Home Assistant restart during a stay resets `last_changed` of the person, so
  that event starts at the restart time.
- The phone must reach Home Assistant from outside (VPN or remote URL), or the
  person stays `home`.
