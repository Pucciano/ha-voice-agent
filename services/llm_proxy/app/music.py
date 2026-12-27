"""Limit German music requests to the exposed HA scripts for this turn."""

import json
import re
from dataclasses import dataclass

PLAY = "script__music_play"
CONTROL = "script__music_control"
OPERATIONS = {
    PLAY: {"play", "search", "queue"},
    CONTROL: {
        "pause",
        "resume",
        "stop",
        "next",
        "previous",
        "current",
        "transfer",
        "shuffle_on",
        "shuffle_off",
        "repeat_one",
        "repeat_off",
    },
}

_MUSIC = re.compile(
    r"\b(spotify|musik|music|playlist|album|lied|song|wiedergabe|"
    r"warteschlange|zufallswiedergabe|shuffle)\b",
    re.IGNORECASE,
)
# Text answers without a tool call have no side effect, but must not claim one.
_CLAIM = re.compile(
    r"\b(spiel\w*|läuft|laeuft|gestartet|gespielt|abgespielt|starte\w*|"
    r"pausiert|gestoppt|stoppe\w*|hinzugefügt|eingestellt|gesendet|"
    r"wiedergabe|warteschlange|übersprung\w*|zufallswiedergabe|lautstärke)\b",
    re.IGNORECASE,
)
_PLAY = re.compile(
    r"\b(spiele?|abspielen|spielst|leg[e]? .* auf)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Turn:
    tools: list[dict]
    history: list[dict]
    text: str


def classify(payload: dict) -> Turn | None:
    """Use only the last user turn. Older music must not lock out other tools."""
    messages = payload.get("messages")
    tools = payload.get("tools")
    if not isinstance(messages, list) or not isinstance(tools, list):
        return None
    for index in reversed(range(len(messages))):
        msg = messages[index]
        if isinstance(msg, dict) and msg.get("role") == "user":
            text = msg.get("content")
            break
    else:
        return None
    if not isinstance(text, str):
        return None
    available = [
        t
        for t in tools
        if isinstance(t, dict)
        and (t.get("function") or {}).get("name") in OPERATIONS
    ]
    # Keep existing device, timer and volume intents outside this route.
    explicit = re.search(r"\bspotify\b", text, re.IGNORECASE)
    if not explicit:
        if not available or re.search(
            r"\b(lauter|leiser|lautstärke|timer|netflix|fernseher|fernsehen|video)\b",
            text,
            re.IGNORECASE,
        ):
            return None
        if not (_MUSIC.search(text) or _PLAY.search(text)):
            return None
    if re.search(
        r"\b(spiele?|starte|abspielen|leg[e]?)\b", text, re.IGNORECASE
    ) and not re.search(
        r"\b(weiter|fort|wieder|erneut|nochmal|nächst\w*|vorherig\w*|zufällig)\b",
        text,
        re.IGNORECASE,
    ):
        available = [t for t in available if t["function"]["name"] == PLAY]
    history = [m for m in messages[index + 1 :] if isinstance(m, dict)]
    return Turn(available, history, text)


def _valid_call(call: dict, turn: Turn) -> bool:
    function = call.get("function")
    if (
        not isinstance(function, dict)
        or not call.get("id")
        or call.get("type") != "function"
    ):
        return False
    name = function.get("name")
    if name not in [t["function"]["name"] for t in turn.tools]:
        return False
    try:
        args = json.loads(function.get("arguments"))
    except (TypeError, ValueError):
        return False
    if not isinstance(args, dict) or not all(
        isinstance(v, str) for v in args.values()
    ):
        return False
    op = args.get("operation")
    if op not in OPERATIONS[name]:
        return False
    if op not in ("search", "current") and re.search(
        r"\b(nicht|kein[e]?|keinen|nichts|niemals)\b", turn.text, re.IGNORECASE
    ):
        return False
    if name == CONTROL:
        return args.keys() <= {"operation", "room", "destination_room"} and (
            "destination_room" in args
        ) == (op == "transfer")
    return (
        args.keys() <= {"operation", "room", "query", "media_type", "artist"}
        and bool(args.get("query", "").strip())
        and args.get("media_type") in {"track", "artist", "album", "playlist"}
    )


def _result(turn: Turn) -> dict:
    """Only trust a result linked to a single music call in this user turn."""
    if len(turn.history) != 2:
        return {}
    assistant, tool = turn.history
    calls = assistant.get("tool_calls") or []
    if (
        assistant.get("role") != "assistant"
        or tool.get("role") != "tool"
        or len(calls) != 1
        or not tool.get("tool_call_id")
        or not isinstance(calls[0], dict)
        or calls[0].get("id") != tool["tool_call_id"]
        or not _valid_call(calls[0], turn)
    ):
        return {}
    try:
        body = json.loads(tool.get("content"))
    except (TypeError, ValueError):
        return {}
    if not isinstance(body, dict) or body.get("error"):
        return {}
    data = body.get("data", body)
    if isinstance(data, dict):
        result = data.get("result", data)
        if isinstance(result, dict):
            args = json.loads(calls[0]["function"]["arguments"])
            expected = {
                "search": "found",
                "queue": "queued",
                "current": "current",
                "play": "playing"
                if args.get("media_type") == "track"
                else "requested",
            }.get(args["operation"], "requested")
            if (
                result.get("status")
                in ("playing", "queued", "requested", "found", "current")
                and result["status"] != expected
            ):
                return {}
            return result
    return {}


def guard(turn: Turn, response: dict) -> tuple[dict, str]:
    """Fail closed on side effects and on unsupported success claims."""
    choices = response.get("choices") or []
    message = (choices[0].get("message") or {}) if len(choices) == 1 else {}
    calls = message.get("tool_calls") or []
    answer = "Ich konnte den Musikwunsch nicht sicher ausführen."
    reason = "blocked"
    if turn.history:
        result = _result(turn)
        status = result.get("status")
        if (
            status in ("playing", "found", "current")
            and not calls
            and message.get("content")
        ):
            return response, "verified"
        answer = {
            "not_found": "Ich habe auf Spotify keinen passenden Treffer gefunden.",
            "ambiguous": "Es gibt mehrere Treffer. Bitte nenne den Titel und den Interpreten.",
            "unavailable": "Der Musikplayer ist gerade nicht verfügbar.",
            "queued": "Ich habe die Musik zur Warteschlange hinzugefügt.",
            "requested": "Ich habe den Auftrag an Music Assistant gesendet.",
            "unconfirmed": "Ich konnte den Start der Wiedergabe nicht bestätigen.",
        }.get(status, answer)
        if status in ("queued", "requested") and not calls:
            reason = "acknowledged"
    elif (
        not message.get("content")
        and len(calls) == 1
        and isinstance(calls[0], dict)
        and _valid_call(calls[0], turn)
    ):
        return response, "call"
    elif (
        not calls
        and isinstance(message.get("content"), str)
        and message["content"].strip()
        and turn.tools
        and not _CLAIM.search(message["content"])
    ):
        return response, "text"
    elif not turn.tools:
        answer = "Die Musiksteuerung ist gerade nicht verfügbar."
    return {
        **response,
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": answer},
            }
        ],
    }, reason
