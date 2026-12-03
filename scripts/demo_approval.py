"""한국 회사 DB(erp_kr)에 구매 품의·결재 이력을 만든다. 다른 데모 스크립트를 모두 돌린 뒤 실행.

    PYTHONUTF8=1 ./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d erp_kr --no-http < scripts/demo_approval.py

결재선: 생산팀장(0원부터) → 공장장(100만 원부터) → 대표(1,000만 원부터). 대표는 관리자(admin) 계정이라
admin으로 들어가면 '결재할 품의'에 대표 차례 한 건, 공장장 대결 한 건이 보인다.
사람(가상): 김민수(생산관리, 품의 작성), 박지훈(생산팀장), 이정호(공장장, 출장 중이라 대표가 대결)
- PR/2026/0001 센서 칩 2,000개 504만 원: 팀장 → 공장장 승인 → 세진정밀 견적 요청
- PR/2026/0002 센서 PCB: 3,000개로 올렸다가 팀장 반려("12월 소요는 1,500개") → 1,500개로 재상신 → 팀장 승인 → 공장장 차례(대결 가능)
- PR/2026/0003 케이스 ABS 4,000개 1,200만 원: 팀장·공장장 승인 → 대표 차례
발주 1백만 원 이상은 승인된 품의가 있어야 확정할 수 있게 한다(이미 확정된 발주는 그대로).
"""
from datetime import date, timedelta

from odoo import Command

env = env(user=env.ref('base.user_admin'), context=dict(env.context, lang='ko_KR', tz='Asia/Seoul'))  # noqa: F821
if env['pa.request'].search_count([]):
    print('demo_approval: 이미 있음. 건너뜀')
    raise SystemExit

Users = env['res.users'].with_context(no_reset_password=True)


def user(login, name):
    return Users.create({'login': login, 'name': name, 'password': login + '1234', 'lang': 'ko_KR',
                         'tz': 'Asia/Seoul', 'group_ids': [Command.set([env.ref('base.group_user').id])]})


minsu = user('minsu', '김민수')
jihoon = user('jihoon', '박지훈')
jungho = user('jungho', '이정호')
admin = env.user
for seq, role, approver, amount in ((1, '생산팀장', jihoon, 0), (2, '공장장', jungho, 1_000_000),
                                     (3, '대표', admin, 10_000_000)):
    env['pa.route.step'].create({'sequence': seq, 'name': role, 'user_id': approver.id, 'min_amount': amount})
env.company.pa_po_limit = 1_000_000
# 공장장 출장(12/10까지): 대표가 대결
jungho.write({'pa_substitute_id': admin.id, 'pa_substitute_until': date(2026, 12, 10)})

Product = env['product.product']


def request(day, reason, lines):
    req = env['pa.request'].with_user(minsu).create({
        'date_request': date(2026, 12, day), 'reason': reason,
        'line_ids': [Command.create({
            'product_id': (p := Product.search([('default_code', '=', code)], limit=1)).id, 'qty': qty,
            'price_unit': p.seller_ids[:1].price, 'partner_id': p.seller_ids[:1].partner_id.id,
            'date_needed': date(2026, 12, day) + timedelta(days=14)}) for code, qty in lines],
    })
    req.action_submit()
    return req


r1 = request(1, '12월 차량용 센서 모듈 생산분. 현재고 100개, 12월 소요 1,900개', [('R021', 2000)])
r1.with_user(jihoon).action_approve()
r1.with_user(jungho).action_approve()

r2 = request(2, '차량용 기판 PCB. 1월 물량까지 미리', [('R022', 3000)])
r2.with_user(jihoon).action_reject('12월 소요는 1,500개입니다. 1월분은 1월 계획 확정 뒤에 따로 올려 주세요.')
r2.with_user(minsu).write({'reason': '차량용 기판 PCB 12월 소요분'})
r2.line_ids.with_user(minsu).qty = 1500
r2.with_user(minsu).action_submit()
r2.with_user(jihoon).action_approve()

r3 = request(3, '신규 수주(센서 모듈 케이스) 대비 선행 구매. 세진정밀 단가 3,000원 유지 조건', [('R018', 4000)])
r3.with_user(jihoon).action_approve()
r3.with_user(jungho).action_approve()

env.cr.commit()
print(f'demo_approval ready: {r1.name} 승인({", ".join(r1.sudo().purchase_ids.mapped("name"))}), '
      f'{r2.name} 반려 후 재상신 → {r2.pending_user_id.name} 차례, {r3.name} {r3.pending_user_id.name} 차례')
