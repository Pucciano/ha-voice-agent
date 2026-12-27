"""Run the shipped HA sequences with simulated MA actions and player states."""

import re
from pathlib import Path

import pytest
import yaml
from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment

SCRIPTS = yaml.safe_load(
    (
        Path(__file__).resolve().parents[2]
        / "config/homeassistant/music/script.yaml"
    ).read_text()
)
LIVING = "media_player.wohnzimmer_aivi"
KITCHEN = "media_player.pulse_flex_8944"
SONG = {
    "name": "Umbrella",
    "uri": "spotify--example://track/original",
    "artists": [{"name": "Rihanna"}, {"name": "JAY-Z"}],
}
PLAY = {
    "operation": "play",
    "query": "Umbrella",
    "artist": "Rihanna",
    "media_type": "track",
}


class Script:
    """Small interpreter for the actions used here, with immediate timeouts."""

    def __init__(self):
        self.catalog = {"tracks": [SONG]}
        self.services = []
        self.attributes = {}
        self.states = {LIVING: "idle", KITCHEN: "idle"}
        self.confirm = True
        self.env = NativeEnvironment(undefined=StrictUndefined)
        self.env.filters["regex_match"] = lambda s, p: bool(re.match(p, s))
        self.env.globals.update(
            integration_entities=lambda domain: (
                [LIVING, KITCHEN] if domain == "music_assistant" else []
            ),
            states=self.states.get,
            state_attr=lambda e, k: self.attributes.get((e, k)),
            is_state=lambda e, s: self.states[e] == s,
            config_entry_id=lambda e: "ma",
        )

    def run(self, script="music_play", **ctx):
        def render(v):
            if isinstance(v, dict):
                return {k: render(value) for k, value in v.items()}
            if isinstance(v, str) and "{{" in v:
                return self.env.from_string(v).render(**ctx)
            return v

        steps = list(SCRIPTS[script]["sequence"])
        while steps:
            step = steps.pop(0)
            if "variables" in step:
                for k, v in step["variables"].items():
                    ctx[k] = render(v)
            elif "if" in step:
                if render(step["if"]):
                    steps[:0] = step["then"]
            elif "choose" in step:
                steps[:0] = next(
                    (
                        b["sequence"]
                        for b in step["choose"]
                        if render(b["conditions"])
                    ),
                    step["default"],
                )
            elif "wait_template" in step:
                ctx["wait"] = {"completed": render(step["wait_template"])}
            elif "stop" in step:
                return ctx[step["response_variable"]]
            else:
                action = render(step["action"])
                data = render(step.get("data", {}))
                if action == "script.music_target":
                    ctx[step["response_variable"]] = self.run(
                        "music_target", **data
                    )
                    continue
                player = render(step.get("target", {}).get("entity_id"))
                self.services.append((action, player, data))
                if action == "music_assistant.search":
                    ctx[step["response_variable"]] = self.catalog
                if action == "music_assistant.play_media" and self.confirm:
                    self.states[player] = "playing"
                    self.attributes[player, "media_content_id"] = data[
                        "media_id"
                    ]
        raise AssertionError("Script must always return a result")


def test_umbrella():
    ha = Script()
    ha.catalog["tracks"] = [
        {**SONG, "version": "Radio Edit", "uri": "spotify://track/edit"},
        {**SONG, "uri": "library://track/1"},
        {**SONG, "artists": [{"name": "Cover"}]},
        SONG,
    ]
    assert ha.run(**PLAY)["status"] == "playing"
    assert ha.services == [
        (
            "music_assistant.search",
            None,
            {
                "config_entry_id": "ma",
                "name": "Umbrella",
                "artist": "Rihanna",
                "media_type": "track",
                "limit": 10,
            },
        ),
        (
            "music_assistant.play_media",
            LIVING,
            {
                "media_id": SONG["uri"],
                "media_type": "track",
                "enqueue": "replace",
            },
        ),
    ]


@pytest.mark.parametrize(
    "changes",
    [
        {"room": "Bad"},
        {"query": ""},
        {"operation": "turn_on"},
        {"media_type": "radio"},
        {"media_type": "playlist"},
        {"room": "media_player.tv"},
    ],
)
def test_bad_input(changes):
    ha = Script()
    assert ha.run(**(PLAY | changes))["status"] in ("invalid", "unavailable")
    assert not ha.services


