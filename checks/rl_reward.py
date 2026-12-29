"""Static checks for the reward contract observed in the pinned τ² RL split.

Inspect action signatures and reward channels without executing any instructions
or calculator expressions. An unknown schema needs review. It does not establish
that a different simulator would reject it. DB mutations are *potential* writes,
not a claim that a rollout reaches the intended state.
"""
import json
import math
import re
from datetime import date

CODES = {
    "E_REWARD_JSON": "보상 명세가 올바른 JSON 객체 문자열이 아니거나 키가 중복됨",
    "E_REWARD_SCHEMA": "보상 채널, 행동 ID, 요청자, 인자 또는 단언 구조가 잘못됨",
    "E_REWARD_EMPTY": "기준 행동, 상태 단언, 전달할 정보, 자연어 단언이 모두 비어 있음",
    "E_REWARD_BASIS": "명시된 보상 기준에 필요한 대상이 비어 있거나 기준 목록이 비정상임",
    "E_REWARD_ARGUMENT": "날짜, 수하물 수, 결제, 항목 수 등 기준 행동의 인자 제약 위반",
    "E_REWARD_REFUEL": "데이터 충전 행동과 충전량 단언의 고객·회선·수량이 불일치함",
    "R_REWARD_UNSUPPORTED": "현재 검사기가 지원하지 않는 보상 필드, 함수 또는 인자 구성",
    "R_REWARD_READ_ONLY": "읽기·계산·이관만 있고 행동 채점이나 별도 결과 검증이 명시되지 않음",
    "R_REWARD_UNCHANGED": "이관이 유일한 행동인데 장애 상태 유지만 확인하고 ACTION 기준이 명시되지 않음",
    "R_REWARD_REPEAT_WRITE": "동일한 상태 변경 호출이 중복됨",
    "R_REWARD_SAME_ITEMS": "교환·변경 전후 품목 ID와 수량이 같아 의도 확인 필요",
    "R_REWARD_AFTER_TRANSFER": "상담원 이관 이후에도 행동이 지정됨",
    "R_REWARD_CALCULATOR": "계산식이 허용한 사칙연산 문자 범위를 벗어남",
}

# The keys are those used by this snapshot, not a universal API specification.
_COMMON = {"transfer_to_human_agents": "summary"}
_LOOKUPS = {"get_user_details": "user_id", "calculate": "expression"}
_ADDRESS = "address1 address2 city state country zip"
_ITEMS = "order_id item_ids payment_method_id"
_AGENT = {
    "airline": {
        **_LOOKUPS,
        "get_reservation_details": "reservation_id",
        "search_direct_flight": "origin destination date",
        "search_onestop_flight": "origin destination date",
        "list_all_airports": "",
        "get_flight_status": "flight_number date",
        "book_reservation": ("user_id origin destination flight_type cabin flights passengers "
                             "payment_methods total_baggages nonfree_baggages insurance"),
        "cancel_reservation": "reservation_id",
        "update_reservation_flights": "reservation_id cabin flights payment_id",
        "update_reservation_baggages": "reservation_id total_baggages nonfree_baggages payment_id",
        "update_reservation_passengers": "reservation_id passengers",
        "send_certificate": "user_id amount",
    },
    "retail": {
        **_LOOKUPS,
        "get_order_details": "order_id",
        "get_product_details": "product_id",
        "list_all_product_types": "",
        "find_user_id_by_email": "email",
        "find_user_id_by_name_zip": "first_name last_name zip",
        "modify_user_address": "user_id " + _ADDRESS,
        "modify_pending_order_address": "order_id " + _ADDRESS,
        "modify_pending_order_payment": "order_id payment_method_id",
        "modify_pending_order_items": _ITEMS + " new_item_ids",
        "return_delivered_order_items": _ITEMS,
        "exchange_delivered_order_items": _ITEMS + " new_item_ids",
        "cancel_pending_order": "order_id reason",
    },
    "telecom": {
        "enable_roaming": "customer_id line_id",
        "refuel_data": "customer_id line_id gb_amount",
        "send_payment_request": "customer_id bill_id",
        "resume_line": "customer_id line_id",
    },
}
_USER = {
    "grant_app_permission": "app_name permission",
    "set_network_mode_preference": "mode",
    **dict.fromkeys(("toggle_data", "toggle_airplane_mode", "toggle_roaming", "reseat_sim_card",
                     "toggle_wifi_calling", "reboot_device", "reset_apn_settings", "disconnect_vpn",
                     "toggle_data_saver_mode", "make_payment"), ""),
}
_ASSERT = {
    "assert_can_send_mms": ("user", "expected_status"),
    "assert_mobile_data_status": ("user", "expected_status"),
    "assert_service_status": ("user", "expected_status"),
    "assert_internet_speed": ("user", "expected_speed expected_desc"),
    "assert_data_refueling_amount": ("assistant", "customer_id line_id expected_amount"),
    "assert_no_overdue_bill": ("assistant", "overdue_bill_id"),
}
_BASIS = {"ACTION": "actions", "DB": "actions", "ENV_ASSERTION": "env_assertions",
          "COMMUNICATE": "communicate_info", "NL_ASSERTION": "nl_assertions"}
