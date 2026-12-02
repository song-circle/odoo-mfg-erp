from odoo.tests import TransactionCase, tagged

from odoo.addons.kr_ui.models.res_partner import format_brn


@tagged('post_install', '-at_install')
class TestKrUi(TransactionCase):

    def test_format_brn(self):
        self.assertEqual(format_brn('1234567890'), '123-45-67890')
        self.assertEqual(format_brn('123-45-67890'), '123-45-67890')
        self.assertEqual(format_brn('123 45 67890'), '123-45-67890')
        self.assertEqual(format_brn('12345'), '12345')          # 10자리가 아니면 그대로
        self.assertEqual(format_brn('DE123456789'), 'DE123456789')

    def test_partner_vat_formatted_for_korea(self):
        kr = self.env.ref('base.kr')
        p = self.env['res.partner'].create({'name': '테스트전자', 'country_id': kr.id, 'vat': '1234567890'})
        self.assertEqual(p.vat, '123-45-67890')
        p.vat = '9876543210'
        self.assertEqual(p.vat, '987-65-43210')

    def test_foreign_partner_vat_untouched(self):
        de = self.env.ref('base.de')
        p = self.env['res.partner'].create({'name': 'GmbH', 'country_id': de.id, 'vat': '1234567890'})
        self.assertEqual(p.vat, '1234567890')

    def test_korean_label(self):
        self.assertEqual(self.env.ref('base.kr').with_context(lang='ko_KR').vat_label, '사업자등록번호')

    def test_kr_company_prices_exclude_vat_and_tax_names(self):
        company = self.env['res.company'].search([('chart_template', '=', 'kr')], limit=1)
        if not company:
            self.skipTest('한국 계정과목 회사 없음')
        self.assertEqual(company.account_price_include, 'tax_excluded')
        names = self.env['account.tax'].with_context(lang='ko_KR').search([('company_id', '=', company.id)]).mapped('name')
        self.assertIn('10% 세금계산서', names)
        labels = self.env['account.tax'].with_context(lang='ko_KR').search([('company_id', '=', company.id)]).mapped('invoice_label')
        self.assertIn('세금계산서', labels)
        # 영어 원문은 그대로 남아야 한다
        en = self.env['account.tax'].with_context(lang='en_US').search([('company_id', '=', company.id)]).mapped('name')
        self.assertIn('10% TI', en)
