"""한국 회사 DB(erp_kr)에 로트 추적용 이력을 만든다. demo_kr.py 다음에 실행.

    PYTHONUTF8=1 ./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d erp_kr --no-http < scripts/demo_lots.py

차량용 제품군만 로트를 관리한다고 가정한다(자동차 부품은 로트 추적이 납품 조건인 경우가 많다).
기존 품목·재고는 건드리지 않는다. 자재 소요 계획 데모 숫자가 바뀌지 않게 부품도 따로 둔다.

- 센서 칩 R021(로트) 두 로트 SJ-2611A·SJ-2611B, PCB R022(로트) 한 로트 PB-1105를 구매 입고(11월 10일)
- 기판 S004: S4-1118 ← 칩 A / S4-1119 ← 칩 B / S4-1120 ← 칩 A 100 + B 200 (섞어서 투입)
- 완제품 F009: F9-1121 ← S4-1118 / F9-1122 ← S4-1119 / F9-1124 ← S4-1120 / F9-1125 ← S4-1118
- 출하: 고객 셋. 한 고객이 F9-1122를 20개 반품(습도 값이 높게 나옴)
- 품질 조사 한 건(초안): 불량 신고 로트 F9-1122, F9-1124. '공통 원인 찾기'를 누르면 칩 SJ-2611B가 맨 위에 나온다
"""
from datetime import datetime

from odoo import Command, fields
from odoo.tests import Form

Product = env['product.product']  # noqa: F821 (odoo shell이 env를 넣어 줌)
if Product.search([('default_code', '=', 'F009')]):
    print('demo_lots: 이미 있음(F009). 건너뜀')
    raise SystemExit

env['res.config.settings'].create({  # noqa: F821
    'group_stock_production_lot': True,
    'group_stock_multi_locations': True,  # 격리 위치를 보려면 필요
}).execute()

wh = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)  # noqa: F821
stock = wh.lot_stock_id
lot = {}


def vendor(name):
    return env['res.partner'].search([('name', '=', name)], limit=1)  # noqa: F821


def product(code, name, tracking, price, seller=None, buy_price=None):
    return Product.create({
        'default_code': code, 'name': name, 'type': 'consu', 'is_storable': True, 'tracking': tracking,
        'list_price': price, 'standard_price': price * 0.6,
        'seller_ids': [Command.create({'partner_id': seller.id, 'min_qty': 100, 'delay': 14, 'price': buy_price or price * 0.6})]
        if seller else [],
    })


def at(month, day, hour=10):
    """한국 시간 → DB(UTC)"""
    return datetime(2026, month, day, hour - 9)


def backdate(moves, when):
    moves.write({'date': when})
    moves.move_line_ids.write({'date': when})
    moves.picking_id.filtered(lambda p: p.state == 'done').write({'date_done': when, 'scheduled_date': when})


def done(picking, prod, parts, when, create_lots=False):
    move = picking.move_ids.filtered(lambda m: m.product_id == prod)
    move.move_line_ids.unlink()
    for name, qty in parts:
        if create_lots:
            lot[name] = env['stock.lot'].create({'name': name, 'product_id': prod.id})  # noqa: F821
        env['stock.move.line'].create({  # noqa: F821
            'move_id': move.id, 'picking_id': picking.id, 'product_id': prod.id, 'product_uom_id': prod.uom_id.id,
            'lot_id': lot[name].id, 'quantity': qty,
            'location_id': move.location_id.id, 'location_dest_id': move.location_dest_id.id,
        })
    move.picked = True
    picking._action_done()
    backdate(move, when)


def produce(prod, lot_name, qty, consume, when):
    mo = env['mrp.production'].create({'product_id': prod.id, 'product_qty': qty, 'date_start': when})  # noqa: F821
    mo.action_confirm()
    lot[lot_name] = env['stock.lot'].create({'name': lot_name, 'product_id': prod.id})  # noqa: F821
    with Form(mo) as f:
        f.qty_producing = qty
        f.lot_producing_ids.set(lot[lot_name])
    for move in mo.move_raw_ids:
        parts = [(lot[n], q) for p, n, q in consume if p == move.product_id]
        if parts:
            move.move_line_ids.unlink()
            for lt, q in parts:
                env['stock.move.line'].create({  # noqa: F821
                    'move_id': move.id, 'product_id': move.product_id.id, 'product_uom_id': move.product_uom.id,
                    'lot_id': lt.id, 'quantity': q,
                    'location_id': move.location_id.id, 'location_dest_id': move.location_dest_id.id,
                })
        else:
            move.quantity = move.product_uom_qty
        move.picked = True
    mo.button_mark_done()
    backdate(mo.move_raw_ids | mo.move_finished_ids, when)
    # 완료된 제조 오더는 날짜를 ORM으로 못 바꾼다(데모용으로 SQL)
    env.cr.execute('UPDATE mrp_production SET date_start = %s, date_finished = %s WHERE id = %s', (when, when, mo.id))  # noqa: F821
    mo.invalidate_recordset(['date_start', 'date_finished'])


