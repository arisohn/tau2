"""Static consistency of the reference plan with the per-task snapshot.

Checks follow the airline and retail policies in the accompanying SFT system
messages. Telecom repair coverage is a conservative necessary-action heuristic.
No tool or dataset-supplied code is run. CODES documents all possible findings.
Entity existence and ownership are independent checks in rl_database.
"""
from collections import Counter
from datetime import datetime, timedelta
import json

from .rl_database import load_db

CODES = {
    "R_STATE_UNCHECKABLE": "작업이나 스냅샷을 해석할 수 없어 상태 전이 확인 보류",
    "E_ORDER_STATUS": "주문 초기 상태 또는 선행 변경 후 상태에서 다음 행동을 수행할 수 없음",
    "E_ORDER_ITEM_COUNT": "요청한 주문 품목의 수량이 부족하거나 교환 품목 수가 일치하지 않음",
    "E_VARIANT_UNAVAILABLE": "교체 상품 옵션이 품절이거나 기존 상품의 옵션이 아님",
    "R_VARIANT_UNCHANGED": "동일한 품목 또는 동일한 옵션으로 교체 요청",
    "R_ORDER_PAYMENT": "기존 수단과 동일한 결제 변경이나 허용되지 않는 환불 수단",
    "R_GIFT_BALANCE": "주문 취소 등 선행 행동을 반영한 상품권 잔액 부족 의심",
    "R_FLIGHT_ROUTE": "변경 후 여정에 구간 단절, 출발지·도착지 불일치 또는 왕복 조건 위반",
    "R_FLIGHT_TIME": "EST 시각과 익일 표기를 반영할 때 다음 비행기가 이전 구간 도착 시점 또는 그 전에 출발",
    "E_FLIGHT_UNAVAILABLE": "새로 확보해야 하는 항공편·날짜·좌석 등급이 없거나 예약 불가 또는 좌석 부족",
    "R_BASIC_CHANGE": "기본 이코노미 예약에서 사전 등급 변경 없이 구간 변경",
    "E_PASSENGER_COUNT": "신규 예약의 승객 수가 허용 범위를 벗어나거나 기존 예약의 승객 수 변경",
    "R_BAG_RULE": "수하물 감소 또는 회원 등급과 좌석에 따른 유료 수하물 수 불일치",
    "E_BOOKING_PRICE": "신규 예약의 운임과 보험 및 수하물 요금 합계가 결제 총액과 불일치",
    "R_BOOKING_PAYMENT": "예약별 결제 수단 개수 제한이나 상품권·바우처 잔액 초과",
    "R_CANCEL_RULE": "정책 시각 기준 이미 비행했거나 예약 취소 허용 근거가 확인되지 않음",
    "E_AFTER_CANCEL": "이미 취소된 예약에 대한 변경 또는 추가 취소",
    "R_REPAIR_MISSING": "통신 서비스 복구 조건이 있으나 초기화된 장애에 상응하는 조치가 없음",
}

_ORDER_RULES = {
    "modify_pending_order_address": ("pending", "pending"),
    "modify_pending_order_payment": ("pending", "pending"),
    "modify_pending_order_items": ("pending", "modified"),
    "cancel_pending_order": ("pending", "cancelled"),
    "return_delivered_order_items": ("delivered", "return requested"),
    "exchange_delivered_order_items": ("delivered", "exchange requested"),
}


