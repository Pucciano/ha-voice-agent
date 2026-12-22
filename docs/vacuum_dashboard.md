# Robot vacuum dashboard

The dashboard "Saugroboter" (`dashboard-vacuum`) controls the Ecovacs X1
Omni. It uses the wall display design (`scandi_beige`, see
`docs/wall_display.md`): the shared templates from
`wall_display_templates.yaml` plus the vacuum templates `wd_vacuum_*` in the
room file `config/homeassistant/dashboards/vacuum_dashboard.yaml`.

## Entities

The dashboard expects these entities. They come from MQTT discovery of the
ecovacs-local backend (a separate research repository); nothing in this
repository creates them.

| Entity | Use |
|---|---|
| `vacuum.x1_omni` | State (`cleaning`, `paused`, `returning`, `docked`, `idle`, `error`), attribute `fan_speed` (`"0"`, `"1"`, `"2"`, `"1000"`), services start, pause, stop, return_to_base, set_fan_speed |
| `sensor.x1_omni_status` | Status text in German, shown large in the status card |
| `sensor.x1_omni_battery` | Battery level in % |
| `binary_sensor.x1_omni_charging` | Charging indicator on the battery bar |
| `binary_sensor.x1_omni_mop_attached` | "Wischmopps angelegt": on while the mops are on and the cleaning mode is vacuum and mop (`onWaterInfo.enable` 1; the robot switches the mode itself when the mops are attached), off for vacuum only. Shown in the Station section |
| `binary_sensor.x1_omni_connected` | Pill "Verbunden" / "Getrennt" (robot connected to the local backend) |
| `sensor.x1_omni_station` | Station state as text |
| `sensor.x1_omni_error` | Error code, 0 = no error |
| `sensor.x1_omni_water_amount` | Raw water amount 1 to 3 (diagnostic, not on the dashboard) |
| `select.x1_omni_water_level` | Water amount for mopping: `Niedrig`, `Mittel`, `Hoch` (robot values 1 to 3, names as in the vendor app); selecting an option sends `setWaterInfo` to the robot |
| `select.x1_omni_mop_mode` | Mop scrub mode: `Standard`, `Tief` (`setWaterInfo.sweepType` 1/2, verified from the vendor app `mop_mode_v1`); selecting an option sends the full `setWaterInfo` (the backend fills the current amount/type) and reads the value back, since the robot sends no `onWaterInfo` event for a scrub change |
| `sensor.x1_omni_last_clean_area` | Last cleaning, m² |
| `sensor.x1_omni_last_clean_duration` | Last cleaning, minutes |
| `sensor.x1_omni_last_clean` | End of the last cleaning run (timestamp), any mode. Attributes: `start`, `end`, `mode` (`mop`, `vacuum`, `unknown`), `type` (`auto`, `spotArea`, `customArea`), `area` (m²), `duration_min` (robot cleaning time without station stops), `elapsed_min` (start to end), `cid` |
| `sensor.x1_omni_last_clean_mop` | End of the last run with vacuum and mop (timestamp), same attributes |
| `sensor.x1_omni_last_clean_vacuum_only` | End of the last run with vacuum only (timestamp), same attributes |
| `sensor.x1_omni_rooms` | Number of rooms as state; attributes `width` and `height` (pixels of the map image) and `rooms`, a list of `{id, name, x, y}` with x and y as fractions (0 to 1) of the map image |
| `image.x1_omni_map` | Map as PNG with a transparent background, re-published every 2 to 3 s while cleaning; the map card draws it under its vector layers |
| `sensor.x1_omni_map_geometry` | Map geometry in robot millimetres for the map card: rooms (contour, name, type, neighbours, cleaning order), furniture, no-go and no-mop boundaries, walls. State is a revision counter. Contract: `docs/home-assistant-map.md` in the ecovacs-x1-omni research repository |
| `sensor.x1_omni_map_edit` | Outcome of the last map edit the card sent (`ok`, `error`, `detail`); state is the request id |
| `text.x1_omni_room_<id>_name` | One per robot room (configuration entities on the device page, "Raumname <id>"). State is the name the map shows; setting it renames the room on the robot (1 to 32 characters, room type and icon kept). The new name appears on the map labels and room chips within a few seconds. Not yet on the dashboard |
| `camera.x1_omni_camera` | Live view of the robot's camera (local KVS replica, research repository `ecovacs-x1-omni/deploy/kvs/`). Shown as a native `picture-entity` card (`camera_view: live`) in the Kamera section |
| `switch.x1_omni_camera` | "Kamera-Übertragung": on starts a live-view session (the backend arms its local viewer, verifies the robot's live-view secret, sends `StartAkvsVideo`/`videoOpened` and waits for frames), off ends it (the viewer drops the session; the robot has no working stop command, so this is the only way). The state is whether the viewer receives frames, so it also turns off by itself if the session breaks. Needs the secret file and the viewer's control listener on the backend host (`deploy/kvs/README.md` in the research repository). Replaces the former `button.x1_omni_camera_start`/`_stop` |

The automation `x1_omni_camera_stream_reset` ("Saugroboter-Kamera zurücksetzen",
`config/homeassistant/vacuum_camera/automation.yaml`, posted as JSON to
`/api/config/automation/config/x1_omni_camera_stream_reset`) reloads the generic camera entry
10 s after the switch goes off, and on "on" if the camera is still unavailable. Home Assistant
marks a camera unavailable once its stream worker fails, which every "off" causes (the RTSP
source disappears), and only a later successful stream start clears it; the live card starts
no stream for an unavailable entity, so without the reload the picture would stay at "nicht
verfügbar" after the first off/on cycle.

The header of the dashboard is the shared one and reads lights, windows and
persons of the house, as on the other wall displays.

## Layout

`main`: header, the status card, "Karte", "Kamera", "Räume", "Steuerung", "Saugstufe", "Wassermenge", "Wischmodus" and "Zeitpläne". `side`:
"Fehler" (only while the error code is not 0), "Station" and "Letzte
Reinigung". Portrait shows one column, a landscape screen of 900 CSS px or
more shows two.

| Section | Content |
|---|---|
| Saugroboter | State text from `sensor.x1_omni_status` in large type, the connection pill, battery bar with percentage and charging icon (green while charging, amber below 20 %) |
| Karte | `custom:x1-map-card` (see "Map card" below): the map with room tints, furniture, boundaries and the robot in 2D, or a rotatable 3D model of the flat with furniture. Below the map a tool bar for room cleaning and map editing |
| Kamera | Live view of `camera.x1_omni_camera`, with one toggle icon in the section's corner (`switch.x1_omni_camera`, lit while streaming). The live card is only mounted while the switch is on, which means frames are arriving: a live card opened earlier gets a 404 from the still empty RTSP source and does not retry once the stream starts. While the switch is off a placeholder ("Kamera aus") is shown. Turning it on takes about 3 s, or up to about 25 s right after a stop |
| Räume | One chip per room of `sensor.x1_omni_rooms`, sorted by name, as the robot reports them. A tap asks "<Raum> jetzt reinigen?" and publishes the room id as a JSON list (`["2"]`, retain off, QoS 1) to `ecovacs-local/x1-omni/command/clean_segments` with `mqtt.publish`. The chips are dimmed and do nothing while the vacuum is cleaning or returning, or unavailable. The section is hidden while there are no rooms. There are twelve slots; more rooms need more slots in `wd_vacuum_rooms` |
| Steuerung | Four tiles: Start (Fortsetzen while paused), Pause, Stopp, Zur Station. A tile is dimmed and does nothing when the action does not fit the state (Pause only while cleaning, Stopp while cleaning, paused or returning, Zur Station unless docked or already returning). Stopp and Zur Station ask for confirmation |
| Saugstufe | Four chips "Leise", "Standard", "Stark", "Max" (robot values 1000/0/1/2, verified from the vendor app `clean_speed_v1`); the current `fan_speed` is highlighted, a tap calls `vacuum.set_fan_speed`. `fan_speed_list` carries the same labels |
| Wassermenge | Three chips "Niedrig", "Mittel", "Hoch"; the current option of `select.x1_omni_water_level` is highlighted, a tap calls `select.select_option`. Dimmed while the robot is offline or the select is unavailable |
| Wischmodus | Two chips "Standard", "Tief"; the current option of `select.x1_omni_mop_mode` is highlighted, a tap calls `select.select_option`. Dimmed while the robot is offline or the select is unavailable |
| Zeitpläne | `custom:x1-schedule-card` (see "Schedule card" below): the schedules stored on the robot, with a switch each and an editor, and the do-not-disturb window |
| Fehler | Error code, shown only while `sensor.x1_omni_error` is not 0, `unavailable` or `unknown`. A tap opens the sensor details |
| Station | Station state, the current water amount (`select.x1_omni_water_level`), the mop mode (`select.x1_omni_mop_mode`) and "Wischmopps" (`angelegt` / `abgenommen` from `binary_sensor.x1_omni_mop_attached`) |
| Letzte Reinigung | When the last run with vacuum and mop and the last run with vacuum only ended ("heute 09:41", "gestern 18:05", weekday within a week, else the date), then area in m² and duration in min of the last run |

An entity that is unavailable or unknown shows "Nicht erreichbar" (state of
the vacuum) or "–" (values). The controls are then dimmed.

## Map card

`config/homeassistant/www/x1-map-card/x1-map-card.js` is a Lovelace card
without external dependencies (one ES module, shadow DOM, pointer events
only, so it works inside `custom:button-card`). It reads the `--wd-*`
palette of the wall display templates.

| Tool | What it does | Robot command (via the bridge) |
|---|---|---|
| Räume | Select rooms, "Reinigen" cleans them in cleaning order | `clean_segments` |
| Umbenennen | Name and room type of one room | `map_edit` `rename` |
| Zusammenführen | Two or more adjacent rooms; the last one tapped keeps its id | `map_edit` `merge` |
| Teilen | Drag a line through a room | `map_edit` `divide` |
| Grenzen | Add, move or delete no-go zones and no-mop zones (rectangle or line) | `map_edit` `boundary_*` |
| Reihenfolge | Tap rooms in the order they should be cleaned | `map_edit` `order` |
| Bereich | Draw a rectangle and clean it once or twice | `map_edit` `clean_area` |

Every robot-changing action asks first. The edit tools are dimmed while the
robot cleans, returns or is paused. The card waits up to 30 s for
`sensor.x1_omni_map_edit` with the request id and shows the outcome as a
toast. Merging and dividing delete all schedules on the robot, dividing
resets every room type (vendor app behaviour).

2D: two fingers pan and zoom, Ctrl/Cmd + mouse wheel zooms, a double tap
fits the map again. 3D: drag rotates, two fingers or Ctrl/Cmd + wheel zoom.
With a floor plan in `sensor.x1_omni_map_geometry` (`plan`, see
`docs/home-assistant-map.md` in the research repository) the card draws its
walls, windows (blue) and doors (dashed) over the raster in 2D, and builds
the 3D model from it: plan rooms as floors (tinted like the robot room they
belong to), walls with door gaps and low window parapets. Without a plan the
3D walls follow the room contours traced from the raster, which are stepped.

Options (all optional):

| Option | Default |
|---|---|
| `title` | `Karte`; `false` hides it (the dashboard section has its own) |
| `floorplan` | `true`: draw the aligned floor plan (walls, doors, windows; 3D floors) when the geometry sensor carries one |
| `height` | `460` (px, 200 to 1400) |
| `editable` | `true`; `false` shows only the Räume tool |
| `geometry_entity`, `meta_entity`, `image_entity`, `vacuum_entity`, `edit_entity` | the `x1_omni` entities above |
| `edit_topic`, `clean_segments_topic` | `ecovacs-local/x1-omni/command/map_edit`, `.../clean_segments` |

### Installing the card

Home Assistant serves `/config/www` as `/local`. The card goes to
`/config/www/x1-map-card/x1-map-card.js`, either copied by hand (Samba,
File editor) or fetched with the Downloader integration (Settings →
Devices & services → Add → Downloader, download folder `www`):

```yaml
action: downloader.download_file
data:
  url: http://<dev-machine>:<port>/x1-map-card.js
  subdir: x1-map-card
  filename: x1-map-card.js
  overwrite: true
```

Then add the resource once (Settings → Dashboards → ⋮ → Resources,
JavaScript module) and bump `v` on every update so browsers reload it:

```text
/local/x1-map-card/x1-map-card.js?v=<first 10 hex digits of sha256>
```

Kiosk browsers on the wall displays may block a resource on another host,
so serve the card from Home Assistant, not from a development machine.

## Schedule card

`config/homeassistant/www/x1-schedule-card/x1-schedule-card.js` lists and edits
the cleaning schedules. They are stored on the robot, which runs them itself;
Home Assistant is only needed to change them. The card has no dependencies and
follows the same rules as the map card (pointer events only, `--wd-*` palette).

- List: time, weekdays, rooms and settings, a switch per schedule. A tap on
  the text opens the editor.
- Editor: time (tap = one step, hold = fast), weekdays (none = runs once and
  is then switched off), whole home or chosen rooms, and the settings:
  - "Aktuelle": whatever is set on the robot when the schedule starts.
  - "Eigene": suction, water and passes for this schedule only, per room or
    for all rooms at once.
- Saving shows "Zeitplan gespeichert" only after the backend has read the
  schedule back from the robot.
- While do-not-disturb is on, the robot skips every schedule inside that
  window. The card warns about such schedules. "Nicht stören" below the list
  has a switch; a tap on its text sets start and end. The window may cross
  midnight.
- Merging or dividing rooms and deleting the map removes all schedules.

It reads `sensor.x1_omni_schedules` (state = number of active schedules,
attributes `schedules` and `dnd`), `sensor.x1_omni_schedule_edit` (outcome of
the last request) and `sensor.x1_omni_rooms`, and publishes to
`ecovacs-local/x1-omni/command/schedule`. All names can be changed with
`schedules_entity`, `edit_entity`, `rooms_entity`, `vacuum_entity`,
`water_entity` and `topic`.

Install it like the map card, with `x1-schedule-card` in place of
`x1-map-card` in the paths and the resource URL.

## Last cleaning runs

The backend decides per run whether it mopped. The robot reports `onWaterInfo.enable` 1
when the cleaning mode is vacuum and mop and 0 for vacuum only (the same value as
`binary_sensor.x1_omni_mop_attached`). A mop wash in the station
during the run or up to 10 minutes before it also counts as mopping. A run starts when the
robot drives off to clean and ends when it is back at rest (idle or drying the mops). Stops
at the station for washing or emptying do not end it; the mop washes before and after a
run are not part of it. Mapping runs and runs aborted within
two minutes without a report are not recorded. A run whose mode the backend could not see
only updates `sensor.x1_omni_last_clean`.

The runs are retained on Home Assistant's broker (`ecovacs-local/x1-omni/state/last_clean`),
so they survive a restart of the backend and of Home Assistant. Runs from before the
backend had this feature are unknown; the sensors read "unknown" until the next run.

## Room cleaning

The dashboard publishes the room ids straight to the backend, so it does not
depend on a mapping to Home Assistant areas. For automations and voice,
map the areas once in Home Assistant: Settings → Entities → Saugroboter →
cog → "Map vacuum segments to areas". `vacuum.clean_area` with area ids then
works too.

## Prerequisite

Create an empty storage dashboard once, before the first deploy: Settings →
Dashboards → Add dashboard → "New dashboard from scratch", title
"Saugroboter", URL `dashboard-vacuum`. The entry in `DASHBOARDS` in
`scripts/wall_display_deploy.py` is already there.

## Deploy

```bash
make wall-display-check
```

```bash
make wall-display-diff HA_ENV=<path-to-env-file>
```

```bash
make wall-display-deploy HA_ENV=<path-to-env-file>
```

`deploy` saves only dashboards that differ. Open the dashboard on a device
with kiosk-mode's query string, which hides the header and the sidebar:

```text
http://<home-assistant>:8123/dashboard-vacuum/home?kiosk
```

The room file sets no kiosk-mode user, so the dashboard looks normal on other
devices.

## Testing checklist

- `make wall-display-check` and `make wall-display-test` pass (offline).
- With the robot docked: Start is active, Pause, Stopp and Zur Station are dimmed.
- Start: the state changes to "Reinigt", Pause and Stopp become active.
- Pause, then "Fortsetzen" resumes the cleaning.
- Stopp and Zur Station show a confirmation first.
- Each of the four chips sets the fan speed; the highlight follows the
  attribute within a moment.
- The battery bar shows the charging icon while docked and charging.
- With the backend stopped: the pill reads "Getrennt" or "Nicht erreichbar",
  values show "–", nothing breaks.
- Set the error sensor to a code other than 0: the "Fehler" section appears.
- Day and night palette follow `sun.sun`, as on the other displays.
- After a run with vacuum and mop, "Saugen + Wischen" shows "heute" and the end time;
  after a run with vacuum only, "Nur Saugen" does. The other row keeps its value.

## Troubleshooting

| Symptom | Cause |
|---|---|
| Deploy reports that the dashboard does not exist | The empty storage dashboard `dashboard-vacuum` is missing, see Prerequisite |
| "Nicht erreichbar" in the status card | `vacuum.x1_omni` is unavailable or missing; check the MQTT discovery and the backend |
| Pill "Getrennt" | The robot is not connected to the local backend; `binary_sensor.x1_omni_connected` is off |
| "Konfigurationsfehler" in the Karte section | The card resource did not load: check the resource URL and that `/local/x1-map-card/x1-map-card.js` answers 200 |
| "Konfigurationsfehler" in the Zeitpläne section | The resource `/local/x1-schedule-card/x1-schedule-card.js` did not load |
| Saving a schedule shows "Keine Antwort vom Roboter" | The bridge is down |
| Saving a schedule shows "Fehler: ..." with a timeout | The broker ACL lacks the schedule commands (`getSched_V2`, `setSched_V2`, `getScene`, `setScene`, `getBlock`, `setBlock`) |
| A schedule did not start | It lies in the do-not-disturb window, the battery was low, the robot was busy, or the map changed |
| "Kartendaten nicht verfügbar" | `sensor.x1_omni_map_geometry` is unavailable or empty; check the ha-bridge of the local backend |
| An edit shows "Keine Antwort vom Roboter" | No `sensor.x1_omni_map_edit` update within 30 s: the bridge is down or the broker ACL lacks `setMapSet_V2` |
| No room chips or labels | `sensor.x1_omni_rooms` is unavailable, has 0 rooms or lacks the `rooms`, `width` or `height` attributes |
| Room chips dimmed | The vacuum is cleaning, returning or unavailable |
| No chip is highlighted | `fan_speed` is not one of "0", "1", "2", "1000", or the attribute is missing |
| A control does nothing | It is dimmed because the action does not fit the state; check `vacuum.x1_omni` |
| "Fehler" section does not disappear | `sensor.x1_omni_error` has a state other than 0 |
| Header and sidebar visible | The URL lacks `?kiosk` |
| Other symptoms (fonts, touch, kiosk) | See Troubleshooting in `docs/wall_display.md` |
