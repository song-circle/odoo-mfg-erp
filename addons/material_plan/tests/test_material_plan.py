from odoo import Command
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

        # 확정 발주: RAW_A 6개 입고 예정
        cls.env['purchase.order'].create({
            'partner_id': cls.v1.id,
            'order_line': [Command.create({'product_id': cls.raw_a.id, 'product_qty': 6})],
        }).button_confirm()
        # 확정 수주 FG 10, 견적 상태 수주 FG 100(세지 않음)
        for qty, confirm in ((10, True), (100, False)):
            so = cls.env['sale.order'].create({
                'partner_id': cls.customer.id,
                'order_line': [Command.create({'product_id': cls.fg.id, 'product_uom_qty': qty})],
            })
            if confirm:
                so.action_confirm()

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
