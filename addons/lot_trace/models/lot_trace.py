from collections import defaultdict

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare


class StockLocation(models.Model):
    _inherit = 'stock.location'

    lt_quarantine = fields.Boolean(
        'Quarantine', help="Holds lots under a quality case. It sits outside the warehouse stock, "
                           "so nothing here is reserved for deliveries or manufacturing.")


class StockLot(models.Model):
    _inherit = 'stock.lot'

    def action_lt_open_case(self):
        """로트 화면에서 바로 품질 조사를 연다. 이 로트를 불량 신고 로트로 넣는다."""
        case = self.env['lt.case'].create({'complaint_lot_ids': [Command.set(self.ids)]})
        return case._lt_form_action()


class LtCase(models.Model):
    """품질 조사 한 건: 불량 신고 로트 → 공통 원인 로트 → 영향 범위(로트·고객·재고) → 격리.

    추적은 Odoo가 제조 오더 완료 때 남기는 연결을 따라간다. 완성품 이동 줄의 consume_line_ids가 그 제조에
    투입된 부품 이동 줄이고, 부품 쪽에서는 produce_line_ids가 반대 방향이다. 로트를 관리하지 않는 품목에서는
    줄은 이어져도 로트가 없어 추적이 끊긴다.
    """
    _name = 'lt.case'
    _description = 'Lot Trace Case'
    _order = 'id desc'

    name = fields.Char(required=True, readonly=True, copy=False, default=lambda self: _('New'))
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    state = fields.Selection([('draft', 'Draft'), ('traced', 'Traced'), ('quarantine', 'Quarantine Requested')],
                             default='draft', readonly=True, copy=False)
    complaint_lot_ids = fields.Many2many(
        'stock.lot', 'lt_case_complaint_lot_rel', 'case_id', 'lot_id', 'Complaint Lots',
        help="Lots of the finished products customers reported as defective.")
    suspect_lot_id = fields.Many2one(
        'stock.lot', 'Suspect Lot', help="The lot believed to cause the defect. Pick one from the cause candidates or enter it.")
    suspect_product_id = fields.Many2one(related='suspect_lot_id.product_id')
    note = fields.Text('Notes')
    cause_ids = fields.One2many('lt.case.cause', 'case_id', 'Cause Candidates', readonly=True)
    affected_ids = fields.One2many('lt.case.affected', 'case_id', 'Affected Lots', readonly=True)
    shipment_ids = fields.One2many('lt.case.shipment', 'case_id', 'Shipped To', readonly=True)
    affected_lot_count = fields.Integer('Affected Lot Count', readonly=True)
    customer_count = fields.Integer('Customers', readonly=True)
    stock_lot_count = fields.Integer('Lots in Stock', readonly=True, help="Affected lots still on hand outside quarantine.")
    quarantine_picking_id = fields.Many2one('stock.picking', 'Quarantine Transfer', readonly=True, copy=False)
    traced_at = fields.Datetime('Traced At', readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('lt.case') or _('New')
        return super().create(vals_list)

    def _lt_form_action(self):
        return {'type': 'ir.actions.act_window', 'res_model': 'lt.case', 'res_id': self.id,
                'view_mode': 'form', 'views': [(False, 'form')]}

    # 추적 ------------------------------------------------------------------

    @api.model
    def _lt_done_lines(self, lots, domain):
        return self.env['stock.move.line'].search(
            [('lot_id', 'in', lots.ids), ('state', '=', 'done')] + domain)

    @api.model
    def _lt_components(self, lot):
        """lot을 만든 제조 오더를 따라 내려가며 들어간 모든 부품 로트. {로트 id: 단계(1 = 바로 아래 부품)}"""
        found = {}
        frontier, depth = lot, 0
        while frontier:
            depth += 1
            produced = self._lt_done_lines(frontier, [('move_id.production_id', '!=', False)])
            frontier = produced.consume_line_ids.lot_id.filtered(lambda l: l.id not in found and l != lot)
            for comp in frontier:
                found[comp.id] = depth
        return found

    @api.model
    def _lt_made_from(self, lot):
        """lot을 부품으로 써서 만든 모든 로트(lot 자신 포함). {로트 id: 단계(0 = 자신)}"""
        found = {lot.id: 0}
        frontier, depth = lot, 0
        while frontier:
            depth += 1
            consumed = self._lt_done_lines(frontier, [('move_id.raw_material_production_id', '!=', False)])
            frontier = consumed.produce_line_ids.lot_id.filtered(lambda l: l.id not in found)
            for made in frontier:
                found[made.id] = depth
        return found

    @api.model
    def _lt_receipts(self, lots):
        """로트별 첫 공급사 입고: {로트 id: (공급사, 구매 발주, 입고 시각)}"""
        res = {}
        for ml in self._lt_done_lines(lots, [('location_id.usage', '=', 'supplier')]).sorted('date'):
            po = ml.move_id.purchase_line_id.order_id
            res.setdefault(ml.lot_id.id, (ml.picking_id.partner_id or po.partner_id, po, ml.date))
        return res

    def action_find_cause(self):
        """불량 신고 로트마다 부품 로트를 모두 찾고, 여러 신고 로트에 함께 들어간 부품 로트를 원인 후보로 올린다.

        신고 로트가 모두 같은 부품 로트를 썼다면 그 로트가 가장 의심스럽다. 같은 '공통' 후보 중에서는 범위가 좁은 것
        (그 로트로 만든 로트가 적은 것)부터 본다. 바로 아래 반제품 로트가 공통이면 그 아래 원자재 로트도 공통이 되기 때문이다.
        """
        Lot = self.env['stock.lot']
        for case in self:
            if not case.complaint_lot_ids:
                raise UserError(_("Add the lots customers complained about first."))
            hits, level = defaultdict(set), {}
            for lot in case.complaint_lot_ids:
                for comp_id, depth in self._lt_components(lot).items():
                    hits[comp_id].add(lot.id)
                    level[comp_id] = min(level.get(comp_id, depth), depth)
            lots = Lot.browse(list(hits))
            receipts = self._lt_receipts(lots)
            total = len(case.complaint_lot_ids)
            vals = []
            for lot in lots:
                vendor, po, received = receipts.get(lot.id, (self.env['res.partner'], self.env['purchase.order'], False))
                vals.append({
                    'lot_id': lot.id,
                    'level': level[lot.id],
                    'complaint_count': len(hits[lot.id]),
                    'in_all': len(hits[lot.id]) == total,
                    'used_in_count': len(self._lt_made_from(lot)) - 1,
                    'vendor_id': vendor.id,
                    'purchase_id': po.id,
                    'receipt_date': received,
                })
            if not vals:
                raise UserError(_("No component lots found. Were these lots made by manufacturing orders with lot-tracked components?"))
            vals.sort(key=lambda v: (-v['complaint_count'], v['used_in_count'], v['level']))  # lt.case.cause._order와 같게
            case.cause_ids = [Command.clear()] + [Command.create(v) for v in vals]

    def action_trace_impact(self):
        """의심 로트로 만든 모든 로트, 그 로트가 나간 고객(반품 뺀 순수량), 아직 남은 재고를 모은다."""
        for case in self:
            if not case.suspect_lot_id:
                raise UserError(_("Choose the suspect lot first, or press Use as Cause on a cause candidate."))
            made = self._lt_made_from(case.suspect_lot_id)
            lots = self.env['stock.lot'].browse(list(made))

            shipped = defaultdict(float)  # (로트, 고객, 수주): 순수량
            pickings, last_date = defaultdict(set), {}
            for sign, domain in ((1, [('location_dest_id.usage', '=', 'customer')]),
                                 (-1, [('location_id.usage', '=', 'customer')])):
                for ml in self._lt_done_lines(lots, domain):
                    move = ml.move_id
                    partner = (ml.picking_id.partner_id or move.partner_id).commercial_partner_id
                    so = move.sale_line_id.order_id or move.origin_returned_move_id.sale_line_id.order_id
                    key = (ml.lot_id.id, partner.id, so.id)
                    shipped[key] += sign * ml.product_uom_id._compute_quantity(ml.quantity, ml.product_id.uom_id)
                    pickings[key].add(ml.picking_id.name or '')
                    if sign > 0:
                        last_date[key] = max(last_date.get(key, ml.date), ml.date)
            shipments, per_lot_shipped, customers = [], defaultdict(float), set()
            for (lot_id, partner_id, so_id), qty in shipped.items():
                per_lot_shipped[lot_id] += qty
                if float_compare(qty, 0.0, precision_digits=6) <= 0:
                    continue  # 다 반품됨
                customers.add(partner_id)
                shipments.append(Command.create({
                    'lot_id': lot_id, 'partner_id': partner_id, 'sale_id': so_id, 'qty': qty,
                    'last_date': last_date.get((lot_id, partner_id, so_id)),
                    'pickings': ', '.join(sorted(p for p in pickings[(lot_id, partner_id, so_id)] if p)),
                }))

            on_hand, quarantined = defaultdict(float), defaultdict(float)
            for q in self.env['stock.quant'].search([('lot_id', 'in', lots.ids), ('location_id.usage', '=', 'internal')]):
                (quarantined if q.location_id.lt_quarantine else on_hand)[q.lot_id.id] += q.quantity
            affected = [Command.create({
                'lot_id': lot.id, 'level': made[lot.id], 'shipped_qty': per_lot_shipped[lot.id],
                'on_hand_qty': on_hand[lot.id], 'quarantine_qty': quarantined[lot.id],
            }) for lot in lots]

            case.write({
                'affected_ids': [Command.clear()] + affected,
                'shipment_ids': [Command.clear()] + shipments,
                'affected_lot_count': len(lots),
                'customer_count': len(customers),
                'stock_lot_count': sum(1 for l in lots if float_compare(on_hand[l.id], 0.0, precision_digits=6) > 0),
                'traced_at': fields.Datetime.now(),
                'state': 'traced' if case.state == 'draft' else case.state,
            })

    # 격리 ------------------------------------------------------------------

    def _lt_quarantine_location(self, warehouse):
        Location = self.env['stock.location']
        return Location.search([('lt_quarantine', '=', True), ('company_id', '=', self.company_id.id)], limit=1) \
            or Location.create({
                'name': _('Quarantine'),
                'usage': 'internal',
                'location_id': warehouse.view_location_id.id,  # 재고(Stock)와 나란히: 출하·제조 예약에 안 잡힌다
                'company_id': self.company_id.id,
                'lt_quarantine': True,
            })

    def action_quarantine(self):
        """남은 영향 로트를 격리 위치로 옮기는 내부 이동을 하나 만든다(준비 상태). 실제로 옮긴 뒤 창고에서 확인한다.

        출하·제조에 이미 예약된 수량은 옮기지 않고 알린다. 예약을 풀어야 옮길 수 있다.
        """
        self.ensure_one()
        if self.state == 'draft':
            self.action_trace_impact()
        if self.quarantine_picking_id.state not in (False, 'done', 'cancel'):
            raise UserError(_("A quarantine transfer is already open: %s", self.quarantine_picking_id.name))
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.company_id.id)], limit=1)
        dest = self._lt_quarantine_location(warehouse)
        quants = self.env['stock.quant'].search([
            ('lot_id', 'in', self.affected_ids.lot_id.ids),
            ('location_id.usage', '=', 'internal'),
            ('location_id.lt_quarantine', '=', False),
            ('company_id', '=', self.company_id.id),
            ('quantity', '>', 0),
        ])
        reserved = sum(quants.mapped('reserved_quantity'))
        movable = [(q, q.quantity - q.reserved_quantity) for q in quants]
        movable = [(q, qty) for q, qty in movable if float_compare(qty, 0.0, precision_rounding=q.product_uom_id.rounding) > 0]
        if not movable:
            raise UserError(_("Nothing to move: no affected lot is on hand, or all of it is reserved."))

        picking = self.env['stock.picking'].create({
            'picking_type_id': warehouse.int_type_id.id,
            'location_id': warehouse.lot_stock_id.id,
            'location_dest_id': dest.id,
            'origin': self.name,
            'company_id': self.company_id.id,
        })
        # 같은 품목·위치의 이동은 확정할 때 하나로 합쳐지므로 처음부터 품목·위치별로 하나씩 만든다
        by_move = defaultdict(list)
        for q, qty in movable:
            by_move[(q.product_id, q.location_id)].append((q.lot_id, qty))
        moves = self.env['stock.move']
        for (product, location), parts in by_move.items():
            moves |= moves.create({
                'picking_id': picking.id,
                'product_id': product.id,
                'product_uom': product.uom_id.id,
                'product_uom_qty': sum(qty for _lot, qty in parts),
                'location_id': location.id,
                'location_dest_id': dest.id,
                'company_id': self.company_id.id,
            })
        moves._action_confirm(merge=False)
        # 내부 이동은 확정하면서 바로 예약하는데(먼저 들어온 로트부터) 엉뚱한 로트를 잡는다.
        # 그 예약을 풀고, 옮길 로트·위치로 줄을 직접 만든다
        moves.move_line_ids.unlink()
        self.env['stock.move.line'].create([{
            'move_id': move.id,
            'picking_id': picking.id,
            'product_id': move.product_id.id,
            'product_uom_id': move.product_id.uom_id.id,
            'lot_id': lot.id,
            'location_id': move.location_id.id,
            'location_dest_id': dest.id,
            'quantity': qty,
        } for move in moves for lot, qty in by_move[(move.product_id, move.location_id)]])
        self.write({'quarantine_picking_id': picking.id, 'state': 'quarantine'})
        action = {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'res_id': picking.id,
                  'view_mode': 'form', 'views': [(False, 'form')]}
        if reserved:
            return {
                'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {
                    'type': 'warning', 'sticky': True,
                    'message': _("%(qty)s units are reserved for deliveries or manufacturing and were not moved. "
                                 "Unreserve them and press Quarantine again.", qty=reserved),
                    'next': action,
                },
            }
        return action


