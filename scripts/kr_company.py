"""새 DB의 회사를 한국 회사로 바꾼다(회계 모듈 설치 전에 실행해야 한국 계정과목이 자동으로 깔린다).

    PYTHONUTF8=1 ./venv/Scripts/python.exe odoo/odoo-bin shell -c odoo.conf -d erp_kr --no-http < scripts/kr_company.py
회사 이름·주소는 가상이다.
"""
krw = env.ref('base.KRW')  # noqa: F821 (odoo shell이 env를 넣어 줌)
krw.active = True
company = env.ref('base.main_company')  # noqa: F821
company.write({
    'name': '다솜전자부품(주)',
    'country_id': env.ref('base.kr').id,  # noqa: F821
    'currency_id': krw.id,
    'city': '서울특별시',
    'street': '가상로 1',
    'phone': '02-000-0000',
})
company.partner_id.lang = 'ko_KR'
admin = env.ref('base.user_admin')  # noqa: F821
admin.write({'name': '관리자', 'lang': 'ko_KR', 'tz': 'Asia/Seoul'})
env['res.lang']._activate_lang('ko_KR')  # noqa: F821
env.cr.commit()  # noqa: F821
print('kr company ready', company.name, company.currency_id.name, company.country_id.code)
