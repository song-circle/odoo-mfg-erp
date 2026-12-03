from datetime import date, datetime

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestStockLedger(TransactionCase):
    """한 품목(표준원가 1,000원)의 1~3월 이력. 날짜는 한국 시간 기준이고 DB에는 UTC로 들어간다.

    1/10 재고 조정 +100(기초)
    2/1 01:00(한국) 구매 입고 50  ← UTC로는 1/31 16:00. 2월로 잡혀야 한다
    2/5 생산 투입 30, 2/6 생산 입고 20, 2/10 판매 출고 40, 2/12 고객 반품 5
    2/15 재고 → 선반(같은 창고 안 이동, 수불 아님) 10, 2/20 폐기·조정 3
    3/2 판매 출고 7(기간 밖)
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tz='Asia/Seoul'))
        cls.wh = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock = cls.wh.lot_stock_id
        cls.shelf = cls.env['stock.location'].create({'name': 'SL Shelf', 'location_id': cls.stock.id})
        cls.categ = cls.env['product.category'].create({'name': 'SL Parts'})
        cls.other_categ = cls.env['product.category'].create({'name': 'SL Other'})

        def product(name, categ):
            return cls.env['product.product'].create({
                'name': name, 'type': 'consu', 'is_storable': True, 'categ_id': categ.id, 'standard_price': 1000})
        cls.part = product('SL Part', cls.categ)
        cls.loose = product('SL Loose', cls.other_categ)

        loc = {
            'supplier': cls.env.ref('stock.stock_location_suppliers'),
            'customer': cls.env.ref('stock.stock_location_customers'),
            'production': cls.part.property_stock_production,
            'inventory': cls.part.property_stock_inventory,
            'stock': cls.stock, 'shelf': cls.shelf,
        }
        cls.moves = {}
        for key, src, dst, qty, when in (
            ('opening', 'inventory', 'stock', 100, datetime(2026, 1, 10, 1)),
            ('purchase', 'supplier', 'stock', 50, datetime(2026, 1, 31, 16)),
            ('used', 'stock', 'production', 30, datetime(2026, 2, 5, 1)),
            ('produced', 'production', 'stock', 20, datetime(2026, 2, 6, 1)),
            ('sale', 'stock', 'customer', 40, datetime(2026, 2, 10, 1)),
            ('return', 'customer', 'stock', 5, datetime(2026, 2, 12, 1)),
            ('internal', 'stock', 'shelf', 10, datetime(2026, 2, 15, 1)),
            ('scrap', 'stock', 'inventory', 3, datetime(2026, 2, 20, 1)),
            ('march', 'stock', 'customer', 7, datetime(2026, 3, 2, 1)),
        ):
            move = cls.env['stock.move'].create({
                'product_id': cls.part.id, 'product_uom_qty': qty, 'product_uom': cls.part.uom_id.id,
                'location_id': loc[src].id, 'location_dest_id': loc[dst].id,
            })
            move._action_confirm()
            move._action_assign()
            move.quantity = qty
            move.picked = True
            move._action_done()
            assert move.state == 'done', move.state
            move.date = when
            cls.moves[key] = move
        # 구매 입고는 발주 단가 1,200원(표준원가 1,000원과 다르게)
        cls.moves['purchase'].value = 60_000

    def _ledger(self, **kw):
        ledger = self.env['sl.ledger'].create({'date_from': date(2026, 2, 1), 'date_to': date(2026, 2, 28), **kw})
        ledger.action_compute()
        return ledger

    def _row(self, ledger, product):
        return ledger.line_ids.filtered(lambda line: line.product_id == product)

    def test_february(self):
        line = self._row(self._ledger(), self.part)
        got = {f: line[f] for f in ['opening_qty', 'in_purchase', 'in_production', 'in_return', 'in_other',
                                    'out_sale', 'out_production', 'out_other', 'closing_qty', 'onhand_qty', 'diff_qty']}
        self.assertEqual(got, {
            'opening_qty': 100, 'in_purchase': 50, 'in_production': 20, 'in_return': 5, 'in_other': 0,
            'out_sale': 40, 'out_production': 30, 'out_other': 3,
            'closing_qty': 102, 'onhand_qty': 102, 'diff_qty': 0,
        })
        # 금액은 이동 금액 그대로: 구매 50 × 1,200 + 생산 20 × 1,000 + 반품 5 × 1,000, 출고는 표준원가 1,000
        self.assertEqual((line.opening_value, line.in_value, line.out_value, line.closing_value),
                         (100_000, 85_000, 73_000, 112_000))

    def test_month_boundary_uses_user_timezone(self):
        # 한국 1/31 하루만 보면 구매 입고(한국 2/1 01:00)는 없어야 한다
        line = self._row(self._ledger(date_from=date(2026, 1, 31), date_to=date(2026, 1, 31)), self.part)
        self.assertEqual((line.opening_qty, line.in_purchase, line.closing_qty), (100, 0, 100))

    def test_january_closing_is_february_opening(self):
        jan = self._row(self._ledger(date_from=date(2026, 1, 1), date_to=date(2026, 1, 31)), self.part)
        feb = self._row(self._ledger(), self.part)
        self.assertEqual((jan.closing_qty, jan.closing_value), (feb.opening_qty, feb.opening_value))

    def test_stock_changed_without_move_shows_difference(self):
        quant = self.env['stock.quant']
        quant._update_available_quantity(self.part, self.stock, 4)   # 이동 없이 수량만 바뀜
        quant._update_available_quantity(self.loose, self.stock, 9)  # 이동이 하나도 없는 품목
        ledger = self._ledger()
        self.assertEqual(self._row(ledger, self.part).diff_qty, 4)
        loose = self._row(ledger, self.loose)
        self.assertEqual((loose.closing_qty, loose.onhand_qty, loose.diff_qty), (0, 9, 9))

    def test_filters_and_drill_down(self):
        self.env['stock.quant']._update_available_quantity(self.loose, self.stock, 9)
        ledger = self._ledger(warehouse_id=self.wh.id, categ_id=self.categ.id)
        self.assertEqual(ledger.line_ids.product_id, self.part)
        self.assertEqual(self._row(ledger, self.part).closing_qty, 102)
        # 근거 이동 줄: 2월에 창고 경계를 넘은 6건. 같은 창고 안 이동(선반)은 없다
        action = ledger.line_ids.action_open_moves()
        lines = self.env['stock.move.line'].search(action['domain'])
        expected = ('purchase', 'used', 'produced', 'sale', 'return', 'scrap')
        self.assertEqual(lines.move_id, self.env['stock.move'].union(*(self.moves[k] for k in expected)))

    def test_pdf(self):
        ledger = self._ledger()
        html = self.env['ir.actions.report']._render_qweb_html('stock_ledger.action_report_stock_ledger', ledger.ids)[0]
        self.assertIn(b'SL Part', html)
        self.assertIn(b'112,000', html)

    # 월 마감 -------------------------------------------------------------------
    def test_close_uses_monthly_total_average(self):
        Close = self.env['sl.period.close']
        jan = Close.close_month(date(2026, 1, 1))
        self.assertEqual(jan.date_end, date(2026, 1, 31))
        j = jan.line_ids.filtered(lambda l: l.product_id == self.part)
        self.assertEqual((j.opening_qty, j.in_qty, j.closing_qty, j.closing_value), (0, 100, 100, 100_000))

        feb = Close.close_month(date(2026, 2, 1))
        f = feb.line_ids.filtered(lambda l: l.product_id == self.part)
        # 기초는 1월 마감 기말, 입고 75개 85,000원 → 총평균 (100,000 + 85,000) / 175
        self.assertEqual((f.opening_qty, f.opening_value, f.in_qty, f.in_value), (100, 100_000, 75, 85_000))
        self.assertAlmostEqual(f.avg_cost, 185_000 / 175, delta=0.005)  # 단가 소수 둘째 자리 저장
        self.assertEqual(f.out_qty, 73)
        self.assertAlmostEqual(f.out_value, 73 * 185_000 / 175, delta=0.01)
        self.assertEqual(f.closing_qty, 102)
        self.assertAlmostEqual(f.closing_value, 185_000 - f.out_value, delta=0.001)
        # Odoo(표준원가)는 102 × 1,000. 차이는 회계에서 재고 평가 조정으로
        self.assertEqual(f.odoo_value, 102_000)
        self.assertAlmostEqual(f.diff_value, 102_000 - f.closing_value, delta=0.001)

    def test_close_order_and_reopen(self):
        Close = self.env['sl.period.close']
        with self.assertRaises(UserError):
            Close.close_month(date(2100, 1, 1))  # 아직 안 끝난 달
        Close.close_month(date(2026, 1, 1))
        with self.assertRaises(UserError):
            Close.close_month(date(2026, 3, 1))  # 2월을 건너뜀
        with self.assertRaises(UserError):
            Close.close_month(date(2026, 1, 1))  # 이미 마감
        feb = Close.close_month(date(2026, 2, 1))
        jan = Close.search([('month', '=', date(2026, 1, 1))])
        with self.assertRaises(UserError):
            jan.action_reopen()  # 마지막 마감부터
        feb.action_reopen()
        self.assertEqual(Close._lock_date(self.env.company), date(2026, 1, 31))
        clerk = new_test_user(self.env, 'sl_clerk', groups='stock.group_stock_user')
        with self.assertRaises(UserError):
            Close.with_user(clerk).close_month(date(2026, 2, 1))

    def test_closed_month_is_locked(self):
        self.env['sl.period.close'].close_month(date(2026, 1, 1))
        self.env['sl.period.close'].close_month(date(2026, 2, 1))
        with self.assertRaises(UserError):
            self.moves['march'].date = datetime(2026, 2, 27, 1)   # 마감한 달로 옮기기
        with self.assertRaises(UserError):
            self.moves['sale'].date = datetime(2026, 3, 5, 1)     # 마감한 달의 이동 날짜 바꾸기
        # 한국 3월 1일 08:00(UTC 2월 28일 23:00)은 3월이라 된다
        self.moves['march'].date = datetime(2026, 2, 28, 23)
