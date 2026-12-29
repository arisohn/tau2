"""Observable constraints in the three SFT system policies.

Check the supervised turn. Use history for evidence only. Missing evidence,
an ambiguous retail parallel call and loose confirmations are distinct from
proven conflicts. No private reasoning, correctness label or future turn is used.
"""
import json
import re
from collections import Counter

CODES = {
    "E_POLICY_MIXED": "한 답변에 사용자용 텍스트와 도구 호출이 함께 있음",
    "E_POLICY_MULTI": "한 번에 도구 하나만 허용한 항공·통신 정책과 달리 병렬 호출함",
    "R_POLICY_PARALLEL": "소매 정책의 단일 호출 표현과 병렬 호출의 호환성 확인 필요",
    "R_POLICY_UNKNOWN": "지원하는 세 도메인의 시스템 정책을 찾지 못함",
    "R_POLICY_AUTH": "소매 고객 조회 성공 기록 없이 고객·상품·주문 정보에 접근함",
    "E_POLICY_OWNER": "인증된 소매 고객과 대상 고객 또는 주문 소유자가 다름",
    "R_POLICY_ORDER": "변경할 주문의 상태를 확인할 수 있는 조회 결과가 없음",
    "E_POLICY_ORDER_STATUS": "조회한 주문의 상태가 취소·변경·반품·교환의 전제와 다름",
    "E_POLICY_ITEM": "반품·교환·변경 대상의 상품 ID 또는 수량이 주문과 다름",
    "E_POLICY_REFUND": "반품 환불 수단이 원 결제 수단 또는 기프트 카드가 아님",
    "R_POLICY_RESERVATION": "변경·취소 대상 예약의 내역을 대화에서 확인할 수 없음",
    "R_POLICY_AIR_ID": "예약자 ID를 직접 제공한 사용자 발화가 확인되지 않음",
    "E_POLICY_CERTIFICATE": "기존 항공 예약에 여행 증서를 사용함",
    "E_POLICY_BASIC": "기본 이코노미 예약에서 항공편이나 날짜를 변경함",
    "E_POLICY_BAGS": "기존 위탁 수하물 수를 줄임",
    "E_POLICY_PASSENGERS": "예약의 탑승자 수를 변경함",
    "R_POLICY_CUSTOMER": "통신 고객 식별 근거가 없는 상태에서 계정 도구를 호출함",
    "E_POLICY_REFUEL": "회당 데이터 충전량이 2GB를 초과함",
    "R_POLICY_BILL": "요청 대상 청구서의 연체 여부를 조회 기록에서 확인할 수 없음",
    "E_POLICY_BILL": "연체 상태가 아닌 청구서에 결제를 요청함",
    "R_POLICY_TRANSFER": "이관 도구 사용과 지정된 이관 안내 문구의 순서 또는 문구 불일치",
    "W_POLICY_CONFIRM": "변경 전 마지막 사용자 발화에서 명시적 승인 표현을 찾지 못함",
}

_APPROVAL = re.compile(
    r"\b(?:yes|yep|yeah|ok(?:ay)?|sure|please|agree|approved?|confirm(?:ed)?|"
    r"go ahead|proceed|do it|sounds good|looks good|that(?:'s| is) (?:fine|right|correct))\b",
    re.I,
)
_TRANSFER = "YOU ARE BEING TRANSFERRED TO A HUMAN AGENT. PLEASE HOLD ON."
_RETAIL_ORDER = {
    "cancel_pending_order", "modify_pending_order_address",
    "modify_pending_order_items", "modify_pending_order_payment",
    "return_delivered_order_items", "exchange_delivered_order_items",
}
_AIR_RESERVATION = {
    "cancel_reservation", "update_reservation_flights",
    "update_reservation_baggages", "update_reservation_passengers",
}
_WRITES = _RETAIL_ORDER | _AIR_RESERVATION | {
    "modify_user_address", "book_reservation", "refuel_data", "send_payment_request"
}


def _decode(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, RecursionError):
            return None
    return value


def _calls(message):
    calls = message.get("tool_calls")
    if not isinstance(calls, list):
        return
    for entry in calls:
        if isinstance(entry, dict):
            call = entry.get("function", entry)
            if isinstance(call, dict) and isinstance(call.get("name"), str):
                args = _decode(call.get("arguments"))
                yield call["name"], args if isinstance(args, dict) else {}


def _record(history, field, identifier):
    """Find the most recent matching structured tool response, including writes."""
    if not identifier:
        return None
    for msg in reversed(history):
        if msg.get("role") != "tool":
            continue
        value = msg.get("content")
        if isinstance(value, str) and field not in value:
            continue
        parsed = _decode(value)
        for item in parsed if isinstance(parsed, list) else [parsed]:
            if isinstance(item, dict) and item.get(field) == identifier:
                return item
    return None


