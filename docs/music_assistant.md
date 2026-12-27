# Music Assistant for AIVI

This optional configuration uses the existing cloud speech pipeline and
OpenAI-compatible proxy. It also works with a local upstream that supports
the same tool calls. Spotify playback still needs network access.

## Installation and rollback

1. Save the existing agent instructions, pipeline choices and Assist
   exposures. Verify that the Spotify **music provider** in Music Assistant
   can play a track. Spotify Connect alone exposes receivers to Spotify.
2. In HA, enable only the Music Assistant entry for the current app. In the
   December 2026 installation this was the entry discovered by `hassio`.
   Leave the older `zeroconf` entry and HA's standalone Spotify integration
   disabled. Check for duplicate players and review Assist exposures again
   after enabling the integration.
3. In [script.yaml](../config/homeassistant/music/script.yaml), replace the
   two example entity IDs in `music_target` with the actual **MA speaker**
   entities. Use the Sendspin player “Wohnzimmer AIVI” in the living room
   and the MA Bluesound player “Küche” in the kitchen. The ESPHome audio
   output and the native BluOS entity are separate devices in HA. Keep the
   jack automations enabled. The Sendspin route keeps music in the satellite
   echo reference.
4. Merge the three script mappings into the HA scripts configuration.
   Alternatively create each script under its exact key with its mapping
   as the script body. Check configuration and reload scripts. Expose only
   `script.music_play` and `script.music_control` from this set to Assist.
   Keep the target helper, duplicate MA players, satellite mute and training
   recording switches out of the voice tool list.
5. Build the changed proxy as a new image and keep the previous image for
   rollback. Use the existing capture mount and API keys. Copy the
   [instructions](../config/homeassistant/llm_assistant_instructions.de.txt)
   into the llama.cpp agent. For initial testing clone AIVI Cloud and
   **disable “Prefer handling commands locally” in the clone**. Otherwise
   “Spiele …” may run locally as HassMediaSearchAndPlay and “Starte …”
   may be matched as HassTurnOn. A local action can bypass both the proxy
   guard and LLM capture. This setting also sends ordinary commands through
   the model, with the corresponding latency, privacy and request costs.
   Leave the separate offline pipeline intact.
6. Before switching the satellite, test a search, a missing title, an
   unavailable target and a controlled playback at a safe listening level.
   Check the returned MA URI against the player's actual media_content_id.
   Confirm that the queue changes only on the intended player. Check timers,
   volume and other household commands on the clone. Return to the original
   pipeline, image, exposures and instructions to roll back. Remove only
   these three scripts and restore the previous integration state.

## Tool contract

| Script | Operations | Result |
| --- | --- | --- |
| `music_play` | `search`, `play`, `queue` with `query`, `media_type`, optional `artist` and `room` | Exact Spotify match by name, type and optional artist among the first ten hits |
| `music_control` | `current`, `pause`, `resume`, `stop`, `next`, `previous`, `repeat_one`, `repeat_off`, `shuffle_on`, `shuffle_off`, `transfer` | State or acknowledgement. Transfer takes a source room and `destination_room` |

For “Spiele Umbrella von Rihanna auf Spotify”, the expected call is

```json
{"operation":"play","query":"Umbrella","artist":"Rihanna","media_type":"track"}
```

The living room is the fallback for the current single satellite. Unknown
rooms and grouped or unavailable players fail closed. Search takes the
config entry from the target. Only a Spotify URI returned by MA can reach
play_media. Library-only URIs, fuzzy matches and other sources are ignored.
A regular track takes precedence over a radio edit. Multiple artists for
an unspecified performer cause a clarification. Compilation or collection
requests return `requested`. A track returns `playing` only when the MA
player reports that URI while playing within eight seconds. Otherwise the
answer is unconfirmed. This checks the player, not audible sound.

The proxy narrows tools on recognised German music turns and checks the
returned call even if the upstream ignores the tool list. It accepts a
single call per turn. A text answer without a call passes through unless it claims
playback, pausing or another change; such a claim is replaced by a fixed
message. It does not interpret every sentence or enforce
permissions on unrelated commands. Keep HA exposure restrictive. The
original request stays in the capture. The additional `routing` object
records the selected tool names, decision and, when replaced, the proposed
model response. The normal `response` is what HA received. See the
[review workflow](training_pipeline.md#4-llm-dataset-preparation).

## Extending and testing

Add rooms to the map and room selectors, keeping device IDs out of the
model interface. Extend the operation lists in the scripts and proxy
together. Keep existing argument meanings stable. For more providers,
introduce an explicit source selector and validate its URI scheme in HA.
Keep raw captures and frozen evaluation cases separate from training.

Run the simulated HA, proxy and training tests with pytest, Jinja2, PyYAML,
the proxy dependencies and the training extras installed.

```bash
python -m pytest tests/homeassistant tests/llm_proxy tests/training
```

The [model evaluation cases](../training/eval/assist_agent_cases.de.json)
require a new template with both music scripts. The evaluator calls the
chosen model directly and never executes its proposals. It measures the
model's first action separately from the proxy guard and playback tests.

References include [MA voice support](https://www.music-assistant.io/integration/voice/),
[MA playback](https://www.music-assistant.io/faq/massplaymedia/) and
[the HA integration](https://www.home-assistant.io/integrations/music_assistant/).
