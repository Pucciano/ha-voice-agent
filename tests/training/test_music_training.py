"""Regression tests for reviewed exports and assistant-only training."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from training.llm.prepare_dataset import export, read_corrections


def test_legacy_captures_need_review_and_valid_response(tmp_path):
    directory = tmp_path / "raw"
    directory.mkdir()
    raw = directory / "llm_capture_2026-01-01.jsonl"
    record = {
        "request": {"messages": [{"role": "user", "content": "Hallo"}]},
        "response": {
            "choices": [{"message": {"role": "assistant", "content": "Hallo!"}}]
        },
    }
    variants = [
        {},
        {"repair_retry_used": 1},
        {"response_status": 400},
        {"invalid_tool_calls": [{}]},
        {"routing": {"decision": "blocked"}},
        {},
    ]
    text = "".join(
        json.dumps(dict(record, request_id=str(i), **extra)) + "\n"
        for i, extra in enumerate(variants)
    )
    raw.write_text(text)
    output = tmp_path / "out.jsonl"
    assert export(directory, set("01234"), output) == 1
    assert raw.read_text() == text
    assert json.loads(output.read_text())["metadata"]["request_id"] == "0"
    with pytest.raises(ValueError):
        export(directory, {"0"}, raw)


def test_mask_prompt_preserve_tools_and_skip_long_steps():
    pytest.importorskip("datasets")
    pytest.importorskip("transformers")
    from training.llm.train_lora import _encode_step

    class Tokenizer:
        def apply_chat_template(
            self, messages, *, add_generation_prompt, tools, tokenize
        ):
            assert tools == [{"type": "function"}] and tokenize
            assert len(messages) == (1 if add_generation_prompt else 2)
            return (
                [10, 11, 12] if add_generation_prompt else [10, 11, 12, 13, 14]
            )

    example = {
        "messages": [{"role": "user"}, {"role": "assistant"}],
        "tools": [{"type": "function"}],
    }
    assert _encode_step(example, Tokenizer(), 5)["labels"] == [
        -100,
        -100,
        -100,
        13,
        14,
    ]
    assert _encode_step(example, Tokenizer(), 4) is None


def test_corrected_failed_step_replaces_only_the_label(tmp_path):
    directory = tmp_path / "raw"
    directory.mkdir()
    raw = directory / "bad.jsonl"
    record = {
        "request_id": "case1",
        "request": {
            "messages": [
                {
                    "role": "system",
                    "content": "Du bist AIVI, der Sprachassistent dieser Wohnung.",
                },
                {
                    "role": "user",
                    "content": "Spiele Umbrella von Rihanna auf Spotify.",
                },
            ]
        },
        "response": {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "Netflix",
                        "reasoning_content": "wrong",
                    }
                }
            ]
        },
        "repair_retry_used": 1,
        "routing": {"decision": "blocked"},
    }
    raw.write_text(json.dumps(record))
    correction = {
        "request_id": "case1",
        "tools": [
            {"type": "function", "function": {"name": "script__music_play"}}
        ],
        "assistant": {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "correct",
                    "type": "function",
                    "function": {
                        "name": "script__music_play",
                        "arguments": json.dumps(
                            {
                                "query": "Umbrella",
                                "artist": "Rihanna",
                                "operation": "play",
                                "media_type": "track",
                            }
                        ),
                    },
                }
            ],
        },
    }
    labels = tmp_path / "corrections.jsonl"
    labels.write_text(json.dumps(correction))
    out = tmp_path / "sft.jsonl"
    corrections = read_corrections(labels)
    assert (
        export(
            directory,
            set(),
            out,
            corrections=corrections,
            include_reasoning=True,
        )
        == 1
    )
    row = json.loads(out.read_text())
    assert (
        row["messages"][-1]["tool_calls"]
        == correction["assistant"]["tool_calls"]
    )
    assert row["metadata"]["label_source"] == "corrected"
    assert all(s not in out.read_text() for s in ["Netflix", "wrong", "AIVI"])
    assert json.loads(raw.read_text()) == record
    with pytest.raises(ValueError):
        export(directory, {"case1"}, out, corrections=corrections)
    with pytest.raises(ValueError):
        export(
            directory,
            set(),
            out,
            corrections={"case1": {**correction, "tools": []}},
        )
    assert json.loads(out.read_text()) == row


@pytest.mark.parametrize(
    "content",
    [
        {"content": "Antwort", "reasoning_content": "sample"},
        {
            "content": [
                {
                    "type": "thinking",
                    "thinking": [{"type": "text", "text": "sample"}],
                },
                {"type": "text", "text": "Antwort"},
            ]
        },
        {"content": "<think>sample</think>Antwort"},
    ],
)
def test_reviewed_reasoning_is_opt_in(tmp_path, content):
    directory = tmp_path / "raw"
    directory.mkdir()
    record = {
        "request_id": "one",
        "request": {"messages": [{"role": "user", "content": "Test"}]},
        "response": {
            "choices": [{"message": {"role": "assistant", **content}}]
        },
    }
    path = directory / "test.jsonl"
    path.write_text(json.dumps(record))
    out = tmp_path / "out.jsonl"
    assert export(directory, {"one"}, out) == 1
    assert "sample" not in out.read_text()
    assert export(directory, {"one"}, out, include_reasoning=True) == 1
    target = json.loads(out.read_text())["messages"][-1]
    assert target["content"] == "Antwort"
    assert target["reasoning_content"] == "sample"
    assert json.loads(path.read_text()) == record
