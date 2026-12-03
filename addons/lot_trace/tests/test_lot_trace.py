from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestLotTrace(TransactionCase):
    """센서 칩(로트) → 센서 기판(로트) → 완제품(로트). 나사는 로트 관리를 하지 않는다.

    칩 로트 CA·CB 각 100개를 구매 입고.
    기판 S-1 50개 ← CA 50 / S-2 50개 ← CB 50 / S-3 40개 ← CA 20 + CB 20 (섞어서 투입)
    완제품 F-1 30 ← S-1 / F-2 30 ← S-2 / F-3 40 ← S-3 / F-4 20 ← S-1
    출하: 고객 A F-1 30, 고객 B F-2 20(5개 반품), 고객 C F-3 25
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids += cls.env.ref('stock.group_production_lot')
        cls.wh = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock = cls.wh.lot_stock_id
        cls.vendor = cls.env['res.partner'].create({'name': 'LT Chip Vendor'})
        cls.cust = {k: cls.env['res.partner'].create({'name': f'LT Customer {k}'}) for k in 'ABC'}

        def product(name, tracking='lot'):
            return cls.env['product.product'].create({'name': name, 'type': 'consu', 'is_storable': True, 'tracking': tracking})
        cls.chip, cls.board, cls.fg = product('LT Chip'), product('LT Board'), product('LT Sensor')
        cls.screw = product('LT Screw', 'none')
        for prod, lines in ((cls.board, [(cls.chip, 1), (cls.screw, 2)]), (cls.fg, [(cls.board, 1)])):
            cls.env['mrp.bom'].create({
                'product_tmpl_id': prod.product_tmpl_id.id, 'product_qty': 1, 'type': 'normal',
                'bom_line_ids': [Command.create({'product_id': p.id, 'product_qty': q}) for p, q in lines],
            })
        cls.env['stock.quant']._update_available_quantity(cls.screw, cls.stock, 1000)

        # 칩 구매 입고: 로트 둘
        cls.po = cls.env['purchase.order'].create({
            'partner_id': cls.vendor.id,
            'order_line': [Command.create({'product_id': cls.chip.id, 'product_qty': 200})],
        })
        cls.po.button_confirm()
        cls.lot = {}
        cls._done(cls.po.picking_ids, cls.chip, [('CA', 100), ('CB', 100)], create_lots=True)

        L = cls.lot
        cls._produce(cls.board, 'S-1', 50, [(cls.chip, L['CA'], 50)])
        cls._produce(cls.board, 'S-2', 50, [(cls.chip, L['CB'], 50)])
        cls._produce(cls.board, 'S-3', 40, [(cls.chip, L['CA'], 20), (cls.chip, L['CB'], 20)])
        cls._produce(cls.fg, 'F-1', 30, [(cls.board, L['S-1'], 30)])
        cls._produce(cls.fg, 'F-2', 30, [(cls.board, L['S-2'], 30)])
        cls._produce(cls.fg, 'F-3', 40, [(cls.board, L['S-3'], 40)])
        cls._produce(cls.fg, 'F-4', 20, [(cls.board, L['S-1'], 20)])

        cls.so = {}
        for k, lot, qty in (('A', 'F-1', 30), ('B', 'F-2', 20), ('C', 'F-3', 25)):
            so = cls.env['sale.order'].create({
                'partner_id': cls.cust[k].id,
                'order_line': [Command.create({'product_id': cls.fg.id, 'product_uom_qty': qty})],
            })
            so.action_confirm()
            cls._done(so.picking_ids, cls.fg, [(lot, qty)])
            cls.so[k] = so
        # 고객 B가 5개 반품
        wiz = cls.env['stock.return.picking'].with_context(
            active_id=cls.so['B'].picking_ids.id, active_model='stock.picking').create({})
        wiz.product_return_moves.quantity = 5
        ret = wiz._create_return()
        cls._done(ret, cls.fg, [('F-2', 5)])

    @classmethod
    def _done(cls, picking, product, lots, create_lots=False):
        move = picking.move_ids.filtered(lambda m: m.product_id == product)
        move.move_line_ids.unlink()
        for name, qty in lots:
            if create_lots:
                cls.lot[name] = cls.env['stock.lot'].create({'name': name, 'product_id': product.id})
            cls.env['stock.move.line'].create({
                'move_id': move.id, 'picking_id': picking.id, 'product_id': product.id,
                'product_uom_id': product.uom_id.id, 'lot_id': cls.lot[name].id, 'quantity': qty,
                'location_id': move.location_id.id, 'location_dest_id': move.location_dest_id.id,
            })
        move.picked = True
        picking._action_done()
        assert picking.state == 'done', picking.state

    @classmethod
    def _produce(cls, product, lot_name, qty, consume):
        mo = cls.env['mrp.production'].create({'product_id': product.id, 'product_qty': qty})
        mo.action_confirm()
        cls.lot[lot_name] = cls.env['stock.lot'].create({'name': lot_name, 'product_id': product.id})
        with Form(mo) as f:
            f.qty_producing = qty
            f.lot_producing_ids.set(cls.lot[lot_name])
        for move in mo.move_raw_ids:
            parts = [(lot, q) for p, lot, q in consume if p == move.product_id]
            if parts:
                move.move_line_ids.unlink()
                for lot, q in parts:
                    cls.env['stock.move.line'].create({
                        'move_id': move.id, 'product_id': move.product_id.id, 'product_uom_id': move.product_uom.id,
                        'lot_id': lot.id, 'quantity': q,
                        'location_id': move.location_id.id, 'location_dest_id': move.location_dest_id.id,
                    })
            else:
                move.quantity = move.product_uom_qty
            move.picked = True
        mo.button_mark_done()
        assert mo.state == 'done', mo.state

    def _case(self, *complaints):
        return self.env['lt.case'].create({'complaint_lot_ids': [Command.set([self.lot[n].id for n in complaints])]})

    def test_common_cause_of_two_complaints(self):
        case = self._case('F-2', 'F-3')
        self.assertTrue(case.name.startswith('QC/'))
        case.action_find_cause()
        rows = [(c.lot_id.name, c.level, c.complaint_count, c.in_all, c.used_in_count) for c in case.cause_ids]
        # 두 신고 로트 모두에 들어간 것은 칩 CB뿐 → 맨 위. CB로 만든 로트: S-2, S-3, F-2, F-3
        self.assertEqual(rows[0], ('CB', 2, 2, True, 4))
        # 나머지는 한쪽에만: S-2(F-2), S-3·CA(F-3). 로트 없는 나사는 후보에 없다
        self.assertEqual(sorted(r[0] for r in rows[1:]), ['CA', 'S-2', 'S-3'])
        self.assertFalse(any(r[3] for r in rows[1:]))
        cb = case.cause_ids[0]
        self.assertEqual((cb.vendor_id, cb.purchase_id), (self.vendor, self.po))

    def test_impact_customers_returns_and_stock(self):
        case = self._case('F-2', 'F-3')
        case.action_find_cause()
        case.cause_ids[0].action_use_as_cause()
        self.assertEqual(case.suspect_lot_id, self.lot['CB'])
        self.assertEqual(case.state, 'traced')

        aff = {a.lot_id.name: (a.level, a.shipped_qty, a.on_hand_qty) for a in case.affected_ids}
        self.assertEqual(aff, {
            'CB': (0, 0, 30),     # 100 - 50 - 20
            'S-2': (1, 0, 20),    # 50 - 30
            'S-3': (1, 0, 0),
            'F-2': (2, 15, 15),   # 30개 중 20 출하, 5 반품
            'F-3': (2, 25, 15),
        })
        ship = {(s.partner_id, s.lot_id.name): (s.qty, s.sale_id) for s in case.shipment_ids}
        self.assertEqual(ship, {
            (self.cust['B'], 'F-2'): (15, self.so['B']),
            (self.cust['C'], 'F-3'): (25, self.so['C']),
        })
        # 고객 A의 F-1은 CA만 썼으므로 대상이 아니다
        self.assertEqual((case.affected_lot_count, case.customer_count, case.stock_lot_count), (5, 2, 4))

    def test_quarantine_moves_affected_stock(self):
        case = self._case('F-2', 'F-3')
        case.suspect_lot_id = self.lot['CB']
        case.action_trace_impact()
        case.action_quarantine()
        picking = case.quarantine_picking_id
        self.assertEqual(case.state, 'quarantine')
        self.assertEqual(picking.state, 'assigned')
        moved = {(ml.lot_id.name, ml.quantity) for ml in picking.move_line_ids}
        self.assertEqual(moved, {('CB', 30), ('S-2', 20), ('F-2', 15), ('F-3', 15)})
        dest = picking.location_dest_id
        self.assertTrue(dest.lt_quarantine)
        self.assertFalse(dest._child_of(self.stock), "격리 위치는 재고(Stock) 밖이라 예약에 안 잡힌다")

        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        case.action_trace_impact()
        aff = {a.lot_id.name: (a.on_hand_qty, a.quarantine_qty) for a in case.affected_ids}
        self.assertEqual(aff['F-3'], (0, 15))
        self.assertEqual(case.stock_lot_count, 0)
        with self.assertRaises(UserError):
            case.action_quarantine()  # 옮길 것이 없다

    def test_reserved_stock_is_not_moved(self):
        # 고객 C가 F-3 10개를 더 주문, 출하에 예약된 상태
        so = self.env['sale.order'].create({
            'partner_id': self.cust['C'].id,
            'order_line': [Command.create({'product_id': self.fg.id, 'product_uom_qty': 10})],
        })
        so.action_confirm()
        reserved = so.picking_ids.move_line_ids.filtered(lambda ml: ml.lot_id == self.lot['F-3'])
        if not reserved:  # 다른 로트가 예약됐으면 F-3으로 바꾼다
            so.picking_ids.do_unreserve()
            so.picking_ids.move_ids.move_line_ids.unlink()
            self.env['stock.move.line'].create({
                'move_id': so.picking_ids.move_ids.id, 'picking_id': so.picking_ids.id, 'product_id': self.fg.id,
                'product_uom_id': self.fg.uom_id.id, 'lot_id': self.lot['F-3'].id, 'quantity': 10,
                'location_id': self.stock.id, 'location_dest_id': so.picking_ids.location_dest_id.id,
            })
        case = self._case('F-3')
        case.suspect_lot_id = self.lot['F-3']
        res = case.action_quarantine()
        self.assertEqual(res['params']['type'], 'warning')
        self.assertEqual(case.quarantine_picking_id.move_line_ids.quantity, 5)  # 15 중 예약 10 제외

    def test_open_case_from_lot(self):
        res = self.lot['F-2'].action_lt_open_case()
        case = self.env['lt.case'].browse(res['res_id'])
        self.assertEqual(case.complaint_lot_ids, self.lot['F-2'])

    def test_lot_without_components_is_reported(self):
        case = self._case('CA')  # 구매한 로트: 만든 적이 없다
        with self.assertRaises(UserError):
            case.action_find_cause()