class LtCaseCause(models.Model):
    _name = 'lt.case.cause'
    _description = 'Lot Trace Cause Candidate'
    _order = 'complaint_count desc, used_in_count, level, id'

    case_id = fields.Many2one('lt.case', required=True, ondelete='cascade', index=True)
    lot_id = fields.Many2one('stock.lot', 'Lot', required=True, readonly=True)
    product_id = fields.Many2one(related='lot_id.product_id')
    level = fields.Integer('Level', readonly=True, help="1 = a direct component of a complaint lot, 2 = one level further down, ...")
    complaint_count = fields.Integer('In Complaint Lots', readonly=True, help="How many complaint lots contain this lot.")
    in_all = fields.Boolean('In All', readonly=True, help="Every complaint lot contains this lot.")
    used_in_count = fields.Integer('Lots Made From It', readonly=True,
                                   help="How many lots were made from this lot. The smaller, the narrower the recall.")
    vendor_id = fields.Many2one('res.partner', 'Vendor', readonly=True)
    purchase_id = fields.Many2one('purchase.order', 'Purchase Order', readonly=True)
    receipt_date = fields.Datetime('Received', readonly=True)

    def action_use_as_cause(self):
        self.ensure_one()
        self.case_id.suspect_lot_id = self.lot_id
        self.case_id.action_trace_impact()
        return True


