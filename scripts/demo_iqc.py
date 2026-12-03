"""한국 회사 DB(erp_kr)에 수입검사 이력을 만든다. demo_lots.py 다음에 실행.

    PYTHONUTF8=1 ./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d erp_kr --no-http < scripts/demo_iqc.py

차량용 부품 셋만 수입검사 대상으로 둔다(로트 추적 데모와 같은 제품군). 12월 1~3일 입고:
- 세진정밀 센서 칩 SJ-2612A 1000개: 샘플 80개 중 불량 1 → 합격
- 동양부품상사 PCB PB-1201 1000개: 불량 0 → 합격
- 세진정밀 센서 칩 SJ-2612B 500개: 샘플 50개 중 불량 4(Ac 1) → 불합격 → 공급사 반품(준비 상태)
- 한빛소재 커넥터 하우징 800개(로트 없음, AQL 2.5): 샘플 80개 중 불량 6(Ac 5) → 불합격 → 특채
- 동양부품상사 PCB PB-1203 600개: 검사 대기(시연에서 판정)
"""
from datetime import datetime

from odoo import Command

# 판정자가 관리자로 남게 관리자 계정으로 실행한다  # noqa: F821 (odoo shell이 env를 넣어 줌)
env = env(user=env.ref('base.user_admin'), context=dict(env.context, lang='ko_KR', tz='Asia/Seoul'))  # noqa: F821
Product = env['product.product']
if env['iqc.inspection'].search_count([]):
    print('demo_iqc: 이미 있음. 건너뜀')
    raise SystemExit

item = {c: Product.search([('default_code', '=', c)], limit=1) for c in ('R021', 'R022', 'R023')}
for code, aql in (('R021', '1.0'), ('R022', '1.0'), ('R023', '2.5')):
    item[code].write({'iqc_required': True, 'iqc_aql': aql})
hanbit = env['res.partner'].search([('name', '=', '한빛소재(주)')], limit=1)
item['R023'].seller_ids = [Command.create({'partner_id': hanbit.id, 'min_qty': 100, 'delay': 10, 'price': 540})]


def vendor(name):
    return env['res.partner'].search([('name', '=', name)], limit=1)


def at(day, hour):
    """12월 day일 hour시(한국) → DB(UTC)"""
    return datetime(2026, 12, day, hour - 9)


def receive(vendor_name, code, lot_name, qty, when):
    prod = item[code]
    po = env['purchase.order'].create({
        'partner_id': vendor(vendor_name).id,
        'order_line': [Command.create({'product_id': prod.id, 'product_qty': qty})],
    })
    po.button_confirm()
    picking = po.picking_ids
    move = picking.move_ids
    move.move_line_ids.unlink()
    lot = env['stock.lot'].create({'name': lot_name, 'product_id': prod.id}) if lot_name else False
    env['stock.move.line'].create({
        'move_id': move.id, 'picking_id': picking.id, 'product_id': prod.id, 'product_uom_id': prod.uom_id.id,
        'lot_id': lot and lot.id, 'quantity': qty,
        'location_id': move.location_id.id, 'location_dest_id': move.location_dest_id.id,
    })
    move.picked = True
    picking.button_validate()
    insp = picking.iqc_inspection_ids
    # 날짜를 그날로: 입고, 검사 대기 이동
    for p in picking | insp.hold_picking_id:
        p.write({'date_done': when, 'scheduled_date': when})
        p.move_ids.write({'date': when})
        p.move_ids.move_line_ids.write({'date': when})
    po.write({'date_order': when, 'date_approve': when})
    return insp


def judge(insp, defects, note, when):
    insp.write({'defect_qty': defects, 'note': note})
    insp.action_judge()
    insp.decided_at = when
    rel = insp.release_picking_id
    rel.write({'date_done': when, 'scheduled_date': when})
    rel.move_ids.write({'date': when})
    rel.move_ids.move_line_ids.write({'date': when})


a = receive('세진정밀', 'R021', 'SJ-2612A', 1000, at(1, 10))
judge(a, 1, '외관 80개, 습도 정확도 시험 80개. 리드 휨 1개.', at(1, 15))
b = receive('동양부품상사', 'R022', 'PB-1201', 1000, at(1, 11))
judge(b, 0, '외관·치수 80개 이상 없음.', at(1, 16))
c = receive('세진정밀', 'R021', 'SJ-2612B', 500, at(2, 10))
judge(c, 4, '습도 정확도 시험 50개 중 4개가 ±3%RH 규격을 넘음(+5~7%). 11월 SJ-2611B와 같은 증상.', at(2, 14))
c.action_return()
d = receive('한빛소재(주)', 'R023', False, 800, at(2, 11))
judge(d, 6, '체결부 폭 6개가 상한 +0.05mm 초과(+0.07~0.09).', at(2, 15))
d.concession_reason = '생산팀장 승인(12/2): 조립 시험 20개 체결력 이상 없음. 이번 입고분만 사용, 공급사에 금형 점검 요청.'
d.action_concession()
e = receive('동양부품상사', 'R022', 'PB-1203', 600, at(3, 9))

env.cr.commit()
print(f'demo_iqc ready: 수입검사 {env["iqc.inspection"].search_count([])}건(합격 2, 불합격·반품 1, 특채 1, 대기 1), '
      f'반품 {c.return_picking_id.name}')
