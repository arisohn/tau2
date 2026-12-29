"""SFT target tool contract, frozen to this dataset's observed encodings and policy.

The supplied rows do not embed executable schemas. Treat unfamiliar signatures
as review cases. The check neither runs calls nor infers that a valid call
would succeed. Historical calls and turn-level policy are checked separately.
"""

import ast
import json
import math
import re
from datetime import date

CODES = {
    "E_TOOL_FORMAT": "도구 호출 객체·호출 ID·함수명·인자 객체 중 필수 형식이 손상되거나 누락됨",
    "E_TOOL_ARGUMENT_JSON": "도구 인자의 JSON 구문 오류, 중복 키 또는 비유한 수",
    "E_TOOL_ARGUMENT_SCHEMA": "도구 필수 인자 누락, 자료형 오류 또는 값의 허용 범위 위반",
    "E_TOOL_DUPLICATE_ID": "한 응답 안에서 도구 호출 ID가 중복됨",
    "R_TOOL_DUPLICATE": "호출 ID를 제외하면 한 응답에서 동일한 도구와 인자를 반복함",
    "R_TOOL_UNLISTED": "해당 도메인의 고정 도구 목록에 없는 함수명",
    "R_TOOL_EXTRA_ARGUMENT": "고정된 도구 명세에 없는 추가 인자를 사용함",
    "R_TOOL_DEVICE_SIDE": "상담원이 고객 단말 측 기능으로 추정되는 도구를 직접 호출함",
}

# Fields are required strings by default. A '?' suffix means optional.
_COMMON = {"transfer_to_human_agents": "summary"}
_LOOKUP = {"calculate": "expression", "get_user_details": "user_id"}
_DEVICE = {
    "can_send_mms": "",
    "check_app_permissions": "app_name",
    "check_installed_apps": "",
    "check_network_mode_preference": "",
    "check_network_status": "",
    "check_wifi_status": "",
    "run_speed_test": "",
}
_SIGNATURES = {
    "airline": {
        **_COMMON, **_LOOKUP,
        "book_reservation": (
            "user_id origin destination flight_type cabin flights passengers "
            "payment_methods total_baggages nonfree_baggages insurance"
        ),
        "cancel_reservation": "reservation_id",
        "get_flight_status": "date flight_number",
        "get_reservation_details": "reservation_id",
        "list_all_airports": "",
        "search_direct_flight": "origin destination date",
        "search_onestop_flight": "origin destination date",
        "update_reservation_baggages": "reservation_id total_baggages nonfree_baggages payment_id",
        "update_reservation_flights": "reservation_id cabin flights payment_id",
        "update_reservation_passengers": "reservation_id passengers",
    },
    "retail": {
        **_COMMON, **_LOOKUP,
        "cancel_pending_order": "order_id reason",
        "exchange_delivered_order_items": "order_id item_ids new_item_ids payment_method_id",
        "find_user_id_by_email": "email",
        "find_user_id_by_name_zip": "first_name last_name zip",
        "get_order_details": "order_id",
        "get_product_details": "product_id",
        "modify_pending_order_address": "order_id address1 address2 city state country zip",
        "modify_pending_order_items": "order_id item_ids new_item_ids payment_method_id",
        "modify_pending_order_payment": "order_id payment_method_id",
        "modify_user_address": "user_id address1 address2 city state country zip",
        "return_delivered_order_items": "order_id item_ids payment_method_id",
    },
    "telecom": {
        **_COMMON, **_DEVICE,
        "enable_roaming": "customer_id line_id",
        "get_bills_for_customer": "customer_id limit?",
        "get_customer_by_id": "customer_id",
        "get_customer_by_name": "full_name dob",
        "get_customer_by_phone": "phone_number",
        "get_data_usage": "customer_id line_id",
        "get_details_by_id": "id",
        "refuel_data": "customer_id line_id gb_amount",
        "resume_line": "customer_id line_id",
        "send_payment_request": "customer_id bill_id",
    },
}
_NESTED = {
    "flights": "flight_number date origin? destination? price? arrival_time? departure_time?",
    "passengers": "first_name last_name dob",
    "payment_methods": "payment_id amount",
}
_ENUMS = {
    "cabin": {"economy", "basic_economy", "business"},
    "flight_type": {"one_way", "round_trip"},
    "insurance": {"yes", "no"},
    "reason": {"no longer needed", "ordered by mistake"},
}


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _arithmetic(value):
    # Parse only. Never call eval on dataset strings.
    if len(value) > 512 or not re.fullmatch(r"[\d+*/().\s-]+", value):
        return False
    try:
        tree = ast.parse(value.strip(), mode="eval")
    except (ValueError, SyntaxError, RecursionError):
        return False
    return all(isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant,
                                 ast.USub, ast.UAdd, ast.Add, ast.Sub, ast.Mult, ast.Div))
               and (not isinstance(node, ast.Constant)
                    or _number(node.value))
               for node in ast.walk(tree))


