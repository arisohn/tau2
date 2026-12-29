"""RL 스냅샷과 초기화·보상 기준의 참조 일관성 검사. 입력 데이터의 코드는 실행하지 않는다."""
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import re
import tomllib

CODES = {
    "E_DB_PATH": "스냅샷 경로가 허용 목록에 없거나 작업 도메인과 다름",
    "E_DB_SNAPSHOT": "스냅샷을 읽을 수 없거나 필수 테이블이 누락됨",
    "E_DB_REFERENCES": "시나리오 또는 보상 기준의 참조 구조를 해석할 수 없음",
    "E_DB_USER": "명시된 사용자 ID가 스냅샷에 없음",
    "E_DB_RESERVATION": "예약 ID가 스냅샷과 선행 예약 생성 내역에 모두 없음",
    "E_DB_ORDER": "행동에 사용된 주문 ID가 스냅샷에 없음",
    "E_DB_PRODUCT": "행동에 사용된 상품 ID가 스냅샷에 없음",
    "E_DB_ITEM": "주문 품목 수량이 부족하거나 교환 대상과 원래 상품의 대응이 잘못됨",
    "E_DB_PAYMENT": "결제 수단이 해당 계정이나 주문의 결제 이력에 없음",
    "E_DB_FLIGHT": "요청한 편명과 날짜 조합이 운항표에 없음",
    "E_DB_CUSTOMER": "통신 고객 ID가 없거나 초기 가입 정보와 일치하지 않음",
    "E_DB_LINE": "통신 회선이 해당 계정에 속하지 않거나 초기 전화번호와 다름",
    "E_DB_BILL": "청구서가 해당 계정과 초기화 내역에서 확인되지 않음",
    "E_DB_CROSS_USER_WRITE": "기준 행동이 요청자와 다른 계정 또는 해당 계정의 자산을 변경함",
    "R_DB_CROSS_USER_READ": "기준 행동에 다른 고객 계정 또는 자산 조회가 포함됨",
    "R_DB_IDENTITY": "시나리오의 신원 정보가 스냅샷과 일치하지 않거나 고객 특정 불가",
    "R_DB_KNOWN_ASSET": "시나리오가 제시한 주문·품목·예약·결제 정보와 스냅샷이 다름",
    "R_DB_AUTH": "인증 조회 결과에 대상 계정이 없음",
    "R_DB_AMBIGUOUS_AUTH": "인증 조회 조건에 대상 계정 외 다른 계정도 일치함",
    "R_DB_RETAINED_FLIGHT": "기존 예약에 포함된 구간의 편명과 날짜가 운항표에 없음",
    "R_DB_BILL_ASSERTION": "연체 없음 조건이 생성되지 않은 청구서를 가리켜 평가기 동작 확인 필요",
    "W_DB_DYNAMIC_RESERVATION": "예약 생성 후의 참조 ID로 추정되며 실제 할당 여부는 실행 시 검증 필요",
}

_DATA = Path(__file__).resolve().parents[1] / "data"
_SNAPSHOTS = {
    "tau2_rl_database/tau2_airline_db.json": "airline",
    "tau2_rl_database/tau2_telecom_db.toml": "telecom",
    **{f"tau2_rl_database/tau2_{domain}_new_db_{n}.json": domain
       for domain, count in (("retail", 4), ("airline", 3)) for n in range(1, count + 1)},
}


@lru_cache(maxsize=9)
def load_db(db_path: str) -> dict:
    """Return the cached, shared snapshot. Callers must never mutate this object."""
    if db_path not in _SNAPSHOTS:
        raise ValueError("Unrecognized database path")
    with (_DATA / db_path).open("rb") as source:
        db = (tomllib if db_path.endswith(".toml") else json).load(source)
    domain = _SNAPSHOTS[db_path]
    keys = {"retail": ("users", "orders", "products"),
            "airline": ("users", "reservations", "flights"),
            "telecom": ("customers", "lines", "bills")}[domain]
    typ = list if domain == "telecom" else dict
    if not isinstance(db, dict) or any(not db.get(k) or not isinstance(db[k], typ) for k in keys):
        raise ValueError("Incomplete snapshot")
    return db


def _known(raw):
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        # The airline split also uses prose and key-value lists, e.g. "Your user id is ...".
        result = {}
        for field, pattern in (("user_id", r"[\w-]+_[\w-]+"), ("reservation_id", "[A-Z0-9]{6}")):
            key = field.replace("_", "[ _]")
            match = re.search(rf"\b{key}\s*(?:[:=(]|is)\s*['\"]?({pattern})\b", raw, re.I)
            if match:
                result[field] = match[1]
        return result


