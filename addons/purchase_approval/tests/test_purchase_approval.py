from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPurchaseApproval(TransactionCase):
    """결재선: 팀장(0원부터) → 공장장(100만 원부터) → 대표(1,000만 원부터).
    요청자·결재자는 구매 권한이 없는 일반 사용자다(현업이 품의를 쓰고 결재한다)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.requester = new_test_user(cls.env, 'pa_requester', groups='base.group_user')
        cls.lead = new_test_user(cls.env, 'pa_lead', groups='base.group_user')
        cls.plant = new_test_user(cls.env, 'pa_plant', groups='base.group_user')
        cls.ceo = new_test_user(cls.env, 'pa_ceo', groups='base.group_user')
        cls.deputy = new_test_user(cls.env, 'pa_deputy', groups='base.group_user')
        cls.buyer = new_test_user(cls.env, 'pa_buyer', groups='purchase.group_purchase_user')
        company = cls.env.company
        cls.env['pa.route.step'].search([('company_id', '=', company.id)]).unlink()
        for seq, name, user, amount in ((1, 'Team Lead', cls.lead, 0), (2, 'Plant Manager', cls.plant, 1_000_000),
                                        (3, 'CEO', cls.ceo, 10_000_000)):
            cls.env['pa.route.step'].create({'sequence': seq, 'name': name, 'user_id': user.id, 'min_amount': amount})
        cls.vendor_a = cls.env['res.partner'].create({'name': 'PA Vendor A'})
        cls.vendor_b = cls.env['res.partner'].create({'name': 'PA Vendor B'})
        cls.chip = cls.env['product.product'].create({'name': 'PA Chip', 'purchase_ok': True, 'standard_price': 900})
        cls.board = cls.env['product.product'].create({'name': 'PA Board', 'purchase_ok': True})

    def _request(self, lines, reason='Line 2 shortage'):
        """lines = [(품목, 수량, 단가, 공급사)]"""
        return self.env['pa.request'].with_user(self.requester).create({
            'reason': reason,
            'line_ids': [Command.create({'product_id': p.id, 'qty': q, 'price_unit': price, 'partner_id': v.id})
                         for p, q, price, v in lines],
        })

    def _roles(self, req):
        return req.current_step_ids.sorted('sequence').mapped('name')

    def test_route_by_amount(self):
        for amount, roles in ((500_000, ['Team Lead']), (1_000_000, ['Team Lead', 'Plant Manager']),
                              (12_000_000, ['Team Lead', 'Plant Manager', 'CEO'])):
            req = self._request([(self.chip, 1000, amount / 1000, self.vendor_a)])
            req.action_submit()
            self.assertEqual(self._roles(req), roles, amount)
            self.assertEqual(req.pending_user_id, self.lead)

    def test_approve_in_order_creates_rfqs(self):
        req = self._request([(self.chip, 2000, 1000, self.vendor_a), (self.board, 100, 10_000, self.vendor_b)])
        self.assertEqual(req.amount_total, 3_000_000)
        req.action_submit()
        self.assertEqual(req.activity_ids.user_id, self.lead, "첫 결재자에게 할 일")
        with self.assertRaises(UserError):
            req.with_user(self.plant).action_approve()  # 순서가 아님
        with self.assertRaises(UserError):
            req.with_user(self.requester).line_ids[0].qty = 3000  # 결재 중에는 못 고침

        req.with_user(self.lead).action_approve()
        self.assertEqual((req.state, req.pending_user_id), ('pending', self.plant))
        self.assertEqual(req.activity_ids.user_id, self.plant)
        self.assertEqual(self.env['pa.request'].with_user(self.plant).search([('can_approve', '=', True)]), req)
        self.assertFalse(self.env['pa.request'].with_user(self.lead).search([('can_approve', '=', True)]))

        req.with_user(self.plant).action_approve()
        self.assertEqual(req.state, 'approved')
        self.assertFalse(req.activity_ids)
        # 공급사마다 견적 요청 하나, 품의 단가 그대로
        self.assertEqual(req.purchase_count, 2)
        orders = req.sudo().purchase_ids
        self.assertEqual(orders.partner_id, self.vendor_a | self.vendor_b)
        po_a = orders.filtered(lambda o: o.partner_id == self.vendor_a)
        self.assertEqual((po_a.state, po_a.origin, po_a.amount_untaxed), ('draft', req.name, 2_000_000))
        self.assertEqual([(l.product_id, l.product_qty, l.price_unit) for l in po_a.order_line], [(self.chip, 2000, 1000)])

    def test_reject_and_resubmit(self):
        req = self._request([(self.chip, 2000, 1000, self.vendor_a)])
        req.action_submit()
        with self.assertRaises(UserError):
            req.with_user(self.lead).action_reject('  ')  # 사유 없음
        req.with_user(self.lead).action_reject('2,000개는 많음. 이번 달 소요만')
        self.assertEqual(req.state, 'rejected')
        self.assertEqual(req.current_step_ids.mapped('state'), ['rejected', 'skipped'])

        req.with_user(self.requester).line_ids.qty = 800  # 반려되면 고칠 수 있다
        req.with_user(self.requester).action_submit()
        self.assertEqual((req.round, self._roles(req)), (2, ['Team Lead']), "80만 원이라 팀장만")
        req.with_user(self.lead).action_approve()
        self.assertEqual(req.state, 'approved')
        # 1회차 이력이 남는다
        first = req.step_ids.filtered(lambda s: s.round == 1)
        self.assertEqual(first.filtered(lambda s: s.state == 'rejected').comment, '2,000개는 많음. 이번 달 소요만')

    def test_substitute(self):
        req = self._request([(self.chip, 100, 1000, self.vendor_a)])
        req.action_submit()
        with self.assertRaises(UserError):
            req.with_user(self.deputy).action_approve()
        # 팀장이 휴가 가면서 본인 설정에서 대결자를 지정
        today = fields.Date.context_today(self.lead)
        self.lead.with_user(self.lead).write({'pa_substitute_id': self.deputy.id,
                                              'pa_substitute_until': today - timedelta(days=1)})
        with self.assertRaises(UserError):
            req.with_user(self.deputy).action_approve()  # 기간이 지남
        self.lead.with_user(self.lead).pa_substitute_until = today + timedelta(days=3)
        self.assertEqual(self.env['pa.request'].with_user(self.deputy).search([('can_approve', '=', True)]), req)
        req.with_user(self.deputy).action_approve()
        step = req.current_step_ids
        self.assertEqual((step.user_id, step.acted_by, step.substitute), (self.lead, self.deputy, True))
        self.assertEqual(req.state, 'approved')

    def test_order_limit(self):
        self.env.company.pa_po_limit = 1_000_000

        def po(price, req=None):
            return self.env['purchase.order'].with_user(self.buyer).create({
                'partner_id': self.vendor_a.id, 'pa_request_id': req and req.id,
                'order_line': [Command.create({'product_id': self.chip.id, 'product_qty': 1000, 'price_unit': price})]})
        small = po(900)
        small.button_confirm()
        self.assertEqual(small.state, 'purchase', "한도 아래는 그대로")
        with self.assertRaises(UserError):
            po(1500).button_confirm()  # 품의 없음

        req = self._request([(self.chip, 1000, 1500, self.vendor_a)])
        req.action_submit()
        with self.assertRaises(UserError):
            po(1500, req).button_confirm()  # 결재 중
        req.with_user(self.lead).action_approve()
        req.with_user(self.plant).action_approve()
        rfq = req.sudo().purchase_ids.with_user(self.buyer)
        rfq.order_line.price_unit = 1600  # 승인 금액보다 올림
        with self.assertRaises(UserError):
            rfq.button_confirm()
        rfq.order_line.price_unit = 1450  # 깎으면 된다
        rfq.button_confirm()
        self.assertEqual(rfq.state, 'purchase')

    def test_cancel(self):
        req = self._request([(self.chip, 100, 1000, self.vendor_a)])
        req.action_submit()
        with self.assertRaises(UserError):
            req.with_user(self.lead).action_cancel()  # 요청자·구매 관리자만
        req.with_user(self.requester).action_cancel()
        self.assertEqual((req.state, req.current_step_ids.state, len(req.activity_ids)), ('cancel', 'skipped', 0))
        with self.assertRaises(UserError):
            req.with_user(self.lead).action_approve()
