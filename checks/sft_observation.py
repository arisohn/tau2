"""Cross-check recorded retail variants with prior product lookups."""
import json

CODES = {
    'R_OBSERVATION_VARIANT':'주문 변경 결과의 상품 옵션·가격과 같은 대화에서 조회한 해당 품목 정보가 다름',
    'R_OBSERVATION_CLONE':'서로 다른 상품에 같은 가격과 옵션이 복사된 것으로 의심되는 주문 변경 결과',
}

def check(row):
    h=row['messages']
    if not any(m.get('name')=='modify_pending_order_items' for m in h):
        return []
    known={}
    issues=set()
    for m in h:
        if m.get('role')!='tool' or m.get('name') not in ('get_product_details','modify_pending_order_items'):
            continue
        try:
            data=json.loads(m['content'])
        except ValueError:
            continue
        if not isinstance(data,dict):
            continue
        if m['name']=='get_product_details':
            for item,record in (data.get('variants') or {}).items():
                known[(data.get('product_id'),item)]=record
            continue
        seen={}
        for item in data.get('items') or []:
            pid=item.get('product_id')
            ref=known.get((pid,item.get('item_id')))
            if ref and any(ref.get(k)!=item.get(k) for k in ('price','options')):
                issues.add('R_OBSERVATION_VARIANT')
            if item.get('options'):
                signature=(item.get('price'),json.dumps(item['options'],sort_keys=True))
                if seen.setdefault(signature,pid)!=pid:
                    issues.add('R_OBSERVATION_CLONE')
    return sorted(issues)