@pytest.mark.parametrize(
    "bad",
    [
        {"uri": "https://invalid"},
        {"uri": "spotify://playlist/wrong"},
        {"uri": "other://track/wrong"},
        {"name": "Umbrella (Techno)"},
        {"artists": [{"name": "Someone else"}]},
    ],
)
def test_no_false_match(bad):
    ha = Script()
    ha.catalog["tracks"] = [SONG | bad]
    assert ha.run(**PLAY)["status"] == "not_found"
    assert len(ha.services) == 1


def test_ambiguous_search_and_queue():
    ha = Script()
    ha.catalog["tracks"].append(
        {**SONG, "artists": [{"name": "Another artist"}]}
    )
    assert ha.run(**(PLAY | {"artist": ""}))["status"] == "ambiguous"
    assert ha.run(**(PLAY | {"operation": "search"}))["status"] == "found"
    assert len(ha.services) == 2
    assert (
        ha.run(**(PLAY | {"operation": "queue", "room": "Küche"}))["status"]
        == "queued"
    )
    assert ha.services[-1][1] == KITCHEN
    assert ha.services[-1][2]["enqueue"] == "add"


@pytest.mark.parametrize("kind", ["playlist", "album", "artist"])
def test_collection_is_requested(kind):
    ha = Script()
    ha.catalog = {
        kind + "s": [{"name": "Example", "uri": f"spotify://{kind}/123"}]
    }
    assert (
        ha.run(operation="play", media_type=kind, query="Example")["status"]
        == "requested"
    )


def test_wrong_track_does_not_confirm_play():
    ha = Script()
    ha.confirm = False
    ha.states[LIVING] = "playing"
    ha.attributes[LIVING, "media_content_id"] = "spotify://track/wrong"
    assert ha.run(**PLAY)["status"] == "unconfirmed"


def test_control_and_transfer():
    ha = Script()
    assert ha.run("music_control", operation="current")["state"] == "idle"
    assert ha.run("music_control", operation="transfer")["status"] == "invalid"
    assert (
        ha.run("music_control", operation="media_player.turn_on")["status"]
        == "invalid"
    )
    assert not ha.services
    ha.run("music_control", operation="transfer", destination_room="Küche")
    assert ha.services == [
        (
            "music_assistant.transfer_queue",
            KITCHEN,
            {"source_player": LIVING, "auto_play": True},
        )
    ]
    ha.run("music_control", operation="pause", room="Küche")
    assert ha.services[-1] == ("media_player.media_pause", KITCHEN, {})
    ha.attributes[LIVING, "group_members"] = [LIVING, KITCHEN]
    assert ha.run(**PLAY)["status"] == "unavailable"
    ha.states[KITCHEN] = "unavailable"
    assert (
        ha.run("music_control", operation="resume", room="Küche")["status"]
        == "unavailable"
    )
    assert len(ha.services) == 2


def test_script_selectors_match_proxy_and_evaluation_cases():
    import json

    from services.llm_proxy.app.music import OPERATIONS, classify
    from training.eval.eval_assist_agent import check

    tools = []
    for name in ("music_play", "music_control"):
        qualified = f"script__{name}"
        fields = SCRIPTS[name]["fields"]
        options = fields["operation"]["selector"]["select"]["options"]
        assert set(options) == OPERATIONS[qualified]
        tools.append({"type": "function", "function": {"name": qualified}})

    cases = (
        Path(__file__).resolve().parents[2]
        / "training/eval/assist_agent_cases.de.json"
    )
    for case in json.loads(cases.read_text()):
        first = case["accept"][0]
        if first.get("tool") not in ("music_play", "music_control"):
            continue
        turn = classify(
            {
                "tools": tools,
                "messages": [{"role": "user", "content": case["utterance"]}],
            }
        )
        assert any(
            t["function"]["name"] == "script__" + first["tool"]
            for t in turn.tools
        )
        assert check(case, {"calls": [first]})
        assert not check(case, {"calls": [first, {"tool": "HassTurnOn"}]})
