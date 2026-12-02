from . import models


def _post_init(env):
    # 사업자등록번호 라벨(국가별 '세금 ID' 이름)
    kr = env.ref('base.kr')
    kr.with_context(lang='en_US').vat_label = 'Business Reg. No.'
    kr.with_context(lang='ko_KR').vat_label = '사업자등록번호'
    # 계정과목이 이미 깔린 DB에 나중에 설치하는 경우: 세금 이름만 바꾼다.
    # (가격 기준은 전표가 있으면 Odoo가 못 바꾸게 하므로 손대지 않는다. 새 DB는 chart_template.py에서 처리)
    env['account.tax']._kr_ui_rename()