def _valid(key, value, issues):
    if key in _NESTED:
        return isinstance(value, list) and bool(value) and all(
            isinstance(obj, dict) and _matches(obj, _NESTED[key], issues) for obj in value
        )
    if key in {"item_ids", "new_item_ids"}:
        return isinstance(value, list) and bool(value) and all(map(_nonempty, value))
    if key in {"limit", "total_baggages", "nonfree_baggages"}:
        return type(value) is int and value >= (1 if key == "limit" else 0)
    if key in {"price", "amount", "gb_amount"}:
        return _number(value) and value > 0
    if key == "address2":
        return isinstance(value, str)
    if not _nonempty(value):
        return False
    if key in _ENUMS:
        return value in _ENUMS[key]
    if key in {"date", "dob"}:
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    if key in {"origin", "destination"}:
        return bool(re.fullmatch(r"[A-Z]{3}", value))
    if key == "expression":
        return _arithmetic(value)
    return True


def _matches(args, spec, issues):
    fields = spec.split()
    allowed = {k.rstrip("?") for k in fields}
    required = {k for k in fields if not k.endswith("?")}
    if args.keys() - allowed:
        issues.add("R_TOOL_EXTRA_ARGUMENT")
    if not required <= args.keys() or not all(
        _valid(k, v, issues) for k, v in args.items() if k in allowed
    ):
        return False
    if "nonfree_baggages" in required and args["nonfree_baggages"] > args["total_baggages"]:
        return False
    if "new_item_ids" in required and len(args["item_ids"]) != len(args["new_item_ids"]):
        return False
    return True


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def check(row: dict) -> list[str]:
    """Check target calls from either flat or OpenAI-style representation."""
    if not isinstance(row.get("answer"), dict):
        return ["E_TOOL_FORMAT"]
    calls = row["answer"].get("tool_calls")
    if calls is None:
        return []
    if not isinstance(calls, list):
        return ["E_TOOL_FORMAT"]
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    domain = str(meta.get("source_dialog_id", "")).split("_")[0]
    if domain.isdigit() or "task_id" in meta:
        domain = "telecom"
    profile = _SIGNATURES.get(domain, {})
    issues, seen_ids, seen_calls = set(), set(), set()
    for call in calls:
        if not isinstance(call, dict):
            issues.add("E_TOOL_FORMAT")
            continue
        if "function" in call:
            if call.get("type") != "function" or not _nonempty(call.get("id")):
                issues.add("E_TOOL_FORMAT")
            elif call["id"] in seen_ids:
                issues.add("E_TOOL_DUPLICATE_ID")
            else:
                seen_ids.add(call["id"])
        fn = call.get("function", call)
        if not isinstance(fn, dict) or not _nonempty(fn.get("name")):
            issues.add("E_TOOL_FORMAT")
            continue
        name, args = fn["name"], fn.get("arguments")
        try:
            if isinstance(args, str):
                args = json.loads(args, object_pairs_hook=_unique)
            canonical = json.dumps(args, sort_keys=True, allow_nan=False)
        except (ValueError, TypeError, RecursionError):
            issues.add("E_TOOL_ARGUMENT_JSON")
            continue
        if not isinstance(args, dict):
            issues.add("E_TOOL_FORMAT")
            continue
        if (name, canonical) in seen_calls:
            issues.add("R_TOOL_DUPLICATE")
        seen_calls.add((name, canonical))
        if name not in profile:
            issues.add("R_TOOL_UNLISTED")
            continue
        if name in _DEVICE:
            issues.add("R_TOOL_DEVICE_SIDE")
        if not _matches(args, profile[name], issues):
            issues.add("E_TOOL_ARGUMENT_SCHEMA")
    return sorted(issues)
