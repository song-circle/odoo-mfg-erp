from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.incoming_qc.models.incoming_qc import sampling_plan


@tagged('post_install', '-at_install')
class TestIncomingQc(TransactionCase):
    """칩(로트, AQL 1.0, 검사 대상), 나사(로트 없음, AQL 2.5, 검사 대상), 케이스(검사 안 함)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids += cls.env.ref('stock.group_production_lot')
        cls.wh = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock = cls.wh.lot_stock_id
        cls.vendor = cls.env['res.partner'].create({'name': 'IQC Vendor A'})
        cls.vendor_b = cls.env['res.partner'].create({'name': 'IQC Vendor B'})

        def product(name, tracking, iqc, aql='1.0'):
            return cls.env['product.product'].create({
                'name': name, 'type': 'consu', 'is_storable': True, 'tracking': tracking,
                'iqc_required': iqc, 'iqc_aql': aql, 'standard_price': 100})
        cls.chip = product('IQC Chip', 'lot', True)
        cls.screw = product('IQC Screw', 'none', True, '2.5')
        cls.case = product('IQC Case', 'none', False)

    def _receive(self, vendor, lines):
        """lines = [(품목, [(로트 이름 또는 None, 수량)])]"""
        po = self.env['purchase.order'].create({
            'partner_id': vendor.id,
            'order_line': [Command.create({'product_id': p.id, 'product_qty': sum(q for _n, q in parts)})
                           for p, parts in lines],
        })
        po.button_confirm()
        picking = po.picking_ids
        for product, parts in lines:
            move = picking.move_ids.filtered(lambda m: m.product_id == product)
            move.move_line_ids.unlink()
            for name, qty in parts:
                lot = self.env['stock.lot'].create({'name': name, 'product_id': product.id}) if name else False
                self.env['stock.move.line'].create({
                    'move_id': move.id, 'picking_id': picking.id, 'product_id': product.id,
                    'product_uom_id': product.uom_id.id, 'lot_id': lot and lot.id, 'quantity': qty,
                    'location_id': move.location_id.id, 'location_dest_id': move.location_dest_id.id,
                })
            move.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        return picking

    def _qty(self, product, location):
        return sum(self.env['stock.quant'].search([('product_id', '=', product.id), ('location_id', '=', location.id)])
                   .mapped('quantity'))

    def _loc(self, kind):
        return self.env['iqc.inspection']._iqc_location(self.wh, kind)

    def test_sampling_plan(self):
        self.assertEqual(sampling_plan(1000, '1.0'), ('J', 80, 2, 3))
        self.assertEqual(sampling_plan(1000, '0.65'), ('J', 80, 1, 2))
        self.assertEqual(sampling_plan(500, '2.5'), ('H', 50, 3, 4))
        self.assertEqual(sampling_plan(200, '4.0'), ('G', 32, 3, 4))
        # 화살표 칸: 로트 20개(C)는 AQL 1.0 계획이 없어서 아래 계획(13개, Ac 0)을 쓴다
        self.assertEqual(sampling_plan(20, '1.0'), ('C', 13, 0, 1))
        # 0 1과 1 2 사이의 ↓ 칸: 아래 줄 계획을 쓴다(샘플 크기가 문자보다 커진다)
        self.assertEqual(sampling_plan(200, '1.0'), ('G', 50, 1, 2))
        self.assertEqual(sampling_plan(400, '0.65'), ('H', 80, 1, 2))
        self.assertEqual(sampling_plan(60, '2.5'), ('E', 20, 1, 2))
        self.assertEqual(sampling_plan(40, '4.0'), ('D', 13, 1, 2))
        # 샘플 20개 계획인데 로트가 10개면 전수 검사
        self.assertEqual(sampling_plan(10, '0.65'), ('B', 10, 0, 1))

    def test_receipt_waits_in_hold(self):
        picking = self._receive(self.vendor, [(self.chip, [('C-A', 600), ('C-B', 400)]), (self.case, [(None, 50)])])
        insp = picking.iqc_inspection_ids
        self.assertEqual(len(insp), 1, "검사 대상 품목만, 품목당 한 건")
        self.assertEqual((insp.product_id, insp.partner_id, insp.purchase_id), (self.chip, self.vendor, picking.purchase_id))
        self.assertEqual(sorted(insp.lot_ids.mapped('name')), ['C-A', 'C-B'])
        self.assertEqual((insp.qty, insp.code_letter, insp.sample_size, insp.accept_no, insp.reject_no),
                         (1000, 'J', 80, 2, 3))
        hold = self._loc('hold')
        self.assertEqual(self._qty(self.chip, hold), 1000)
        self.assertEqual(self._qty(self.chip, self.stock), 0)
        self.assertEqual(self._qty(self.case, self.stock), 50, "검사 안 하는 품목은 그대로 재고로")
        self.assertFalse(hold._child_of(self.stock), "검사 대기는 재고 밖이라 예약에 안 잡힌다")
        self.assertEqual(self.chip.with_context(location=self.stock.id).free_qty, 0)

    def test_accept(self):
        insp = self._receive(self.vendor, [(self.chip, [('C-A', 600), ('C-B', 400)])]).iqc_inspection_ids
        insp.defect_qty = 2  # Ac 2 이하
        insp.action_judge()
        self.assertEqual(insp.state, 'accepted')
        self.assertEqual(self._qty(self.chip, self.stock), 1000)
        self.assertEqual(self._qty(self.chip, self._loc('hold')), 0)
        self.assertEqual(insp.decided_by, self.env.user)
        with self.assertRaises(UserError):
            insp.action_judge()

    def test_reject_and_return(self):
        receipt = self._receive(self.vendor, [(self.chip, [('C-A', 600), ('C-B', 400)])])
        insp = receipt.iqc_inspection_ids
        insp.defect_qty = 3  # Re 3 이상
        insp.action_judge()
        self.assertEqual(insp.state, 'rejected')
        reject = self._loc('reject')
        self.assertEqual(self._qty(self.chip, reject), 1000)
        self.assertEqual(self._qty(self.chip, self.stock), 0)

        insp.action_return()
        ret = insp.return_picking_id
        self.assertEqual(insp.state, 'returned')
        self.assertEqual((ret.partner_id, ret.location_id, ret.location_dest_id), (self.vendor, reject, receipt.location_id))
        self.assertEqual({(ml.lot_id.name, ml.quantity) for ml in ret.move_line_ids}, {('C-A', 600), ('C-B', 400)})
        ret.button_validate()
        self.assertEqual(ret.state, 'done')
        self.assertEqual(self._qty(self.chip, reject), 0)

    def test_concession_needs_manager_and_reason(self):
        insp = self._receive(self.vendor, [(self.chip, [('C-A', 1000)])]).iqc_inspection_ids
        insp.defect_qty = 5
        insp.action_judge()
        clerk = new_test_user(self.env, 'iqc_clerk', groups='stock.group_stock_user')
        with self.assertRaises(UserError):
            insp.with_user(clerk).action_concession()
        with self.assertRaises(UserError):
            insp.action_concession()  # 사유 없음
        insp.concession_reason = '생산팀장 승인: 라인에서 전수 선별 후 사용'
        insp.action_concession()
        self.assertEqual(insp.state, 'concession')
        self.assertEqual(self._qty(self.chip, self.stock), 1000)

    def test_untracked_receipts_are_kept_apart(self):
        first = self._receive(self.vendor, [(self.screw, [(None, 100)])]).iqc_inspection_ids
        self._receive(self.vendor, [(self.screw, [(None, 100)])])
        hold = self._loc('hold')
        self.assertEqual(self._qty(self.screw, hold), 200)
        first.action_judge()  # 불량 0
        self.assertEqual(self._qty(self.screw, self.stock), 100, "첫 입고분만 재고로")
        self.assertEqual(self._qty(self.screw, hold), 100)

    def test_vendor_stat(self):
        a1 = self._receive(self.vendor, [(self.chip, [('C-A', 1000)])]).iqc_inspection_ids   # 샘플 80
        a1.defect_qty = 1
        a1.action_judge()
        a2 = self._receive(self.vendor, [(self.screw, [(None, 100)])]).iqc_inspection_ids   # 샘플 20, Ac 1
        a2.defect_qty = 2
        a2.action_judge()
        self._receive(self.vendor_b, [(self.screw, [(None, 100)])])  # 대기
        self.env.flush_all()
        stat = {s.partner_id: s for s in self.env['iqc.vendor.stat'].search([
            ('partner_id', 'in', (self.vendor | self.vendor_b).ids)])}
        a = stat[self.vendor]
        self.assertEqual((a.inspection_count, a.rejected_count, a.reject_rate, a.sample_qty, a.defect_qty, a.ppm),
                         (2, 1, 50.0, 100, 3, 30000))
        b = stat[self.vendor_b]
        self.assertEqual((b.inspection_count, b.pending_count, b.ppm), (0, 1, 0))
