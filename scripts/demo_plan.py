"""한국 회사 DB(erp_kr)에 자재 소요 계획용 데이터를 넣는다. demo_kr.py(수주) 다음에 실행.

    PYTHONUTF8=1 ./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d erp_kr --no-http < scripts/demo_plan.py

- 공급사 3곳(가상)과 원자재별 최소 주문 수량·리드타임
- R016 온습도 센서 칩은 공급사를 일부러 비워 둔다(발주 만들기에서 '공급사 없음'으로 걸러지는지 보기)
- 구리선 1.0mm(R004) 확정 발주 2000개(입고 예정). 그래도 모자란 280개가 최소 주문 1000개로 올라가는 것을 보여 준다.
  입고가 필요일보다 일러서 재일정 메시지에 '미룸'으로 나온다
- PCB 필터 보드(R012) 확정 발주 1000개, 45일 뒤 입고. 필요일보다 늦어서 '앞당김'으로 나온다
- 큰 수주 2건(F006 8000, F003 6000): 반제품·원자재까지 부족이 내려가게
- 제조 리드타임: 완제품 3일, 반제품 2일
- 마지막에 자재 소요 계획을 한 번 계산해 둔다
"""
from datetime import timedelta

from odoo import Command, fields

Partner = env['res.partner']  # noqa: F821 (odoo shell이 env를 넣어 줌)
Product = env['product.product']  # noqa: F821
kr = env.ref('base.kr')  # noqa: F821

VENDORS = {
    # 공급사: [(품목, 최소 주문, 리드타임 일)]
    '한빛소재(주)': [('R001', 500, 14), ('R002', 500, 14), ('R003', 1000, 10), ('R004', 1000, 10)],
    '동양부품상사': [('R005', 1000, 7), ('R006', 1000, 7), ('R007', 2000, 7), ('R008', 500, 5), ('R009', 500, 5),
                ('R010', 200, 21), ('R011', 200, 21), ('R012', 100, 30), ('R013', 100, 5), ('R015', 200, 14)],
    '세진정밀': [('R014', 50, 3), ('R017', 300, 10), ('R018', 500, 10), ('R019', 5000, 3), ('R020', 1000, 7)],
}


def vendor(name):
    return Partner.search([('name', '=', name)], limit=1) or Partner.create(
        {'name': name, 'is_company': True, 'country_id': kr.id, 'supplier_rank': 1})


for name, items in VENDORS.items():
    v = vendor(name)
    for code, min_qty, delay in items:
        p = Product.search([('default_code', '=', code)], limit=1)
        if not p.seller_ids.filtered(lambda s: s.partner_id == v):
            p.write({'seller_ids': [Command.create({
                'partner_id': v.id, 'min_qty': min_qty, 'delay': delay, 'price': p.standard_price})]})

# 제조 리드타임: 완제품 3일, 반제품 2일
for bom in env['mrp.bom'].search([]):  # noqa: F821
    bom.produce_delay = 3 if (bom.product_tmpl_id.default_code or '').startswith('F') else 2

copper = Product.search([('default_code', '=', 'R004')], limit=1)
if not env['purchase.order.line'].search([('product_id', '=', copper.id), ('order_id.state', '=', 'purchase')]):  # noqa: F821
    po = env['purchase.order'].create({  # noqa: F821
        'partner_id': vendor('한빛소재(주)').id,
        'date_planned': fields.Datetime.now() + timedelta(days=5),
        'order_line': [Command.create({'product_id': copper.id, 'product_qty': 2000})],
    })
    po.button_confirm()

# PCB 필터 보드(R012) 확정 발주 1000개가 45일 뒤에야 들어온다. 필요일(반제품·완제품 시작일)보다 늦어서
# 재일정 메시지에 '앞당김'으로 나오고, 새 계획 오더는 그 1000개를 뺀 나머지만 제안된다.
pcb = Product.search([('default_code', '=', 'R012')], limit=1)
if not env['purchase.order.line'].search([('product_id', '=', pcb.id), ('order_id.state', '=', 'purchase')]):  # noqa: F821
    po = env['purchase.order'].create({  # noqa: F821
        'partner_id': vendor('동양부품상사').id,
        'order_line': [Command.create({'product_id': pcb.id, 'product_qty': 1000,
                                       'date_planned': fields.Datetime.now() + timedelta(days=45)})],
    })
    po.button_confirm()

# 큰 수주 2건: 완제품 재고로 모자라서 반제품·원자재까지 부족이 내려간다.
# R012 PCB 필터 보드는 F003에 직접, F006에는 S003을 거쳐 들어가서 두 단계에서 소요가 모인다.
no_limit = Partner.search([('customer_rank', '>', 0)]).filtered(lambda p: not p.credit_limit)[:2]
for cust, code, qty in ((no_limit[0], 'F006', 8000), (no_limit[1], 'F003', 6000)):
    p = Product.search([('default_code', '=', code)], limit=1)
    if env['sale.order.line'].search([('product_id', '=', p.id), ('product_uom_qty', '=', qty)]):  # noqa: F821
        continue
    env['sale.order'].create({  # noqa: F821
        'partner_id': cust.id,
        'user_id': env.ref('base.user_admin').id,  # noqa: F821
        'commitment_date': fields.Datetime.now() + timedelta(days=30),
        'order_line': [Command.create({'product_id': p.id, 'product_uom_qty': qty})],
    }).action_confirm()

admin = env.ref('base.user_admin')  # noqa: F821  (화면에서 누른 것처럼 관리자 시간대로 계산)
lines = env['mp.plan.line'].with_user(admin).with_context(tz=admin.tz)._mp_compute()  # noqa: F821
env.cr.commit()  # noqa: F821
print(f'demo_plan ready: 계획 {len(lines)}줄, 부족 {len(lines.filtered(lambda l: l.shortage_qty > 0))}줄, '
      f'계획 오더 {len(lines.order_ids)}건(늦음 {len(lines.order_ids.filtered("late"))}건), '
      f'재일정 메시지 {len(lines.reschedule_ids)}건')