def _retail(db, actions, flags):
    statuses, payments, balances = {}, {}, {}
    for action in actions:
        name, args = action["name"], action["arguments"]
        if name not in _ORDER_RULES:
            continue
        oid = args["order_id"]
        order = db["orders"].get(oid)
        if order is None:
            continue
        required, result = _ORDER_RULES[name]
        if statuses.get(oid, order["status"]) != required:
            flags.add("E_ORDER_STATUS")
        statuses[oid] = result

        uid = order["user_id"]
        methods = db["users"].get(uid, {}).get("payment_methods", {})
        history = payments.get(oid, [p for p in order["payment_history"] if p["transaction_type"] == "payment"])
        # Gift-card refunds are immediate, including after a payment-method switch.
        if name in ("cancel_pending_order", "modify_pending_order_payment"):
            for part in history:
                pid = part["payment_method_id"]
                method = methods.get(pid, {})
                if method.get("source") == "gift_card":
                    balances[uid, pid] = balances.get((uid, pid), method["balance"]) + part["amount"]
        payment_id = args.get("payment_method_id")
        if not payment_id:
            continue
        payment = methods.get(payment_id, {})
        original = any(p["payment_method_id"] == payment_id for p in history)
        gift = payment.get("source") == "gift_card"
        charge = 0
        if name == "modify_pending_order_payment":
            if original:
                flags.add("R_ORDER_PAYMENT")
            charge = sum(p["amount"] for p in history)
            payments[oid] = [{"payment_method_id": payment_id, "amount": charge}]
        if name == "return_delivered_order_items" and not original and not gift:
            flags.add("R_ORDER_PAYMENT")
        if "item_ids" in args:
            old = args["item_ids"]
            available = Counter(i["item_id"] for i in order["items"])
            if not old or Counter(old) - available or len(old) != len(args.get("new_item_ids", old)):
                flags.add("E_ORDER_ITEM_COUNT")
                continue
            items = {i["item_id"]: i for i in order["items"]}
            for before, after in zip(old, args.get("new_item_ids", [])):
                item = items[before]
                replacement = db["products"].get(item["product_id"], {}).get("variants", {}).get(after)
                if not replacement or not replacement.get("available"):
                    flags.add("E_VARIANT_UNAVAILABLE")
                    continue
                if before == after or replacement["options"] == item["options"]:
                    flags.add("R_VARIANT_UNCHANGED")
                charge += replacement["price"] - item["price"]
        if gift:
            balances[uid, payment_id] = balances.get((uid, payment_id), payment["balance"]) - charge
            if balances[uid, payment_id] < -0.005:
                flags.add("R_GIFT_BALANCE")


def _segments(data):
    return [(f["flight_number"], f["date"]) for f in data.get("flights", [])]


def _scheduled(date, clock):
    time, _, offset = clock.partition("+")
    return datetime.fromisoformat(date + "T" + time) + timedelta(days=int(offset or 0))


def _route(db, reservation, old, flags):
    segments = _segments(reservation)
    cabin = reservation["cabin"]
    passengers = len(reservation["passengers"])
    retained = Counter(_segments(old)) if cabin == old.get("cabin") else Counter()
    if not segments:
        flags.add("E_FLIGHT_UNAVAILABLE")
        return None
    flights = [db["flights"].get(fid) for fid, _ in segments]
    if all(flights):
        destination = reservation["destination"]
        endpoint = destination if reservation["flight_type"] == "one_way" else reservation["origin"]
        if (flights[0]["origin"] != reservation["origin"]
                or flights[-1]["destination"] != endpoint
                or destination not in {f["destination"] for f in flights}
                or any(f["destination"] != g["origin"] for f, g in zip(flights, flights[1:]))):
            flags.add("R_FLIGHT_ROUTE")
    arrival = None
    fare = 0
    for segment, flight in zip(segments, flights):
        date = segment[1]
        if flight:
            if arrival and _scheduled(date, flight["scheduled_departure_time_est"]) <= arrival:
                flags.add("R_FLIGHT_TIME")
            arrival = _scheduled(date, flight["scheduled_arrival_time_est"])
        else:
            arrival = None
        # A segment already held in this cabin does not require newly available seats.
        if retained[segment]:
            retained[segment] -= 1
            continue
        day = flight["dates"].get(date, {}) if flight else {}
        if (day.get("status") != "available" or day.get("available_seats", {}).get(cabin, 0) < passengers
                or cabin not in day.get("prices", {})):
            flags.add("E_FLIGHT_UNAVAILABLE")
            return None
        fare += day["prices"][cabin] * passengers
    return fare


def _booking(reservation, user, fare, flags):
    passengers = len(reservation["passengers"])
    if not 1 <= passengers <= 5:
        flags.add("E_PASSENGER_COUNT")
    if fare is not None:
        fare += 50 * reservation["nonfree_baggages"]
        fare += 30 * passengers * (reservation["insurance"] == "yes")
        if abs(fare - sum(p["amount"] for p in reservation["payment_methods"])) > 0.005:
            flags.add("E_BOOKING_PRICE")
    counts = Counter()
    for part in reservation["payment_methods"]:
        method = user.get("payment_methods", {}).get(part["payment_id"], {})
        counts[method.get("source")] += 1
        if "amount" in method and part["amount"] > method["amount"] + 0.005:
            flags.add("R_BOOKING_PAYMENT")
    if counts["credit_card"] > 1 or counts["gift_card"] > 3 or counts["certificate"] > 1:
        flags.add("R_BOOKING_PAYMENT")


