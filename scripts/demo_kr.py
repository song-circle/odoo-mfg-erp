"""한국 회사 DB(erp_kr)에 영업 상황을 만든다. 이관 도구로 거래처·품목·재고·채권을 넣은 뒤에 실행.

    PYTHONUTF8=1 ./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d erp_kr --no-http < scripts/demo_kr.py

- 수주 10건: 납기가 지난 것, 곧 돌아오는 것, 부분 출하된 것
- 여신 한도에 걸리는 수주는 확정이 막혀 견적 상태로 남는다(order_watch)
- 출하된 수량은 청구서를 만들어 전기한다
"""
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import Form

now = fields.Datetime.now()
P = env['res.partner']  # noqa: F821 (odoo shell이 env를 넣어 줌)
item = {p.default_code: p for p in env['product.product'].search([('default_code', 'like', 'F00')])}  # noqa: F821


def cust(code):
    return env.ref(f'legacy.cust_{code}')  # noqa: F821


ORDERS = [
    # 고객, 납기(오늘 기준 일), [(품목, 수량)], 출하 비율
    ('C0001', -25, [('F002', 400), ('F004', 200)], 0.5),
    ('C0003', -14, [('F003', 150)], 0.0),
    ('C0006', -7, [('F006', 300), ('F001', 500)], 0.6),
    ('C0008', -3, [('F005', 250)], 1.0),
    ('C0010', 5, [('F002', 600)], 0.0),
    ('C0012', 12, [('F007', 80), ('F006', 120)], 0.0),
    ('C0002', -10, [('F004', 300)], 0.3),
    ('C0015', 20, [('F001', 1000)], 0.0),
    ('C0019', -2, [('F003', 90), ('F002', 60)], 0.0),
    ('C0021', 9, [('F005', 400)], 0.0),
]

made, blocked = 0, []
for code, due, lines, ship in ORDERS:
    so = env['sale.order'].create({  # noqa: F821
        'partner_id': cust(code).id,
        'user_id': env.ref('base.user_admin').id,  # noqa: F821  (셸은 시스템 계정이라 영업사원을 관리자로)
        'commitment_date': now + timedelta(days=due),
        'order_line': [Command.create({'product_id': item[c].id, 'product_uom_qty': q}) for c, q in lines],
    })
    try:
        so.action_confirm()
    except UserError:
        blocked.append(f'{so.name} {so.partner_id.name}')
        continue
    made += 1
    if ship:
        picking = so.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        for move in picking.move_ids:
            move.quantity = round(move.product_uom_qty * ship)
            move.picked = True
        res = picking.button_validate()
        if isinstance(res, dict) and res.get('res_model') == 'stock.backorder.confirmation':
            Form(env['stock.backorder.confirmation'].with_context(res['context'])).save().process()  # noqa: F821
        inv = so._create_invoices()
        inv.action_post()

env.cr.commit()  # noqa: F821
print(f'demo_kr ready: 확정 {made}건, 여신 한도로 막힘 {len(blocked)}건 {blocked}')