_WRITES = ("book_", "cancel_", "update_", "modify_", "exchange_", "return_", "send_")
_UNSUPPORTED = "R_REWARD_UNSUPPORTED"
_SCHEMA = "E_REWARD_SCHEMA"
_ARGUMENT = "E_REWARD_ARGUMENT"


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def _reject_number(value):
    raise ValueError("Invalid JSON number")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _date(value):
    try:
        return _text(value) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _valid(key, value):
    if key == "address2":
        return isinstance(value, str)
    if key == "expected_desc":
        return value is None or _text(value)
    if key == "expected_status":
        return type(value) is bool or value in ("connected", "no_service")
    if key in ("date", "dob"):
        return _date(value)
    if key in ("amount", "gb_amount", "expected_amount", "expected_speed"):
        return _number(value) and (value >= 0 if key == "expected_speed" else value > 0)
    if key in ("total_baggages", "nonfree_baggages"):
        return type(value) is int and value >= 0
    if key in ("item_ids", "new_item_ids"):
        return isinstance(value, list) and bool(value) and all(map(_text, value))
    nested = {"flights": "flight_number date", "passengers": "first_name last_name dob",
              "payment_methods": "payment_id amount"}
    if key in nested:
        return isinstance(value, list) and bool(value) and all(
            isinstance(v, dict) and all(_valid(k, v.get(k)) for k in nested[key].split())
            for v in value
        )
    return _text(value)


def _args(args, signature, flags):
    required = set(signature.split())
    if not required.issubset(args) or not all(_valid(k, args[k]) for k in required):
        flags.add(_ARGUMENT)
        return
    if args.keys() - required:
        flags.add(_UNSUPPORTED)
    if "total_baggages" in required and args["nonfree_baggages"] > args["total_baggages"]:
        flags.add(_ARGUMENT)
    if "new_item_ids" in required:
        if len(args["new_item_ids"]) != len(args["item_ids"]):
            flags.add(_ARGUMENT)
        elif sorted(args["new_item_ids"]) == sorted(args["item_ids"]):
            flags.add("R_REWARD_SAME_ITEMS")
    if "expression" in required and not re.fullmatch(r"[0-9.()+*/\s-]+", args["expression"]):
        flags.add("R_REWARD_CALCULATOR")


