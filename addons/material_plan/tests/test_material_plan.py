from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMaterialPlan(TransactionCase):
    """완제품 FG ← 반제품 SEMI ← 원자재 RAW_A, RAW_B, 그리고 FG ← RAW_A, RAW_C.

    FG 1개   = SEMI 2 + RAW_A 3 + RAW_C 1
    SEMI 2개 = RAW_A 8 + RAW_B 2   (BOM을 2개 단위로 등록: 1개당 RAW_A 4, RAW_B 1)
    RAW_A는 두 단계에 쓰인다.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.env.user.tz = 'Asia/Seoul'  # UTC와 날짜가 갈리는 시간대에서 확인(한국 00~09시는 UTC로 전날)
        cls.Line = cls.env['mp.plan.line']
        cls.stock = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1).lot_stock_id
        cls.v1 = cls.env['res.partner'].create({'name': 'MP Vendor 1'})
        cls.v2 = cls.env['res.partner'].create({'name': 'MP Vendor 2'})
        cls.customer = cls.env['res.partner'].create({'name': 'MP Customer'})

        def product(code, sellers=()):
            return cls.env['product.product'].create({
                'name': code, 'default_code': code, 'type': 'consu', 'is_storable': True,
                'seller_ids': [Command.create({'partner_id': v.id, 'min_qty': m, 'delay': d}) for v, m, d in sellers],
            })
        cls.fg = product('MP-FG')
        cls.semi = product('MP-SEMI')
        cls.raw_a = product('MP-RAW-A', [(cls.v1, 0, 5)])
        cls.raw_b = product('MP-RAW-B', [(cls.v1, 50, 7)])
        cls.raw_c = product('MP-RAW-C', [(cls.v2, 0, 3)])

        def bom(prod, qty, lines):
            return cls.env['mrp.bom'].create({
                'product_tmpl_id': prod.product_tmpl_id.id, 'product_qty': qty, 'type': 'normal',
                'bom_line_ids': [Command.create({'product_id': p.id, 'product_qty': q}) for p, q in lines],
            })
        cls.bom_fg = bom(cls.fg, 1, [(cls.semi, 2), (cls.raw_a, 3), (cls.raw_c, 1)])
        cls.bom_semi = bom(cls.semi, 2, [(cls.raw_a, 8), (cls.raw_b, 2)])

        Quant = cls.env['stock.quant']
        Quant._update_available_quantity(cls.fg, cls.stock, 4)
        Quant._update_available_quantity(cls.semi, cls.stock, 5)
        Quant._update_available_quantity(cls.raw_a, cls.stock, 10)

        # 확정 발주: RAW_A 6개 오늘 입고 예정 (날짜 테스트에서 미룬다)
        cls.po = cls.env['purchase.order'].create({
            'partner_id': cls.v1.id,
            'order_line': [Command.create({'product_id': cls.raw_a.id, 'product_qty': 6,
                                           'date_planned': fields.Datetime.now()})],
        })
        cls.po.button_confirm()
        # 확정 수주 FG 10, 견적 상태 수주 FG 100(세지 않음)
        for qty, confirm in ((10, True), (100, False)):
            so = cls.env['sale.order'].create({
                'partner_id': cls.customer.id,
                'order_line': [Command.create({'product_id': cls.fg.id, 'product_uom_qty': qty})],
            })
            if confirm:
                so.action_confirm()
                cls.so = so

        cls.mine = cls.fg | cls.semi | cls.raw_a | cls.raw_b | cls.raw_c

    def _plan(self):
        lines = self.env['mp.plan.line']._mp_compute().filtered(lambda l: l.product_id in self.mine)
        return {l.product_id: l for l in lines}

    def test_net_requirements_level_by_level(self):
        plan = self._plan()
        fg, semi, a, b, c = (plan[p] for p in (self.fg, self.semi, self.raw_a, self.raw_b, self.raw_c))

        # FG: 수주 10 - 재고 4 = 6 만들기 (견적 100은 세지 않음)
        self.assertEqual((fg.level, fg.make_or_buy, fg.outgoing_qty, fg.shortage_qty, fg.suggested_qty),
                         (0, 'make', 10, 6, 6))
        # SEMI: FG 6 x 2 = 12 - 재고 5 = 7 만들기
        self.assertEqual((semi.level, semi.make_or_buy, semi.dependent_qty, semi.shortage_qty), (1, 'make', 12, 7))
        self.assertEqual(semi.bom_id, self.bom_semi)
        # RAW_A: FG 6 x 3 + SEMI 7 x 4 = 46 - 재고 10 - 입고 예정 6 = 30. 가장 깊은 단계(2)에서 한 번만 계산
        self.assertEqual((a.level, a.dependent_qty, a.incoming_qty, a.shortage_qty, a.suggested_qty),
                         (2, 46, 6, 30, 30))
        self.assertIn('MP-FG 18', a.needed_by)
        self.assertIn('MP-SEMI 28', a.needed_by)
        # RAW_B: SEMI 7 x 1 = 7 부족, 공급사 최소 주문 50
        self.assertEqual((b.shortage_qty, b.suggested_qty, b.vendor_id, b.lead_days), (7, 50, self.v1, 7))
        # RAW_C: FG 6 x 1
        self.assertEqual((c.level, c.shortage_qty, c.vendor_id), (1, 6, self.v2))

    def test_dates_lead_times_and_late_supply(self):
        """수주 납기 T+10, 제조 리드타임 FG 2일·SEMI 3일, RAW_A 확정 발주는 T+20에 들어온다."""
        today = fields.Date.context_today(self.env['mp.plan.line'])
        T = lambda n: today + timedelta(days=n)  # noqa: E731
        self.bom_fg.produce_delay = 2
        self.bom_semi.produce_delay = 3
        self.so.picking_ids.scheduled_date = self.Line._mp_utc(T(10))
        self.po.picking_ids.scheduled_date = self.Line._mp_utc(T(20))

        plan = self._plan()
        orders = lambda p: [(o.need_date, o.order_date, o.qty, o.late) for o in plan[p].order_ids.sorted('need_date')]  # noqa: E731
        # FG: T+10에 6개 필요 → T+8에 시작
        self.assertEqual(orders(self.fg), [(T(10), T(8), 6, False)])
        # SEMI: FG 시작일 T+8에 12개 필요, 재고 5 → 7개, T+5에 시작
        self.assertEqual(orders(self.semi), [(T(8), T(5), 7, False)])
        # RAW_A: T+5에 28(SEMI), T+8에 18(FG). 재고 10. T+20 입고분은 앞선 부족을 못 메운다 → 18 + 18
        self.assertEqual(orders(self.raw_a), [(T(5), T(0), 18, False), (T(8), T(3), 18, False)])
        self.assertEqual((plan[self.raw_a].shortage_qty, plan[self.raw_a].projected_qty), (36, -30))
        # RAW_B: T+5에 7개, 리드타임 7일 → 발주일 T-2, 이미 늦음. 최소 주문 50
        self.assertEqual(orders(self.raw_b), [(T(5), T(-2), 50, True)])
        self.assertTrue(plan[self.raw_b].late)
        self.assertEqual((plan[self.raw_b].first_need_date, plan[self.raw_b].order_by_date), (T(5), T(-2)))
        # RAW_C: FG 시작일 T+8에 6개, 리드타임 3일
        self.assertEqual(orders(self.raw_c), [(T(8), T(5), 6, False)])

        # 날짜대로 만들면(늦은 발주 포함) 다시 계산했을 때 남는 계획 오더가 없다
        self.env['mp.plan.line'].browse([l.id for l in plan.values()]).action_create_orders()
        mo_fg = self.env['mrp.production'].search([('product_id', '=', self.fg.id)])
        local = self.Line._mp_local_date
        self.assertEqual((local(mo_fg.date_start), local(mo_fg.date_finished)), (T(8), T(10)))
        rfq_b = self.env['purchase.order.line'].search([('product_id', '=', self.raw_b.id), ('order_id.state', '=', 'draft')])
        self.assertEqual(local(rfq_b.date_planned), T(5))
        plan = self._plan()
        self.assertFalse(sum((l.order_ids for l in plan.values()), self.env['mp.plan.order']))

    def test_past_due_demand_is_needed_today(self):
        today = fields.Date.context_today(self.env['mp.plan.line'])
        self.so.picking_ids.scheduled_date = self.Line._mp_utc(today - timedelta(days=7))
        fg = self._plan()[self.fg]
        self.assertEqual((fg.first_need_date, fg.shortage_qty), (today, 6))

    def test_create_orders_then_nothing_left(self):
        plan = self._plan()
        before_po = self.env['purchase.order'].search_count([])
        self.env['mp.plan.line'].browse([l.id for l in plan.values()]).action_create_orders()

        rfqs = self.env['purchase.order'].search([('order_line.product_id', 'in', self.mine.ids), ('state', '=', 'draft')])
        self.assertEqual(len(rfqs), 2, "공급사별로 하나씩")
        qty = {l.product_id: l.product_qty for l in rfqs.order_line}
        self.assertEqual(qty, {self.raw_a: 30, self.raw_b: 50, self.raw_c: 6})
        mos = self.env['mrp.production'].search([('product_id', 'in', (self.fg | self.semi).ids)])
        self.assertEqual({m.product_id: (m.product_qty, m.state) for m in mos},
                         {self.fg: (6, 'confirmed'), self.semi: (7, 'confirmed')})

        # 다시 계산하면 부족 없음: 제조 오더는 예측에, 견적 요청 초안은 '발주 요청 중'으로 잡힌다
        plan = self._plan()
        self.assertTrue(all(l.shortage_qty == 0 for l in plan.values()), {p.default_code: l.shortage_qty for p, l in plan.items()})
        self.assertEqual(plan[self.raw_b].rfq_qty, 50)

        # 한 번 더 눌러도 새 문서가 생기지 않는다
        self.env['mp.plan.line'].browse([l.id for l in plan.values()]).action_create_orders()
        self.assertEqual(self.env['purchase.order'].search_count([]), before_po + 2)
        self.assertEqual(self.env['mrp.production'].search_count([('product_id', 'in', (self.fg | self.semi).ids)]), 2)

    def test_buy_without_vendor_is_skipped(self):
        self.raw_c.seller_ids.unlink()
        plan = self._plan()
        res = self.env['mp.plan.line'].browse(plan[self.raw_c].id).action_create_orders()
        self.assertEqual(res['params']['type'], 'warning')
        self.assertIn('MP-RAW-C', res['params']['message'])
        self.assertFalse(self.env['purchase.order.line'].search([('product_id', '=', self.raw_c.id)]))

    def test_bom_loop_is_reported(self):
        # Odoo는 BOM 저장 때 순환을 막는다. SQL로 직접 넣은 이관 데이터 같은 경우를 대비해 계산에서도 한 번 더 막는다.
        loop = {self.fg.id: {self.semi.id: 2}, self.semi.id: {self.raw_a.id: 4}, self.raw_a.id: {self.fg.id: 1}}
        with self.assertRaisesRegex(UserError, 'MP-RAW-A'):
            self.env['mp.plan.line']._mp_low_level_order([self.raw_b.id], loop)
