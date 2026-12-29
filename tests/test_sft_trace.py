import unittest

from checks.sft_trace import check


SYS = {"role": "system", "content": "Policy."}
ASSISTANT = {"role": "assistant", "content": "Hi."}
USER = {"role": "user", "content": "Help."}
RESULT = {"role": "tool", "content": "OK"}
DIRECT = {"name": "look_up", "arguments": {}}
NESTED = {"type": "function", "id": "id1", "function": {"name": "toggle", "arguments": "{}"}}


def history(*messages):
    return check({"messages": [SYS, ASSISTANT, USER, *messages]})


def call(*items, role="assistant"):
    return {"role": role, "tool_calls": list(items)}


class TestTrace(unittest.TestCase):
    def test_valid_formats(self):
        self.assertEqual(history(), [])
        self.assertEqual(history(call(DIRECT), dict(RESULT, name="look_up")), [])
        self.assertEqual(history(call(NESTED), dict(RESULT, tool_call_id="id1")), [])
        self.assertEqual(history(ASSISTANT, call(NESTED, role="user"), RESULT, USER), [])

    def test_position_only(self):
        self.assertEqual(history(call(DIRECT, DIRECT), RESULT, RESULT), ["W_TRACE_POSITIONAL"])
        self.assertEqual(history(call(DIRECT, NESTED), dict(RESULT, name="look_up"),
                                 dict(RESULT, name="toggle")), [])

    def test_context(self):
        for messages in (None, [], [USER], [SYS, ASSISTANT], [dict(SYS, content=" ") , USER]):
            self.assertEqual(check({"messages": messages}), ["E_TRACE_CONTEXT"])
        for invalid in (None, SYS, {"role": "other"}, dict(ASSISTANT, content=" ")):
            self.assertEqual(history(invalid), ["E_TRACE_MESSAGE"])

    def test_sequence(self):
        self.assertEqual(history(USER), ["E_TRACE_ORDER"])
        self.assertEqual(history(ASSISTANT), ["E_TRACE_ORDER"])
        self.assertEqual(history(ASSISTANT, call(NESTED, role="user"), RESULT), ["E_TRACE_ORDER"])

    def test_bad_call(self):
        for bad in (call(None), call(NESTED, NESTED), call(dict(DIRECT, arguments="[]")),
                    call(dict(DIRECT, arguments="{")), dict(ASSISTANT, tool_calls={})):
            self.assertEqual(history(bad), ["E_TRACE_CALL"])

    def test_pairing(self):
        for tail in ((RESULT,), (call(DIRECT),), (call(DIRECT, DIRECT), RESULT),
                     (call(DIRECT), USER), (call(DIRECT), dict(RESULT, name="other")),
                     (call(NESTED), dict(RESULT, tool_call_id="id2"))):
            self.assertEqual(history(*tail), ["E_TRACE_PAIR"])
