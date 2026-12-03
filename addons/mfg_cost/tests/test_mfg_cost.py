from datetime import date, datetime

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMfgCost(TransactionCase):
    """부품 A·B → 반제품 S(A 1 + B 2, 표준 공수 2분) → 완제품 F(S 1 + B 1, 3분). 날짜는 한국 시간.

    2/2 A 100개 12,000원(개당 120, 표준원가 100), B 300개 15,000원(개당 50)
    2/10 S 100개 생산, 2/15 F 60개 생산, 3/3 F 10개 생산(기간 밖)
    품목 코드 순서는 A, B, F, S라서 코드 순으로 계산하면 F가 S보다 먼저 온다(순서 테스트).
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tz='Asia/Seoul'))
        cls.stock = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1).lot_stock_id

        def product(code, price, minutes=0):
            return cls.env['product.product'].create({
                'name': f'MC {code}', 'default_code': f'MC-{code}', 'type': 'consu', 'is_storable': True,
                'standard_price': price, 'mc_minutes': minutes})
        cls.a, cls.b = product('A', 100), product('B', 50)
        cls.s, cls.f = product('S', 300, 2), product('F', 1000, 3)
        for parent, parts in ((cls.s, [(cls.a, 1), (cls.b, 2)]), (cls.f, [(cls.s, 1), (cls.b, 1)])):
            cls.env['mrp.bom'].create({
                'product_tmpl_id': parent.product_tmpl_id.id, 'product_qty': 1,
                'bom_line_ids': [Command.create({'product_id': p.id, 'product_qty': q}) for p, q in parts]})

        supplier = cls.env.ref('stock.stock_location_suppliers')
        for prod, qty, value in ((cls.a, 100, 12_000), (cls.b, 300, 15_000)):
            move = cls.env['stock.move'].create({
                'product_id': prod.id, 'product_uom_qty': qty, 'product_uom': prod.uom_id.id,
                'location_id': supplier.id, 'location_dest_id': cls.stock.id})
            move._action_confirm()
            move.quantity = qty
            move.picked = True
            move._action_done()
            move.date = datetime(2026, 2, 1, 16)  # 한국 2/2 01:00
            move.value = value
        cls.mo_s = cls._produce(cls.s, 100, datetime(2026, 2, 10, 1))
        cls.mo_f = cls._produce(cls.f, 60, datetime(2026, 2, 15, 1))
        cls.mo_march = cls._produce(cls.f, 10, datetime(2026, 3, 3, 1))

    @classmethod
    def _produce(cls, product, qty, when):
        mo = cls.env['mrp.production'].create({'product_id': product.id, 'product_qty': qty})
        mo.action_confirm()
        with Form(mo) as f:
            f.qty_producing = qty
        for move in mo.move_raw_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        mo.button_mark_done()
        assert mo.state == 'done', mo.state
        (mo.move_raw_ids | mo.move_finished_ids).write({'date': when})
        return mo

    def _close(self, conversion=38_000):
        return self.env['sl.period.close'].close_month(date(2026, 2, 1), values={'conversion_cost': conversion})

    def _line(self, close, product):
        return close.line_ids.filtered(lambda line: line.product_id == product)

    def test_actual_cost_bottom_up(self):
        close = self._close()
        self.assertEqual(close.conversion_cost, 38_000)
        costs = {c.production_id: c for c in close.production_cost_ids}
        self.assertEqual(set(costs), {self.mo_s, self.mo_f}, "3월 생산은 빠진다")

        # 가공비 38,000원을 공수 200분(S 100 × 2) : 180분(F 60 × 3)으로 나눈다
        s = costs[self.mo_s]
        self.assertEqual((s.minutes, s.material_cost, s.conversion_cost, s.total_cost, s.unit_cost),
                         (200, 100 * 120 + 200 * 50, 20_000, 42_000, 420))
        self.assertEqual({(l.product_id, l.qty, l.unit_cost, l.value) for l in s.line_ids},
                         {(self.a, 100, 120, 12_000), (self.b, 200, 50, 10_000)})
        # 완제품 재료비의 S 단가는 이번 달 실제원가 420원(표준원가 300원이 아님)
        f = costs[self.mo_f]
        self.assertEqual((f.material_cost, f.conversion_cost, f.total_cost, f.unit_cost),
                         (60 * 420 + 60 * 50, 18_000, 46_200, 770))
        self.assertEqual(f.odoo_value, sum(self.mo_f.move_finished_ids.mapped('value')))
        self.assertEqual(f.variance, 46_200 - f.odoo_value)

        # 마감 줄: 생산 입고 금액이 실제원가로 바뀐다
        sl = self._line(close, self.s)
        self.assertEqual((sl.in_qty, sl.in_value, sl.avg_cost, sl.out_qty, sl.out_value, sl.closing_value),
                         (100, 42_000, 420, 60, 25_200, 16_800))
        fl = self._line(close, self.f)
        self.assertEqual((fl.in_qty, fl.in_value, fl.closing_qty, fl.closing_value), (60, 46_200, 60, 46_200))
        self.assertEqual(fl.odoo_value, 60 * 1000)
        bl = self._line(close, self.b)
        self.assertEqual((bl.avg_cost, bl.out_qty, bl.out_value), (50, 260, 13_000))

    def test_without_conversion_cost(self):
        close = self._close(conversion=0)
        f = close.production_cost_ids.filtered(lambda c: c.production_id == self.mo_f)
        # S 단가 = 재료비만 22,000 / 100 = 220
        self.assertEqual((f.material_cost, f.conversion_cost, f.unit_cost), (60 * 220 + 60 * 50, 0, 270))

    def test_conversion_needs_standard_minutes(self):
        (self.s | self.f).mc_minutes = 0
        with self.assertRaises(UserError):
            self._close()

    def test_wizard_and_reopen(self):
        wizard = self.env['sl.period.close.wizard'].create({'month': date(2026, 2, 1), 'conversion_cost': 38_000})
        close = self.env['sl.period.close'].browse(wizard.action_close()['res_id'])
        self.assertEqual((close.conversion_cost, close.production_count), (38_000, 2))
        costs = close.production_cost_ids
        close.action_reopen()
        self.assertFalse(costs.exists(), "마감을 취소하면 원가 계산서도 지운다")
