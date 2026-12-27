"""Client-facing view of an upstream answer: plain text, no reasoning blocks.

Home Assistant's llama.cpp integration expects string content. When the
upstream returns reasoning as typed content blocks, the client receives
only the text blocks. The raw response stays in the capture, which is the
only place reasoning is kept for training.
"""

import copy


def _text(content: list) -> str:
    return "".join(
        block["text"]
        for block in content
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    )


def for_client(response: dict) -> dict:
    """Return the response unchanged unless a message has list content."""
    choices = response.get("choices")
    if not isinstance(choices, list) or not any(
        isinstance(choice, dict)
        and isinstance(choice.get("message"), dict)
        and isinstance(choice["message"].get("content"), list)
        for choice in choices
    ):
        return response
    result = copy.deepcopy(response)
    for choice in result["choices"]:
        message = choice.get("message")
        if not isinstance(message, dict) or not isinstance(
            message.get("content"), list
        ):
            continue
        text = _text(message["content"])
        has_calls = bool(message.get("tool_calls"))
        message["content"] = None if not text and has_calls else text
        message.pop("reasoning_content", None)
        message.pop("reasoning", None)
    return result