def _retail(history, name, args):
    if name not in _RETAIL_ORDER | {
        "get_user_details", "get_order_details", "get_product_details", "modify_user_address"
    }:
        return
    identity = None
    for msg in reversed(history):
        if (msg.get("role") == "tool"
                and msg.get("name") in ("find_user_id_by_email", "find_user_id_by_name_zip")
                and isinstance(msg.get("content"), str)
                and re.fullmatch(r"[\w.-]+", msg["content"].strip())
                and msg["content"].strip().casefold() not in ("error", "none", "null", "false")):
            identity = msg["content"].strip()
            break
    if not identity:
        yield "R_POLICY_AUTH"
    elif args.get("user_id") and identity != args["user_id"]:
        yield "E_POLICY_OWNER"
    if name not in _RETAIL_ORDER:
        return
    order = _record(history, "order_id", args.get("order_id"))
    if not order or not order.get("status"):
        yield "R_POLICY_ORDER"
        return
    if identity and order.get("user_id") and identity != order["user_id"]:
        yield "E_POLICY_OWNER"
    expected = "pending" if "pending" in name else "delivered"
    if order["status"] != expected:
        yield "E_POLICY_ORDER_STATUS"
    if isinstance(order.get("items"), list) and isinstance(args.get("item_ids"), list):
        items = Counter(str(x.get("item_id")) for x in order["items"] if isinstance(x, dict))
        if Counter(map(str, args["item_ids"])) - items:
            yield "E_POLICY_ITEM"
    if name == "return_delivered_order_items":
        payments = order.get("payment_history")
        if not isinstance(payments, list):
            return
        original = [p["payment_method_id"] for p in payments if isinstance(p, dict)
                    and p.get("transaction_type") == "payment" and p.get("payment_method_id")]
        refund = args.get("payment_method_id")
        if original and isinstance(refund, str) and refund not in original and not refund.startswith("gift_card_"):
            yield "E_POLICY_REFUND"


def _flights(legs):
    return [(x.get("flight_number"), x.get("date")) for x in legs if isinstance(x, dict)]


def _airline(history, name, args):
    if name not in _AIR_RESERVATION and name != "book_reservation":
        return
    reservation = {}
    if name in _AIR_RESERVATION:
        if str(args.get("payment_id")).startswith(("certificate_", "travel_certificate_")):
            yield "E_POLICY_CERTIFICATE"
        reservation = _record(history, "reservation_id", args.get("reservation_id"))
        if not reservation:
            yield "R_POLICY_RESERVATION"
            return
    user = reservation.get("user_id") or args.get("user_id")
    if user and not any(str(user).casefold() in str(m.get("content")).casefold()
                        for m in history if m.get("role") == "user"):
        yield "R_POLICY_AIR_ID"
    if name == "update_reservation_flights" and reservation.get("cabin") in ("basic_economy", "basic economy"):
        # A cabin-only change is allowed, even on basic economy.
        old, new = reservation.get("flights"), args.get("flights")
        if isinstance(old, list) and isinstance(new, list) and _flights(old) != _flights(new):
            yield "E_POLICY_BASIC"
    if name == "update_reservation_baggages":
        old, new = reservation.get("total_baggages"), args.get("total_baggages")
        if isinstance(old, int) and isinstance(new, int) and new < old:
            yield "E_POLICY_BAGS"
    if name == "update_reservation_passengers":
        old, new = reservation.get("passengers"), args.get("passengers")
        if isinstance(old, list) and isinstance(new, list) and len(old) != len(new):
            yield "E_POLICY_PASSENGERS"


def _telecom(history, name, args):
    if name in ("get_details_by_id", "get_data_usage", "get_bills_for_customer",
                "refuel_data", "enable_roaming", "send_payment_request", "resume_line"):
        if not any(m.get("role") == "tool" and '"customer_id"' in str(m.get("content"))
                   and '"full_name"' in str(m.get("content")) for m in history):
            yield "R_POLICY_CUSTOMER"
    if name == "refuel_data" and isinstance(args.get("gb_amount"), (int, float)) and args["gb_amount"] > 2:
        yield "E_POLICY_REFUEL"
    if name == "send_payment_request":
        bill = _record(history, "bill_id", args.get("bill_id"))
        if not bill or not bill.get("status"):
            yield "R_POLICY_BILL"
        elif str(bill["status"]).casefold() != "overdue":
            yield "E_POLICY_BILL"


def check(row: dict) -> list[str]:
    if not isinstance(row, dict) or not isinstance(row.get("messages"), list):
        return ["R_POLICY_UNKNOWN"]
    messages = [m for m in row["messages"] if isinstance(m, dict)]
    system = next((str(m.get("content")).lower() for m in messages if m.get("role") == "system"), "")
    policy = next((fn for key, fn in (("retail", _retail), ("airline", _airline), ("telecom", _telecom))
                   if f"# {key} agent policy" in system), None)
    if not policy:
        return ["R_POLICY_UNKNOWN"]
    answer = row.get("answer")
    if not isinstance(answer, dict):
        return []  # Structural failures belong to the schema check.
    calls = list(_calls(answer))
    content = str(answer.get("content") or "").strip()
    issues = set()
    if calls and content:
        issues.add("E_POLICY_MIXED")
    if len(calls) > 1:
        issues.add("R_POLICY_PARALLEL" if policy is _retail else "E_POLICY_MULTI")
    transferred = False
    if messages[-1].get("role") == "tool":
        previous = next((m for m in reversed(messages) if m.get("role") != "tool"), {})
        transferred = (messages[-1].get("name") == "transfer_to_human_agents" or any(
            name == "transfer_to_human_agents" for name, _ in _calls(previous)))
    if transferred != (_TRANSFER in content.upper()):
        issues.add("R_POLICY_TRANSFER")
    for name, args in calls:
        issues.update(policy(messages, name, args))
        if name in _WRITES:
            last = next((m["content"] for m in reversed(messages)
                         if m.get("role") == "user" and m.get("content")), "")
            if not _APPROVAL.search(str(last)):
                issues.add("W_POLICY_CONFIRM")
    return sorted(issues)