def _identity(db, info, actions, issues):
    uid = info.get("user_id")
    if not uid:  # Retail DB 3 omits user_id, so cross-check via verified owner(s).
        assets = [db["orders"].get(oid) for oid in info.get("order_ids", [])]
        owners = {v["user_id"] for v in assets if v}
        if len(owners) == 1:
            uid = next(iter(owners))
        else:
            uid = next((a["arguments"]["user_id"] for a in actions if "user_id" in a["arguments"]), None)
    if not uid and info.get("reservation_id"):
        uid = db["reservations"].get(info["reservation_id"], {}).get("user_id")
    user = db["users"].get(uid)
    if not user:
        issues.add("E_DB_USER" if uid else "R_DB_IDENTITY")
        return uid
    name = user["name"]
    expected = f"{name['first_name']} {name['last_name']}"
    if (("name" in info and info["name"] not in (name, expected))
            or ("email" in info and info["email"].casefold() != user["email"].casefold())
            or ("zip" in info and info["zip"] != user["address"]["zip"])):
        issues.add("R_DB_IDENTITY")
    return uid


def _owner(uid, owner, write, issues):
    if uid and uid != owner:
        issues.add("E_DB_CROSS_USER_WRITE" if write else "R_DB_CROSS_USER_READ")


def _airline(db, uid, info, actions, issues):
    reservations = db["reservations"]
    known = info.get("existing_reservations", [])
    if info.get("reservation_id"):
        known = [*known, info["reservation_id"]]
    if any(rid not in reservations or reservations[rid]["user_id"] != uid for rid in known):
        issues.add("R_DB_KNOWN_ASSET")
    if "existing_reservations" in info:
        methods = db["users"].get(uid, {}).get("payment_methods", {})
        if any(key not in methods for key in info.get("payment_methods", [])):
            issues.add("R_DB_KNOWN_ASSET")
    # These snapshots use HATHAT then HATHAU for reservations created during a rollout.
    # Such references are only provisional and require a preceding book_reservation.
    dynamic = {}
    for action in actions:
        name, args = action["name"], action["arguments"]
        reservation = {}
        owner = args.get("user_id", uid)
        if "reservation_id" in args:
            rid = args["reservation_id"]
            if rid in reservations:
                reservation = reservations[rid]
                owner = reservation["user_id"]
            elif rid in dynamic:
                issues.add("W_DB_DYNAMIC_RESERVATION")
                owner = dynamic[rid]
            else:
                issues.add("E_DB_RESERVATION")
        if name == "book_reservation" and len(dynamic) < 2:
            dynamic[("HATHAT", "HATHAU")[len(dynamic)]] = owner
        if "reservation_id" in args or "user_id" in args:
            _owner(uid, owner, not name.startswith("get_"), issues)
            if owner not in db["users"]:
                issues.add("E_DB_USER")
        methods = db["users"].get(owner, {}).get("payment_methods", {})
        payments = [p["payment_id"] for p in args.get("payment_methods", [])]
        if "payment_id" in args:
            payments.append(args["payment_id"])
        if any(pid not in methods for pid in payments):
            issues.add("E_DB_PAYMENT")
        for flight in ([args] if "flight_number" in args else args.get("flights", [])):
            number, date = flight["flight_number"], flight["date"]
            if date not in db["flights"].get(number, {}).get("dates", {}):
                existing = any((f["flight_number"], f["date"]) == (number, date)
                               for f in reservation.get("flights", []))
                issues.add("R_DB_RETAINED_FLIGHT" if existing else "E_DB_FLIGHT")


