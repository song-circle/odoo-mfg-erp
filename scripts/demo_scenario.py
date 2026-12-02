"""데모 DB에 화면 확인용 상황을 만든다(납기 지난 수주, 만기가 여러 구간인 미수 채권, 여신 한도).

실행(서버를 끈 상태 또는 켠 상태 모두 가능):
    ./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d erp --no-http < scripts/demo_scenario.py
"""
from datetime import timedelta

from odoo import Command, fields

today = fields.Date.context_today(env.user)  # noqa: F821 (odoo shell이 env를 넣어 줌)
company = env.company  # noqa: F821
company.account_use_credit_limit = True

# 1) 확정된 수주 몇 개에 지난 납기를 넣는다(재고 품목 라인이 있는 것만).
orders = env['sale.order'].search([('state', '=', 'sale')], order='id')  # noqa: F821
orders = orders.filtered(lambda o: any(l.product_id.type == 'consu' and l.product_uom_qty > l.qty_delivered for l in o.order_line))
for order, days in zip(orders, (25, 12, 3, -10)):
    order.commitment_date = fields.Datetime.now() - timedelta(days=days)

# 2) 만기가 다른 고객 송장(미수 채권)
Partner = env['res.partner']  # noqa: F821
product = env['product.product'].search([('sale_ok', '=', True), ('type', '=', 'consu')], limit=1)  # noqa: F821
cases = [('Gemini Furniture', 120, 4200), ('Ready Mat', 45, 1800), ('Lumber Inc', 10, 950), ('Ready Mat', -20, 2600), ('Gemini Furniture', 5, 700)]
for name, overdue_days, amount in cases:
    partner = Partner.search([('name', '=', name)], limit=1)
    assert partner, name
    inv = env['account.move'].create({  # noqa: F821
        'move_type': 'out_invoice',
        'partner_id': partner.id,
        'invoice_date': today - timedelta(days=overdue_days + 30),
        'invoice_payment_term_id': False,
        'invoice_date_due': today - timedelta(days=overdue_days),
        'invoice_line_ids': [Command.create({'product_id': product.id, 'quantity': 1, 'price_unit': amount, 'tax_ids': False})],
    })
    inv.action_post()

# 3) 여신 한도: Gemini Furniture는 이미 미수가 많아서 새 수주를 확정하면 막힌다.
Partner.search([('name', '=', 'Gemini Furniture')], limit=1).credit_limit = 5000
env.cr.commit()  # noqa: F821
print('demo scenario ready')