class LtCaseAffected(models.Model):
    _name = 'lt.case.affected'
    _description = 'Lot Trace Affected Lot'
    _order = 'level, product_id, lot_id'

    case_id = fields.Many2one('lt.case', required=True, ondelete='cascade', index=True)
    lot_id = fields.Many2one('stock.lot', 'Lot', required=True, readonly=True)
    product_id = fields.Many2one(related='lot_id.product_id', store=True)
    uom_id = fields.Many2one(related='lot_id.product_id.uom_id')
    level = fields.Integer('Level', readonly=True, help="0 = the suspect lot, 1 = made directly from it, ...")
    shipped_qty = fields.Float('Shipped', digits='Product Unit', readonly=True, help="Delivered to customers, returns subtracted.")
    on_hand_qty = fields.Float('On Hand', digits='Product Unit', readonly=True, help="In internal locations outside quarantine.")
    quarantine_qty = fields.Float('In Quarantine', digits='Product Unit', readonly=True)


class LtCaseShipment(models.Model):
    _name = 'lt.case.shipment'
    _description = 'Lot Trace Shipment'
    _order = 'partner_id, last_date, id'

    case_id = fields.Many2one('lt.case', required=True, ondelete='cascade', index=True)
    partner_id = fields.Many2one('res.partner', 'Customer', readonly=True)
    lot_id = fields.Many2one('stock.lot', 'Lot', readonly=True)
    product_id = fields.Many2one(related='lot_id.product_id')
    uom_id = fields.Many2one(related='lot_id.product_id.uom_id')
    sale_id = fields.Many2one('sale.order', 'Sales Order', readonly=True)
    qty = fields.Float('Quantity', digits='Product Unit', readonly=True, help="Delivered, returns subtracted.")
    last_date = fields.Datetime('Last Delivery', readonly=True)
    pickings = fields.Char('Deliveries', readonly=True)
