from odoo import models

from odoo.addons.account.models.chart_template import template

# l10n_kr 세금 이름(영문 약어) -> 한국어. TI=세금계산서, CR=현금영수증, ZR=영세율, TF=면세
TAX_NAMES_KO = {
    '10% TI': '10% 세금계산서',
    '10% CR': '10% 현금영수증',
    '10% Card': '10% 카드',
    '10% Other': '10% 기타',
    '0% TI ZR': '0% 영세율(세금계산서)',
    '0% TI TF': '면세(계산서)',
    '0% EX': '0% 수출',
}

# 견적서·청구서 PDF의 '세금' 칸에 찍히는 짧은 이름(invoice_label)
TAX_LABELS_KO = {
    'Tax Invoice': '세금계산서',
    'Tax Invoice (Zero-rated)': '세금계산서(영세율)',
    'Tax Invoice (Tax-free)': '계산서(면세)',
    'Tax Invoice (Fixed asset)': '세금계산서(고정자산)',
    'Cash Receipt': '현금영수증',
    'Card Sales': '카드 매출',
    'Card Purchase': '카드 매입',
    'Other Sales': '기타 매출',
    'Other Purchase': '기타 매입',
    'Zero-rated (Export)': '영세율(수출)',
}


class AccountChartTemplate(models.AbstractModel):
    _inherit = 'account.chart.template'

    @template('kr', 'res.company')
    def _get_kr_res_company(self):
        # l10n_kr 기본값은 '세금 포함 가격'. 국내 B2B 견적·세금계산서는 공급가액(부가세 별도) 기준이라 바꾼다.
        # 계정과목을 깔 때 정해야 한다(전표가 생긴 뒤에는 Odoo가 바꾸지 못하게 막음).
        data = super()._get_kr_res_company()
        for vals in data.values():
            vals['account_price_include'] = 'tax_excluded'
        return data

    def _post_load_data(self, template_code, company, template_data):
        res = super()._post_load_data(template_code, company, template_data)
        if template_code == 'kr':
            self.env['account.tax']._kr_ui_rename(company)
        return res


class AccountTax(models.Model):
    _inherit = 'account.tax'

    def _kr_ui_rename(self, company=None):
        # 영어 원문은 두고 한국어 번역만 넣는다(update_field_translations). with_context(lang=...)로 쓰면
        # 번역이 아직 없는 새 레코드에서는 영어 원문까지 한국어로 바뀌어서, 다시 돌릴 때 찾지 못했다.
        domain = [('company_id', '=', company.id)] if company else []
        for tax in self.with_context(active_test=False, lang='en_US').search(domain):
            for field, table in (('name', TAX_NAMES_KO), ('invoice_label', TAX_LABELS_KO)):
                ko = table.get(tax[field])
                if ko:
                    tax.update_field_translations(field, {'ko_KR': ko})