def _cancel(db, reservation, flags):
    statuses = {db["flights"].get(fid, {}).get("dates", {}).get(date, {}).get("status")
                for fid, date in _segments(reservation)}
    now = datetime(2024, 5, 15, 15)  # Clock specified in the airline system policy.
    age = now - datetime.fromisoformat(reservation["created_at"]) if "created_at" in reservation else timedelta(0)
    if statuses & {"landed", "flying"} or (
            not timedelta(0) <= age <= timedelta(hours=24)
            and "cancelled" not in statuses and reservation["cabin"] != "business"
            and reservation.get("insurance") != "yes"):
        flags.add("R_CANCEL_RULE")


def _airline(db, actions, flags):
    # Private overlays preserve the read-only shared snapshot across tasks.
    changed, cancelled = {}, set()
    bookings = 0
    for action in actions:
        name, args = action["name"], action["arguments"]
        if name == "book_reservation":
            # Reference traces use HATHAT, then HATHAU for newly allocated IDs.
            rid = "HATHA" + chr(ord("T") + bookings)
            bookings += 1
            old = {}
        elif name.startswith("update_reservation_") or name == "cancel_reservation":
            rid = args["reservation_id"]
            if rid in cancelled:
                flags.add("E_AFTER_CANCEL")
                continue
            old = changed.get(rid, db["reservations"].get(rid))
            if not old:
                continue  # Missing reference reported independently by rl_database.
            if name == "cancel_reservation":
                _cancel(db, old, flags)
                cancelled.add(rid)
                continue
        else:
            continue
        reservation = changed[rid] = {**old, **args}
        user = db["users"].get(reservation["user_id"], {})
        if name in ("book_reservation", "update_reservation_flights"):
            if old.get("cabin") == "basic_economy" and _segments(old) != _segments(reservation):
                flags.add("R_BASIC_CHANGE")
            fare = _route(db, reservation, old, flags)
            if name == "book_reservation":
                _booking(reservation, user, fare, flags)
        if name == "update_reservation_passengers" and len(old["passengers"]) != len(args["passengers"]):
            flags.add("E_PASSENGER_COUNT")
        if "total_baggages" in args and user:
            tier = ("regular", "silver", "gold").index(user["membership"])
            cabin = ("basic_economy", "economy", "business").index(reservation["cabin"])
            free = (tier + cabin) * len(reservation["passengers"])
            if (args["total_baggages"] < old.get("total_baggages", 0)
                    or args["nonfree_baggages"] != max(0, args["total_baggages"] - free)):
                flags.add("R_BAG_RULE")


_REPAIRS = {
    "turn_airplane_mode_on": "toggle_airplane_mode",
    "unseat_sim_card": "reseat_sim_card",
    "turn_data_off": "toggle_data",
    "break_apn_settings": "reset_apn_settings",
    "break_apn_mms_setting": "reset_apn_settings",
    "disable_roaming": "enable_roaming",
    "turn_roaming_off": "toggle_roaming",
    "break_vpn": "disconnect_vpn",
    "turn_data_saver_mode_on": "toggle_data_saver_mode",
    "suspend_line_for_overdue_bill": "resume_line",
    "set_wifi_calling": "toggle_wifi_calling",
    "set_network_mode_preference": "set_network_mode_preference",
}


def _telecom(row, criteria, actions, flags):
    init = row["initial_state"]["initialization_actions"]
    assertions = criteria.get("env_assertions") or []
    positive = any(item["arguments"].get("expected_status") in (True, "connected") for item in assertions)
    if positive:
        repairs = {a["name"] for a in actions}
        for step in init:
            name = step["func_name"]
            if name in _REPAIRS and _REPAIRS[name] not in repairs:
                flags.add("R_REPAIR_MISSING")
            if name == "remove_app_permission" and not any(
                    a["name"] == "grant_app_permission" and a["arguments"] == step["arguments"]
                    for a in actions):
                flags.add("R_REPAIR_MISSING")


def check(row: dict) -> list[str]:
    """Return sorted findings for one RL task without mutating the source."""
    flags = set()
    try:
        db = load_db(row["db_path"])
        criteria = json.loads(row["evaluation_criteria"])
        actions = criteria.get("actions") or []
        if "orders" in db:
            _retail(db, actions, flags)
        elif "reservations" in db:
            _airline(db, actions, flags)
        elif "bills" in db:
            _telecom(row, criteria, actions, flags)
        else:
            flags.add("R_STATE_UNCHECKABLE")
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        flags.add("R_STATE_UNCHECKABLE")
    return sorted(flags)
