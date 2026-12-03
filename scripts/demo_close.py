"""한국 회사 DB(erp_kr)의 10월·11월 재고를 월 마감한다. 다른 데모 스크립트를 모두 돌린 뒤 실행.

    PYTHONUTF8=1 ./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d erp_kr --no-http < scripts/demo_close.py

- 10월: 이관 기초 재고(10월 31일자)가 들어온 달. 첫 마감이라 기초 0, 입고 = 이관 재고
- 11월: 차량용 제품군의 구매·생산·판매. 기초는 10월 마감 기말.
  가공비(노무비 + 제조경비) 9,300,000원을 제조 오더 7건에 표준 공수로 나눈다(mfg_cost).
  기판 S004 3분/개 × 1,100개 + 모듈 F009 6분/개 × 1,000개 = 9,300분 → 분당 1,000원
마감한 뒤에는 11월 30일 이전 날짜로 재고 이동을 넣거나 바꿀 수 없다.
"""
from datetime import date

env = env(user=env.ref('base.user_admin'), context=dict(env.context, lang='ko_KR', tz='Asia/Seoul'))  # noqa: F821
Close = env['sl.period.close']
if Close.search_count([]):
    print('demo_close: 이미 있음. 건너뜀')
    raise SystemExit
# 표준 공수(분/개): 기판은 SMT 실장·검사, 모듈은 조립·최종 검사
for code, minutes in (('S004', 3), ('F009', 6)):
    env['product.product'].search([('default_code', '=', code)]).mc_minutes = minutes
for month, conversion in ((date(2026, 10, 1), 0), (date(2026, 11, 1), 9_300_000)):
    c = Close.close_month(month, values={'conversion_cost': conversion})
    print(f'demo_close: {month:%Y-%m} 기말 {c.closing_value:,.0f}원, Odoo 평가 {c.odoo_value:,.0f}원, 차이 {c.diff_value:,.0f}원, 제조 오더 원가 {len(c.production_cost_ids)}건')
env.cr.commit()
print('demo_close ready: 2026-10, 2026-11 마감')
