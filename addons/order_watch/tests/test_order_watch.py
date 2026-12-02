from datetime import date, datetime

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from odoo.addons.sale.tests.common import TestSaleCommon


@tagged('post_install', '-at_install')
class TestOrderWatch(TestSaleCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.product = cls.company_data['product_delivery_no']
        cls.override = cls.env.ref('order_watch.group_credit_override')
        cls.env.user.group_ids -= cls.override

    def _order(self, qty=10, price=100.0, due=None):
        return self.env['sale.order'].create({
            'partner_id': self.partner_a.id,
            'commitment_date': due,
            'order_line': [Command.create({
                'product_id': self.product.id,
                'product_uom_qty': qty,
                'price_unit': price,
                'tax_ids': False,
            })],
        })

    def _deliver(self, order, qty):
        picking = order.picking_ids
        picking.move_ids.quantity = qty
        picking.move_ids.picked = True
        res = picking.button_validate()
        if isinstance(res, dict) and res.get('res_model') == 'stock.backorder.confirmation':
            Form(self.env['stock.backorder.confirmation'].with_context(res['context'])).save().process()

    # 납기 지연 ---------------------------------------------------------

    def test_remaining_qty_and_days_late(self):
        order = self._order(qty=10, due=datetime(2026, 11, 10, 9, 0))
        order.action_confirm()
        self._deliver(order, 4)
        line = order.order_line

        self.assertEqual(line.qty_delivered, 4)
        self.assertEqual(line.ow_remaining_qty, 6)
        self.assertEqual(line.ow_due_date, date(2026, 11, 10))

        late = line.with_context(ow_today=date(2026, 11, 30))
        self.assertEqual(late.ow_days_late, 20)
        self.assertTrue(late.ow_is_late)
        found = self.env['sale.order.line'].with_context(ow_today=date(2026, 11, 30)).search(
            [('ow_is_late', '=', True), ('id', '=', line.id)])
        self.assertEqual(found, line)

        early = line.with_context(ow_today=date(2026, 11, 5))
        self.assertEqual(early.ow_days_late, 0)
        self.assertFalse(early.ow_is_late)

    def test_fully_delivered_is_not_late(self):
        order = self._order(qty=5, due=datetime(2026, 11, 10, 9, 0))
        order.action_confirm()
        self._deliver(order, 5)
        line = order.order_line.with_context(ow_today=date(2026, 11, 30))
        self.assertEqual(line.ow_remaining_qty, 0)
        self.assertFalse(line.ow_is_late)

    def test_no_due_date_is_not_late(self):
        order = self._order(qty=5)
        order.action_confirm()
        line = order.order_line.with_context(ow_today=date(2026, 11, 30))
        self.assertFalse(line.ow_due_date)
        self.assertFalse(line.ow_is_late)

    # 여신 한도 ---------------------------------------------------------

    def test_credit_limit_blocks_confirmation(self):
        self.env.company.account_use_credit_limit = True
        self.partner_a.credit_limit = 1000.0

        self._order(qty=1, price=600.0).action_confirm()  # 600 <= 1000

        second = self._order(qty=1, price=500.0)  # 600 + 500 > 1000
        with self.assertRaisesRegex(UserError, '1,100'):  # 600 + 500, 화면 언어와 상관없이 합계로 확인
            second.action_confirm()
        self.assertEqual(second.state, 'draft')

    def test_credit_limit_override_group(self):
        self.env.company.account_use_credit_limit = True
        self.partner_a.credit_limit = 1000.0
        self.env.user.group_ids += self.override

        order = self._order(qty=1, price=5000.0)
        order.action_confirm()
        self.assertEqual(order.state, 'sale')

    def test_credit_limit_off_by_setting(self):
        self.env.company.account_use_credit_limit = False
        self.partner_a.credit_limit = 1000.0
        order = self._order(qty=1, price=5000.0)
        order.action_confirm()
        self.assertEqual(order.state, 'sale')

    # 채권 연령 ---------------------------------------------------------

    def test_ar_aging_buckets(self):
        old = self._invoice(1000.0, due=date(2026, 1, 1))
        future = self._invoice(300.0, due=date(2099, 1, 1))

        Aging = self.env['ow.ar.aging']
        old_row = Aging.search([('move_id', '=', old.id)])
        self.assertEqual(len(old_row), 1)
        self.assertAlmostEqual(old_row.residual, old.amount_residual)
        self.assertAlmostEqual(old_row.d90_plus, old.amount_residual)  # 2026-01-01 만기, 90일 넘게 지남
        self.assertEqual(old_row.not_due, 0)

        future_row = Aging.search([('move_id', '=', future.id)])
        self.assertAlmostEqual(future_row.not_due, future.amount_residual)
        self.assertEqual(future_row.d90_plus, 0)

    def test_ar_aging_excludes_settled(self):
        # 대변 전표로 전액 상계(역분개)되면 남은 금액이 0이라 보고서에서 빠진다.
        inv = self._invoice(1000.0, due=date(2026, 1, 1))
        inv._reverse_moves(cancel=True)
        self.assertEqual(inv.amount_residual, 0)
        self.assertFalse(self.env['ow.ar.aging'].search([('move_id', '=', inv.id)]))

    def _invoice(self, amount, due):
        inv = self.init_invoice('out_invoice', partner=self.partner_a, invoice_date='2026-01-01', amounts=[amount])
        inv.write({'invoice_payment_term_id': False, 'invoice_date_due': due})
        inv.action_post()
        self.assertEqual(inv.line_ids.filtered('date_maturity').mapped('date_maturity'), [due])
        return inv
