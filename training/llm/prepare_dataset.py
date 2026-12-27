"""Export reviewed assistant steps from the Jetson's immutable JSONL captures."""

import argparse
import copy
import json
import tempfile
from collections.abc import Iterator
from pathlib import Path


def _records(directory: Path) -> Iterator[dict]:
    for path in sorted(directory.rglob("*.jsonl")):
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict):
                    yield record


def _assistant_target(message: dict, include_reasoning: bool) -> dict:
    """Project reviewed text blocks into Qwen's format. Keep raw captures intact."""
    result = {
        "role": message.get("role"),
        "tool_calls": message.get("tool_calls") or [],
    }
    content = message.get("content") or ""
    reasoning = (
        message.get("reasoning_content") or message.get("reasoning") or ""
    )
    if isinstance(content, list):
        text = []
        thinking = []
        for part in content:
            if part.get("type") == "text":
                text.append(part["text"])
            elif part.get("type") == "thinking":
                for block in part.get("thinking", []):
                    if isinstance(block, dict) and block.get("type") == "text":
                        thinking.append(block["text"])
            else:
                raise ValueError(
                    "Unsupported assistant content block. Review manually."
                )
        content = "".join(text)
        reasoning = reasoning or "".join(thinking)
    if not isinstance(content, str):
        raise ValueError(
            "Assistant content must be text or supported content blocks"
        )
    if content.lstrip().startswith("<think>"):
        before, sep, after = content.partition("</think>")
        if not sep:
            raise ValueError("Incomplete thinking block")
        reasoning = reasoning or before.lstrip()[len("<think>") :].strip()
        content = after.lstrip()
    result["content"] = content
    if include_reasoning and isinstance(reasoning, str) and reasoning:
        result["reasoning_content"] = reasoning
    return result


def _training_record(
    record: dict,
    correction: dict | None = None,
    include_reasoning: bool = False,
) -> dict | None:
    route = record.get("routing", {})
    if correction is None and (
        record.get("response_status", 200) != 200
        or record.get("invalid_tool_calls")
        or record.get("repair_retry_used")
        or route.get("decision") == "blocked"
    ):
        return None

    attempts = record.get("upstream_attempts") or []
    request = (
        attempts[0]["request"] if attempts else record.get("request") or {}
    )
    messages = copy.deepcopy(request.get("messages"))
    if not messages:
        return None
    tools = request.get("tools") or []
    if not attempts and "tool_names" in route:
        tools = [
            t for t in tools if t["function"]["name"] in route["tool_names"]
        ]
    if correction is not None:
        # A replacement is an independent human label. Never pair a
        # corrected call with the original error's result or reasoning.
        target = correction["assistant"]
        tools = correction.get("tools", tools)
    else:
        choices = (record.get("response") or {}).get("choices") or []
        if len(choices) != 1:
            return None
        target = choices[0].get("message") or {}
    target = _assistant_target(target, include_reasoning)
    calls = target["tool_calls"]
    if target["role"] != "assistant" or not (target["content"] or calls):
        return None
    if not isinstance(tools, list) or not isinstance(calls, list):
        return None
    names = {
        t["function"]["name"]
        for t in tools
        if isinstance(t, dict)
        and isinstance(t.get("function"), dict)
        and isinstance(t["function"].get("name"), str)
    }
    if len(names) != len(tools):
        return None
    for call in calls:
        if not isinstance(call, dict) or not isinstance(
            call.get("function"), dict
        ):
            return None
        function = call["function"]
        if function.get("name") not in names or not call.get("id"):
            return None
        try:
            if not isinstance(json.loads(function.get("arguments")), dict):
                return None
        except (ValueError, TypeError):
            return None

    # Reproduce history name repairs without modifying the source files.
    for message in messages:
        if message.get("role") == "system" and isinstance(
            message.get("content"), str
        ):
            message["content"] = message["content"].replace(
                "Du bist AIVI, der Sprachassistent dieser Wohnung.",
                "Du bist der Sprachassistent dieser Wohnung.",
            )
        elif message.get("role") == "assistant":
            projected = _assistant_target(message, include_reasoning)
            message.pop("reasoning", None)
            message.pop("reasoning_content", None)
            message.update(projected)

    for fix in [] if attempts else record.get("fixed_tool_names", []):
        if fix["source"] != "history":
            continue
        for message in messages:
            for call in message.get("tool_calls") or []:
                if call.get("id") == fix["tool_call_id"]:
                    call["function"]["name"] = fix["to"]
            if (
                message.get("tool_call_id") == fix["tool_call_id"]
                and "name" in message
            ):
                message["name"] = fix["to"]

    return {
        "tools": tools,
        "messages": [*messages, target],
        "metadata": {
            "request_id": record["request_id"],
            "label_source": "corrected"
            if correction is not None
            else "approved",
            "latency_ms": record.get("latency_ms"),
            "route": route.get("route"),
            "model": record.get("upstream_model"),
        },
    }


