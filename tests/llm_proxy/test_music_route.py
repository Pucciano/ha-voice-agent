"""Simulate Assist, provider and capture through the real proxy endpoint."""

import json
import sys

import httpx
import pytest
from helpers import (
    ASSIST_TOOLS,
    REPO,
    FakeUpstream,
    assist_tool,
    auth,
    chat_request,
    completion,
    proxy,
    tool_call,
)

sys.path.insert(0, str(REPO))
from training.llm.prepare_dataset import export

PLAY = "script__music_play"
CONTROL = "script__music_control"
TOOLS = [*ASSIST_TOOLS, assist_tool(PLAY), assist_tool(CONTROL)]
REQUEST = "Spiele Umbrella von Rihanna auf Spotify"
ARGS = {
    "operation": "play",
    "media_type": "track",
    "query": "Umbrella",
    "artist": "Rihanna",
}
CALL = tool_call(json.dumps(ARGS), PLAY)


def ask(text=REQUEST, tools=TOOLS):
    return chat_request(
        messages=[{"role": "user", "content": text}], tools=tools
    )


def send(client, request):
    response = client.post("/v1/chat/completions", headers=auth(), json=request)
    assert response.status_code == 200
    return response.json()["choices"][0]["message"]


def fake(*answers):
    return FakeUpstream(*(httpx.Response(200, json=a) for a in answers))


@pytest.mark.parametrize(
    "calls",
    [
        [tool_call("{}", name)]
        for name in [
            "intent__HassTurnOn",
            "script__tv_launch_app",
            "media_player__HassSetVolume",
            "media_player__HassMediaUnpause",
            "HassTurnOff",
        ]
    ]
    + [
        [CALL, tool_call("{}")],
        [CALL, CALL],
        [tool_call('{"operation":"resume"}', CONTROL)],
        [tool_call(json.dumps({**ARGS, "player": "media_player.tv"}), PLAY)],
        [tool_call("[]", PLAY)],
        [tool_call('{"operation":"play"}', PLAY)],
        [],
    ],
)
def test_prevent_unrelated_actions_and_false_success(calls):
    with proxy(
        upstream=fake(completion(None if calls else "Läuft.", calls))
    ) as (client, up):
        msg = send(client, ask("Starte Merry Christmas Music auf Spotify."))
        assert up.bodies()[0]["tools"] == [assist_tool(PLAY)]
    assert not msg.get("tool_calls")
    assert "nicht sicher" in msg["content"]


def test_previously_disabled_tools_and_non_music_turn():
    with proxy(upstream=fake(completion(None, [CALL]))) as (client, up):
        assert not send(client, ask(tools=ASSIST_TOOLS)).get("tool_calls")
        assert "tools" not in up.bodies()[0]
    with proxy() as (client, up):
        payload = ask()
        payload["messages"].append(
            {"role": "user", "content": "Schalte das Licht ein"}
        )
        send(client, payload)
        assert up.bodies()[0]["tools"] == TOOLS


def followup(status, call=CALL, call_id=None):
    req = ask()
    req["messages"] += [
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {
            "role": "tool",
            "tool_call_id": call_id or call["id"],
            "content": json.dumps(
                {"data": {"result": {"status": status}}, "error": False}
            ),
        },
    ]
    return req


@pytest.mark.parametrize(
    "status",
    [
        "unconfirmed",
        "unavailable",
        "not_found",
        "ambiguous",
        "invalid",
        "requested",
    ],
)
def test_failed_or_unconfirmed_playback(status):
    with proxy(upstream=fake(completion("Umbrella läuft."))) as (client, _):
        assert "läuft" not in send(client, followup(status))["content"]
        assert (
            "läuft"
            not in send(client, followup("playing", call_id="other"))["content"]
        )


def test_followup_cannot_switch_anything():
    with proxy(upstream=fake(completion(None, [CALL]))) as (client, _):
        assert not send(client, followup("playing")).get("tool_calls")


def test_capture_and_review(tmp_path):
    directory = tmp_path / "raw"
    output = tmp_path / "sft.jsonl"
    wrong = completion(None, [tool_call("{}", "intent__HassTurnOn")])
    upstream = fake(
        completion(None, [CALL]), completion("Umbrella läuft."), wrong
    )
    with proxy(
        upstream=upstream,
        LLM_PROXY_ENABLE_CAPTURE="true",
        LLM_PROXY_CAPTURE_DIR=str(directory),
        LLM_PROXY_LOG_DIR=str(tmp_path),
    ) as (client, _):
        assert send(client, ask())["tool_calls"] == [CALL]
        assert export(directory, set(), output) == 0
        path = next(directory.glob("*.jsonl"))
        first = json.loads(path.read_text())
        assert export(directory, {first["request_id"]}, output) == 0
        send(client, followup("playing"))
        send(client, ask())
    raw = [json.loads(line) for line in path.read_text().splitlines()]
    assert raw[0]["request"]["tools"] == TOOLS
    assert raw[2]["routing"]["model_response"] == wrong
    assert not raw[2]["response"]["choices"][0]["message"].get("tool_calls")
    assert export(directory, {x["request_id"] for x in raw}, output) == 2
    a, b = [json.loads(line) for line in output.read_text().splitlines()]
    assert a["tools"] == b["tools"] == [assist_tool(PLAY)]
    assert a["messages"][-1]["tool_calls"] == [CALL]
    assert b["messages"][-2]["tool_call_id"] == CALL["id"]
    assert b["messages"][-1]["content"] == "Umbrella läuft."


def test_negation_cannot_start_music():
    with proxy(upstream=fake(completion(None, [CALL]))) as (client, _):
        assert not send(client, ask("Spiele keine Musik auf Spotify.")).get(
            "tool_calls"
        )


def test_wrong_operation_result_is_not_playback():
    with proxy(upstream=fake(completion("Umbrella läuft."))) as (client, _):
        assert "läuft" not in send(client, followup("found"))["content"]


def test_reused_id_from_another_turn_does_not_confirm_a_call(tmp_path):
    directory = tmp_path / "raw"
    with proxy(
        upstream=fake(completion(None, [CALL]), completion("Läuft.")),
        LLM_PROXY_ENABLE_CAPTURE="true",
        LLM_PROXY_CAPTURE_DIR=str(directory),
        LLM_PROXY_LOG_DIR=str(tmp_path),
    ) as (client, _):
        send(client, ask())
        other = followup("playing")
        other["user"] = "unrelated"
        send(client, other)
    path = next(directory.glob("*.jsonl"))
    first = json.loads(path.read_text().splitlines()[0])
    assert export(directory, {first["request_id"]}, tmp_path / "out.jsonl") == 0


def test_plain_text_without_claim_passes_through():
    with proxy(
        upstream=fake(completion("Ich habe den Namen nicht verstanden."))
    ) as (client, _):
        msg = send(client, ask("Spiele Musik von Xqzvbnmwrt auf Spotify."))
    assert msg["content"] == "Ich habe den Namen nicht verstanden."
    assert not msg.get("tool_calls")


def test_text_claiming_playback_is_still_blocked():
    with proxy(upstream=fake(completion("Ich spiele es jetzt."))) as (
        client,
        _,
    ):
        msg = send(client, ask("Spiele Musik von Xqzvbnmwrt auf Spotify."))
    assert "nicht sicher" in msg["content"]
