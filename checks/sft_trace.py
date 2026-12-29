"""Validate the historical messages of an AReaL SFT turn, excluding its answer.

E_TRACE_CONTEXT   Missing/empty message list, initial policy or user turn.
E_TRACE_MESSAGE   Bad role/content, extra system message or empty non-call.
E_TRACE_ORDER     Speaker order invalid, including who should speak next.
E_TRACE_CALL      Bad call object, arguments, list or duplicate call identifier.
E_TRACE_PAIR      Unexpected, missing or mismatched tool result.
W_TRACE_POSITIONAL  Two or more results in a batch depend on their order
                    (missing identifiers and names absent or repeated).

Both participants can call tools in the dual-control telecom simulation.
A call is followed by contiguous results, then control returns to its caller.
The stored format also permits an assistant greeting before the first user.
Ratings concern trace integrity. Call semantics and policy have separate checks.
"""

import json
from collections import Counter


def _text(value):
    return isinstance(value, str) and not value.isspace() and bool(value)


def _call(call, seen):
    if not isinstance(call, dict) or call.get("type", "function") != "function":
        return None
    function = call.get("function", call)
    if not isinstance(function, dict) or not _text(function.get("name")):
        return None
    args = function.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (ValueError, RecursionError):
            return None
    if not isinstance(args, dict):
        return None
    identifier = call.get("id")
    if identifier is not None:
        if not _text(identifier) or identifier in seen:
            return None
        seen.add(identifier)
    return function["name"], identifier


def check(row: dict) -> list[str]:
    """Check the history in a single forward pass, stopping on malformed input."""
    messages = row.get("messages") if isinstance(row, dict) else None
    if not isinstance(messages, list) or not messages:
        return ["E_TRACE_CONTEXT"]
    system = messages[0]
    if (not isinstance(system, dict) or system.get("role") != "system"
            or not _text(system.get("content")) or system.get("tool_calls")):
        return ["E_TRACE_CONTEXT"]

    seen_ids = set()
    has_user = positional = False
    expected = None
    index = 1
    while index < len(messages):
        message = messages[index]
        index += 1
        if not isinstance(message, dict):
            return ["E_TRACE_MESSAGE"]
        role = message.get("role")
        if role == "tool":
            return ["E_TRACE_PAIR"]
        if role not in ("user", "assistant"):
            return ["E_TRACE_MESSAGE"]
        if expected and role != expected:
            return ["E_TRACE_ORDER"]
        has_user |= role == "user"
        calls = message.get("tool_calls")
        if calls is not None and not isinstance(calls, list):
            return ["E_TRACE_CALL"]
        content = message.get("content")
        if content is not None and not isinstance(content, str):
            return ["E_TRACE_MESSAGE"]
        if not calls:
            if not _text(content):
                return ["E_TRACE_MESSAGE"]
            expected = "assistant" if role == "user" else "user"
            continue

        expected = role
        batch = [_call(c, seen_ids) for c in calls]
        if None in batch:
            return ["E_TRACE_CALL"]
        names = Counter(name for name, _ in batch) if len(batch) > 1 else None
        for name, identifier in batch:
            if index >= len(messages):
                return ["E_TRACE_PAIR"]
            result = messages[index]
            index += 1
            if (not isinstance(result, dict) or result.get("role") != "tool"
                    or result.get("tool_calls") or not _text(result.get("content"))):
                return ["E_TRACE_PAIR"]
            if "name" in result and result["name"] != name:
                return ["E_TRACE_PAIR"]
            if "tool_call_id" in result:
                if identifier is None or result["tool_call_id"] != identifier:
                    return ["E_TRACE_PAIR"]
            elif names and ("name" not in result or names[name] > 1):
                positional = True

    if not has_user:
        return ["E_TRACE_CONTEXT"]
    if expected != "assistant":
        return ["E_TRACE_ORDER"]
    return ["W_TRACE_POSITIONAL"] if positional else []


CODES = {
    "E_TRACE_CONTEXT": "초기 정책 또는 사용자 발화가 빠졌거나 대화가 비어 있음",
    "E_TRACE_MESSAGE": "대화 메시지 역할·내용·시스템 위치가 잘못됨",
    "E_TRACE_ORDER": "화자 전환이나 다음 응답자 순서가 잘못됨",
    "E_TRACE_CALL": "이력의 도구 형식·인자·호출 ID 오류",
    "E_TRACE_PAIR": "도구 호출과 결과를 대응시킬 수 없음",
    "W_TRACE_POSITIONAL": "병렬 호출의 일부 결과에 식별자가 없어 원본 순서 보존 필요",
}