def check(row: dict) -> list[str]:
    """Return sorted, unique findings. No simulator or arbitrary code execution."""
    raw = row.get("evaluation_criteria")
    if not _text(raw):
        return ["E_REWARD_JSON"]
    try:
        criteria = json.loads(raw, object_pairs_hook=_unique, parse_constant=_reject_number)
    except (ValueError, RecursionError):
        return ["E_REWARD_JSON"]
    if not isinstance(criteria, dict):
        return ["E_REWARD_JSON"]
    flags = set()
    if criteria.keys() - set(_BASIS.values()) - {"reward_basis"}:
        flags.add(_UNSUPPORTED)
    for key in set(_BASIS.values()):
        if criteria.get(key) is None:
            criteria[key] = []
        channel = criteria[key]
        if not isinstance(channel, list):
            return [_SCHEMA]
        if key in {"communicate_info", "nl_assertions"} and not all(map(_text, channel)):
            return [_SCHEMA]
    if not any(criteria[k] for k in _BASIS.values()):
        flags.add("E_REWARD_EMPTY")
    basis = criteria.get("reward_basis")
    if basis is not None:
        if not isinstance(basis, list) or not basis or not all(map(_text, basis)):
            return ["E_REWARD_BASIS"]
        for b in basis:
            if b not in _BASIS:
                flags.add(_UNSUPPORTED)
            elif not criteria[_BASIS[b]]:
                flags.add("E_REWARD_BASIS")
    basis = basis or []
    domain = str(row.get("id", "")).split("_")[0]
    spec = {**_COMMON, **_AGENT.get(domain, {})}
    if domain == "telecom":
        spec.update(_USER)
    ids, writes, refuels, targets = set(), set(), [], []
    actions = criteria["actions"]
    assertions = criteria["env_assertions"]
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            return [_SCHEMA]
        aid, name, args = (action.get(k) for k in ("action_id", "name", "arguments"))
        if not _text(aid) or aid in ids or not _text(name) or not isinstance(args, dict):
            return [_SCHEMA]
        ids.add(aid)
        if name not in spec:
            flags.add(_UNSUPPORTED)
            continue
        if action.get("requestor", "assistant") != ("user" if name in _USER else "assistant"):
            flags.add(_SCHEMA)
        compare = action.get("compare_args")
        if compare is not None and (not isinstance(compare, list) or
                                    not all(_text(k) and k in args for k in compare)):
            flags.add(_SCHEMA)
        _args(args, spec[name], flags)
        if name.startswith(_WRITES):
            signature = (name, json.dumps(args, sort_keys=True))
            if signature in writes:
                flags.add("R_REWARD_REPEAT_WRITE")
            writes.add(signature)
        if name == "transfer_to_human_agents" and index + 1 < len(actions):
            flags.add("R_REWARD_AFTER_TRANSFER")
        if name == "refuel_data":
            refuels.append([args.get(k) for k in ("customer_id", "line_id", "gb_amount")])
    for assertion in assertions:
        if not isinstance(assertion, dict):
            return [_SCHEMA]
        name, args = assertion.get("func_name"), assertion.get("arguments")
        if not _text(name) or not isinstance(args, dict) or type(assertion.get("assert_value")) is not bool:
            return [_SCHEMA]
        if name not in _ASSERT or domain != "telecom":
            flags.add(_UNSUPPORTED)
            continue
        env, spec_args = _ASSERT[name]
        if assertion.get("env_type") != env:
            flags.add(_SCHEMA)
        _args(args, spec_args, flags)
        if name == "assert_data_refueling_amount" and assertion["assert_value"]:
            targets.append([args.get(k) for k in ("customer_id", "line_id", "expected_amount")])
    if _ARGUMENT not in flags and targets and sorted(refuels) != sorted(targets):
        flags.add("E_REWARD_REFUEL")
    if "ACTION" not in basis and not criteria["communicate_info"] and not criteria["nl_assertions"]:
        if actions and not assertions and not writes and domain in ("airline", "retail"):
            flags.add("R_REWARD_READ_ONLY")
        if actions and all(a["name"] == "transfer_to_human_agents" for a in actions) and assertions:
            if all(a["arguments"].get("expected_status") in (False, "no_service") or
                   a["arguments"].get("expected_speed") == 0 for a in assertions):
                flags.add("R_REWARD_UNCHANGED")
    return sorted(flags)
