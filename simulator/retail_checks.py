"""소매 참조 실행 중 실제로 변경된 주문의 상품과 환불 내역을 검증한다.

시뮬레이터가 기준 실행과 예측 실행에서 같은 오류를 내면 DB 비교만으로는
발견할 수 없다. 여기서는 도구가 반환한 주문을 읽기 전용 원본과 대조한다.
도구 실행 실패와 응답 누락은 재생 단계에서 별도로 판정한다.
"""
from collections import Counter
from decimal import Decimal
import json

from checks.rl_database import load_db


CODES = {
    "R_SIM_RETAIL_VARIANT": "상품 변경 결과의 품목 ID·가격·옵션이 요청한 변경과 상품 DB로 계산한 주문 내역과 다름",
    "R_SIM_RETAIL_OVERREFUND": "주문 취소 시 새로 추가된 환불로 누적 환불액이 누적 결제액을 초과함",
}


def _money(amount):
    # Round each ledger entry to cents, including floating point price differences.
    return Decimal(str(amount)).quantize(Decimal("0.01"))


def _item(item):
    return (item["product_id"], item["item_id"], _money(item["price"]),
            tuple(sorted(item["options"].items())))


def _variant_mismatch(before, after, args, products):
    # Keep historical sale prices for untouched items. Match old and new IDs
    # positionally, allowing repeated item IDs and reordering of the output.
    remaining = list(before["items"])
    expected = Counter()
    for old_id, new_id in zip(args["item_ids"], args["new_item_ids"], strict=True):
        old = next(it for it in remaining if it["item_id"] == old_id)
        remaining.remove(old)
        pid = old["product_id"]
        variant = products[pid]["variants"][new_id]
        expected[_item({"product_id": pid, **variant})] += 1
    expected.update(map(_item, remaining))
    return expected != Counter(map(_item, after["items"]))


def _balance(history):
    return sum(_money(x["amount"]) * (1 if x["transaction_type"] == "payment" else -1)
               for x in history)


def _overrefunded(before, after):
    old, new = before["payment_history"], after["payment_history"]
    return (len(new) > len(old) and new[:len(old)] == old
            and _balance(old) >= 0 and _balance(new) < 0)


def check(task: dict, observations: list[str]) -> list[str]:
    """Inspect decoded criteria and one tool response string per reference action."""
    flags, last_order = set(), {}
    actions = task["evaluation_criteria"].get("actions") or []
    for action, content in zip(actions, observations):
        name, args = action["name"], action["arguments"]
        oid = args.get("order_id")
        if not oid:
            continue
        try:
            result = json.loads(content)
        except json.JSONDecodeError:
            continue
        if not isinstance(result, dict) or result.get("order_id") != oid:
            continue
        if name in ("modify_pending_order_items", "cancel_pending_order"):
            db = load_db(task["db_path"])
            before = last_order.get(oid) or db["orders"][oid]
            if name == "modify_pending_order_items":
                if _variant_mismatch(before, result, args, db["products"]):
                    flags.add("R_SIM_RETAIL_VARIANT")
            elif _overrefunded(before, result):
                flags.add("R_SIM_RETAIL_OVERREFUND")
        last_order[oid] = result
    return sorted(flags)