def _retail(db, uid, info, actions, issues):
    orders, users, products = db["orders"], db["users"], db["products"]
    for oid in info.get("order_ids", []):
        if oid not in orders or orders[oid]["user_id"] != uid:
            issues.add("R_DB_KNOWN_ASSET")
    actual = Counter((oid, x["item_id"]) for oid in info.get("order_ids", [])
                     for x in orders.get(oid, {}).get("items", []))
    if Counter((x["order_id"], x["item_id"]) for x in info.get("order_items", [])) - actual:
        issues.add("R_DB_KNOWN_ASSET")
    for action in actions:
        name, args = action["name"], action["arguments"]
        if name.startswith("find_user_id_by_"):
            if name == "find_user_id_by_email":
                matches = [k for k, u in users.items() if u["email"].casefold() == args["email"].casefold()]
            else:
                matches = [k for k, u in users.items() if u["address"]["zip"] == args["zip"]
                           and all(u["name"][key].casefold() == args[key].casefold()
                                   for key in ("first_name", "last_name"))]
            if uid not in matches:
                issues.add("R_DB_AUTH")
            elif len(matches) > 1:
                issues.add("R_DB_AMBIGUOUS_AUTH")
        if "user_id" in args:
            if args["user_id"] not in users:
                issues.add("E_DB_USER")
            _owner(uid, args["user_id"], name != "get_user_details", issues)
        if "product_id" in args and args["product_id"] not in products:
            issues.add("E_DB_PRODUCT")
        if "order_id" not in args:
            continue
        order = orders.get(args["order_id"])
        if not order:
            issues.add("E_DB_ORDER")
            continue
        owner = order["user_id"]
        _owner(uid, owner, name != "get_order_details", issues)
        if owner not in users:
            issues.add("E_DB_USER")
        if "payment_method_id" in args:
            pay = args["payment_method_id"]
            if (pay not in users.get(owner, {}).get("payment_methods", {})
                    and not any(pay == p["payment_method_id"] for p in order["payment_history"])):
                issues.add("E_DB_PAYMENT")
        items = order["items"]
        old = args.get("item_ids", [])
        if Counter(old) - Counter(x["item_id"] for x in items):
            issues.add("E_DB_ITEM")
        if "new_item_ids" in args:
            new = args["new_item_ids"]
            by_item = {x["item_id"]: x["product_id"] for x in items}
            if len(old) != len(new) or any(
                n not in products.get(by_item.get(o), {}).get("variants", {})
                for o, n in zip(old, new)
            ):
                issues.add("E_DB_ITEM")


def _telecom(db, initial, actions, assertions, issues):
    customers = {c["customer_id"]: c for c in db["customers"]}
    lines = {l["line_id"]: l for l in db["lines"]}
    bills = {b["bill_id"]: b["customer_id"] for b in db["bills"]}
    subscriber = next((a["arguments"] for a in initial if a["func_name"] == "set_user_info"), {})
    phone = subscriber.get("phone_number")
    matching = [c for c in customers.values() if c["full_name"] == subscriber.get("name")
                and any(lines[lid]["phone_number"] == phone for lid in c["line_ids"])]
    target = matching[0]["customer_id"] if len(matching) == 1 else None
    if not target:
        issues.add("R_DB_IDENTITY")
    for step in [*initial, *actions, *assertions]:
        args = step["arguments"]
        cid = args.get("customer_id", target)
        if "customer_id" in args and (cid not in customers or (target and cid != target)):
            issues.add("E_DB_CUSTOMER")
        lid = args.get("line_id")
        if "line_id" in args and (lid not in customers.get(cid, {}).get("line_ids", [])
                                  or lines.get(lid, {}).get("phone_number") != phone):
            issues.add("E_DB_LINE")
        if step.get("func_name") == "suspend_line_for_overdue_bill" and "new_bill_id" in args:
            bills[args["new_bill_id"]] = cid
        for field in ("bill_id", "overdue_bill_id"):
            if field in args and (args[field] not in bills or bills[args[field]] != cid):
                # A non-existent bill may satisfy a negative assertion depending on
                # the runtime, but cannot be treated as a validated reference.
                if step.get("func_name") == "assert_no_overdue_bill" and args[field] not in bills:
                    issues.add("R_DB_BILL_ASSERTION")
                else:
                    issues.add("E_DB_BILL")


def check(row: dict) -> list[str]:
    """Check static references. No rollouts or data-provided functions are run."""
    try:
        path = row.get("db_path")
        instructions = row["user_scenario"]["instructions"]
        domain = instructions["domain"]
        if not isinstance(path, str) or path not in _SNAPSHOTS or _SNAPSHOTS[path] != domain:
            return ["E_DB_PATH"]
    except (KeyError, TypeError, AttributeError):
        return ["E_DB_PATH"]
    try:
        db = load_db(path)
    except (ValueError, OSError):
        return ["E_DB_SNAPSHOT"]
    issues = set()
    try:
        criteria = row["evaluation_criteria"]
        if isinstance(criteria, str):
            criteria = json.loads(criteria)
        actions = criteria.get("actions") or []
        if domain == "telecom":
            initial = (row.get("initial_state") or {}).get("initialization_actions") or []
            _telecom(db, initial, actions, criteria.get("env_assertions") or [], issues)
        else:
            info = _known(instructions.get("known_info", ""))
            uid = _identity(db, info, actions, issues)
            (_airline if domain == "airline" else _retail)(db, uid, info, actions, issues)
    except (AttributeError, KeyError, TypeError, ValueError):
        issues.add("E_DB_REFERENCES")
    return sorted(issues)