def _call_key(record: dict, call: dict) -> tuple:
    # IDs may repeat across provider sessions. Match the user turn and arguments too.
    request = record["request"]
    text = next(
        (
            m.get("content")
            for m in reversed(request["messages"])
            if m.get("role") == "user"
        ),
        None,
    )
    function = call["function"]
    args = json.loads(function["arguments"])
    return (
        request.get("user"),
        json.dumps(text, ensure_ascii=False),
        call["id"],
        function["name"],
        json.dumps(args, sort_keys=True),
    )


def _confirmed_calls(record: dict) -> set[tuple]:
    """The following HA request carries the result of the previous call."""
    route = record.get("routing") or {}
    if route.get("route") != "music" or route.get("decision") not in (
        "verified",
        "acknowledged",
    ):
        return set()
    messages = record["request"]["messages"]
    call = messages[-2]["tool_calls"][0]
    if messages[-1].get("tool_call_id") != call["id"]:
        return set()
    return {_call_key(record, call)}


def read_corrections(path: Path) -> dict[str, dict]:
    labels = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        key = row["request_id"]
        if (
            not isinstance(key, str)
            or not key
            or key in labels
            or not isinstance(row.get("assistant"), dict)
        ):
            raise ValueError("Expected one replacement per unique request_id")
        labels[key] = row
    return labels


def export(
    directory: Path,
    approved: set[str],
    output: Path,
    *,
    corrections: dict[str, dict] | None = None,
    include_reasoning: bool = False,
) -> int:
    corrections = corrections or {}
    if approved.intersection(corrections):
        raise ValueError("Choose either approval or correction per request_id")
    if not directory.is_dir():
        raise FileNotFoundError(directory)
    if output.resolve().is_relative_to(directory.resolve()):
        raise ValueError("Keep the export outside the raw capture directory.")
    confirmed = set()
    for record in _records(directory):
        confirmed.update(_confirmed_calls(record))
    count = 0
    seen = set()
    output.parent.mkdir(parents=True, exist_ok=True)
    pending = set(corrections)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        path = Path(temp, "dataset.jsonl")
        with path.open("w", encoding="utf-8") as handle:
            for record in _records(directory):
                request_id = record.get("request_id")
                correction = corrections.get(request_id)
                if (
                    request_id not in approved and correction is None
                ) or request_id in seen:
                    continue
                example = _training_record(
                    record, correction, include_reasoning
                )
                if example is None:
                    if correction is not None:
                        raise ValueError(f"Invalid correction for {request_id}")
                    continue
                calls = example["messages"][-1]["tool_calls"]
                if (
                    correction is None
                    and example["metadata"]["route"] == "music"
                    and any(
                        _call_key(record, call) not in confirmed
                        for call in calls
                    )
                ):
                    continue
                handle.write(json.dumps(example, ensure_ascii=False) + "\n")
                seen.add(request_id)
                pending.discard(request_id)
                count += 1
        if pending:
            raise ValueError(
                f"Corrections without a source request: {len(pending)}"
            )
        path.replace(output)
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--approved-ids",
        type=Path,
        help="One reviewed request_id per line",
    )
    parser.add_argument(
        "--corrections", type=Path, help="Reviewed replacements (JSONL)"
    )
    parser.add_argument(
        "--include-reasoning",
        action="store_true",
        help="Include reviewed provider reasoning in Qwen labels",
    )
    args = parser.parse_args()
    approved = (
        set(args.approved_ids.read_text(encoding="utf-8").split())
        if args.approved_ids
        else set()
    )
    corrections = read_corrections(args.corrections) if args.corrections else {}
    if args.output.resolve() in [
        p.resolve() for p in (args.corrections, args.approved_ids) if p
    ]:
        parser.error("Keep review files separate from the dataset")
    if not approved and not corrections:
        parser.error("No reviewed request IDs")
    count = export(
        args.input_dir,
        approved,
        args.output,
        corrections=corrections,
        include_reasoning=args.include_reasoning,
    )
    print(
        f"Wrote {count} of {len(approved) + len(corrections)} reviewed steps to {args.output}"
    )


if __name__ == "__main__":
    main()