chip = product('R021', '온습도 센서 칩(차량용)', 'lot', 4200, vendor('세진정밀'))
# PCB는 11월에 단가가 올라 표준원가(1,080원)보다 비싸게 산다 → 월 마감 총평균 단가와 Odoo 표준원가 평가에 차이가 생긴다
pcb = product('R022', '센서 PCB(차량용)', 'lot', 1800, vendor('동양부품상사'), buy_price=1170)
housing = product('R023', '커넥터 하우징(차량용)', 'none', 900)
board = product('S004', '센서 모듈 기판(차량용)', 'lot', 9000)
module = product('F009', '차량용 환경 센서 모듈', 'lot', 24000)
for prod, lines in ((board, [(chip, 1), (pcb, 1)]), (module, [(board, 1), (housing, 1)])):
    env['mrp.bom'].create({  # noqa: F821
        'product_tmpl_id': prod.product_tmpl_id.id, 'product_qty': 1, 'type': 'normal', 'produce_delay': 2,
        'bom_line_ids': [Command.create({'product_id': p.id, 'product_qty': q}) for p, q in lines],
    })
# 하우징은 로트 관리를 안 하므로 재고 조정으로 넣는다(재고 수불부에 기초가 보이게 이동을 남긴다)
env['stock.quant'].with_context(inventory_mode=True).create({  # noqa: F821
    'product_id': housing.id, 'location_id': stock.id, 'inventory_quantity': 2000}).action_apply_inventory()
backdate(env['stock.move'].search([('product_id', '=', housing.id), ('is_inventory', '=', True)]), at(11, 10))  # noqa: F821

for prod, parts in ((chip, [('SJ-2611A', 600), ('SJ-2611B', 600)]), (pcb, [('PB-1105', 1200)])):
    po = env['purchase.order'].create({  # noqa: F821
        'partner_id': prod.seller_ids.partner_id.id,
        'order_line': [Command.create({'product_id': prod.id, 'product_qty': sum(q for _n, q in parts)})],
    })
    po.button_confirm()
    done(po.picking_ids, prod, parts, at(11, 10), create_lots=True)

produce(board, 'S4-1118', 400, [(chip, 'SJ-2611A', 400), (pcb, 'PB-1105', 400)], at(11, 18))
produce(board, 'S4-1119', 400, [(chip, 'SJ-2611B', 400), (pcb, 'PB-1105', 400)], at(11, 19))
produce(board, 'S4-1120', 300, [(chip, 'SJ-2611A', 100), (chip, 'SJ-2611B', 200), (pcb, 'PB-1105', 300)], at(11, 20))
produce(module, 'F9-1121', 300, [(board, 'S4-1118', 300)], at(11, 21))
produce(module, 'F9-1122', 300, [(board, 'S4-1119', 300)], at(11, 22))
produce(module, 'F9-1124', 300, [(board, 'S4-1120', 300)], at(11, 24))
produce(module, 'F9-1125', 100, [(board, 'S4-1118', 100)], at(11, 25))

cust = {c: env.ref(f'legacy.cust_{c}') for c in ('C0020', 'C0015', 'C0021')}  # noqa: F821
deliveries = [('C0020', 'F9-1121', 300, at(11, 25)), ('C0015', 'F9-1122', 200, at(11, 26)),
              ('C0021', 'F9-1124', 250, at(11, 28)), ('C0015', 'F9-1124', 50, at(11, 29))]
for code, lot_name, qty, when in deliveries:
    so = env['sale.order'].create({  # noqa: F821
        'partner_id': cust[code].id,
        'user_id': env.ref('base.user_admin').id,  # noqa: F821
        'commitment_date': when,
        'order_line': [Command.create({'product_id': module.id, 'product_uom_qty': qty})],
    })
    so.action_confirm()
    done(so.picking_ids, module, [(lot_name, qty)], when)
    so.write({'date_order': when})

# C0015가 F9-1122 20개 반품
first = env['sale.order.line'].search([('order_id.partner_id', '=', cust['C0015'].id), ('product_id', '=', module.id)],  # noqa: F821
                                      order='id', limit=1).order_id.picking_ids
wiz = env['stock.return.picking'].with_context(active_id=first.id, active_model='stock.picking').create({})  # noqa: F821
wiz.product_return_moves.quantity = 20
done(wiz._create_return(), module, [('F9-1122', 20)], at(12, 1))

case = env['lt.case'].create({  # noqa: F821
    'complaint_lot_ids': [Command.set([lot['F9-1122'].id, lot['F9-1124'].id])],
    'note': '두 고객(C0015, C0021)이 습도 값이 실제보다 8~12% 높게 나온다고 신고. C0015는 20개 반품.',
})
env.cr.commit()  # noqa: F821
print(f'demo_lots ready: 로트 {len(lot)}개, 출하 {len(deliveries)}건, 반품 1건, 품질 조사 {case.name}(초안)')
