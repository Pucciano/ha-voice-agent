"""Home Assistant gets text; the raw capture keeps the reasoning blocks."""

import json

import httpx

from helpers import ASSIST_TOOLS, FakeUpstream, auth, chat_request, completion, proxy, tool_call
from app.reasoning import for_client


def _listed(message_content, tool_calls=None):
    response = completion("x")
    message = response["choices"][0]["message"]
    message["content"] = message_content
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return response


THINK = {"type": "thinking", "thinking": [{"type": "text", "text": "Denkweg"}]}


def test_text_blocks_become_a_string_and_reasoning_is_dropped():
    response = _listed([THINK, {"type": "text", "text": "Antwort"}])
    result = for_client(response)
    message = result["choices"][0]["message"]
    assert message["content"] == "Antwort"
    assert "Denkweg" not in json.dumps(result)
    assert response["choices"][0]["message"]["content"][0] == THINK  # input untouched


def test_tool_call_with_reasoning_only_has_no_content():
    call = tool_call("{}", "intent__HassTurnOn")
    result = for_client(_listed([THINK], tool_calls=[call]))
    message = result["choices"][0]["message"]
    assert message["content"] is None
    assert message["tool_calls"] == [call]


def test_string_content_is_returned_unchanged():
    response = completion("Hallo")
    assert for_client(response) is response


def test_proxy_serves_text_and_captures_raw(tmp_path):
    upstream_answer = _listed([THINK, {"type": "text", "text": "Antwort"}])
    with proxy(
        upstream=FakeUpstream(httpx.Response(200, json=upstream_answer)),
        LLM_PROXY_ENABLE_CAPTURE="true",
        LLM_PROXY_CAPTURE_DIR=str(tmp_path),
        LLM_PROXY_LOG_DIR=str(tmp_path),
    ) as (client, _):
        served = client.post(
            "/v1/chat/completions",
            headers=auth(),
            json=chat_request(tools=ASSIST_TOOLS),
        ).json()
    assert served["choices"][0]["message"]["content"] == "Antwort"
    record = json.loads(next(tmp_path.glob("*.jsonl")).read_text())
    raw = record["upstream_attempts"][0]["response"]
    assert raw["choices"][0]["message"]["content"][0] == THINK
