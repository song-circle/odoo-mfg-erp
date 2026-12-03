from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_is_zero

# ISO 2859-1(KS Q ISO 2859-1) 보통 검사, 일반 검사 수준 II, 1회 샘플링.
# 로트 크기 → 샘플 문자
LOT_SIZE_CODES = [
    (8, 'A'), (15, 'B'), (25, 'C'), (50, 'D'), (90, 'E'), (150, 'F'), (280, 'G'), (500, 'H'),
    (1200, 'J'), (3200, 'K'), (10000, 'L'), (35000, 'M'), (150000, 'N'), (500000, 'P'), (float('inf'), 'Q'),
]
# AQL별, 샘플 문자 → (샘플 크기, 합격 판정 개수 Ac). 불합격 판정 개수 Re = Ac + 1.
# 표의 화살표 칸(↓ 아래 계획, ↑ 위 계획을 씀)은 화살표가 가리키는 계획으로 미리 풀어 두었다.
# 0 1 계획과 1 2 계획 사이에는 ↑ 칸 다음에 ↓ 칸이 하나 더 있다(예: AQL 1.0 G(32) → 50개, Ac 1).
# 대조한 표: QCADVISOR 'Single Sampling Plan for Normal Inspection (ISO 2859-1)' 재수록본
AQL_PLANS = {
    '0.65': {'A': (20, 0), 'B': (20, 0), 'C': (20, 0), 'D': (20, 0), 'E': (20, 0), 'F': (20, 0), 'G': (20, 0),
             'H': (80, 1), 'J': (80, 1), 'K': (125, 2), 'L': (200, 3), 'M': (315, 5), 'N': (500, 7),
             'P': (800, 10), 'Q': (1250, 14)},
    '1.0': {'A': (13, 0), 'B': (13, 0), 'C': (13, 0), 'D': (13, 0), 'E': (13, 0), 'F': (13, 0),
            'G': (50, 1), 'H': (50, 1), 'J': (80, 2), 'K': (125, 3), 'L': (200, 5), 'M': (315, 7),
            'N': (500, 10), 'P': (800, 14), 'Q': (1250, 21)},
    '2.5': {'A': (5, 0), 'B': (5, 0), 'C': (5, 0), 'D': (5, 0), 'E': (20, 1), 'F': (20, 1), 'G': (32, 2),
            'H': (50, 3), 'J': (80, 5), 'K': (125, 7), 'L': (200, 10), 'M': (315, 14), 'N': (500, 21),
            'P': (500, 21), 'Q': (500, 21)},
    '4.0': {'A': (3, 0), 'B': (3, 0), 'C': (3, 0), 'D': (13, 1), 'E': (13, 1), 'F': (20, 2), 'G': (32, 3),
            'H': (50, 5), 'J': (80, 7), 'K': (125, 10), 'L': (200, 14), 'M': (315, 21), 'N': (315, 21),
            'P': (315, 21), 'Q': (315, 21)},
}
AQL_SELECTION = [('0.65', '0.65'), ('1.0', '1.0'), ('2.5', '2.5'), ('4.0', '4.0')]


def sampling_plan(lot_qty, aql):
    """(샘플 문자, 샘플 크기, Ac, Re). 샘플 크기가 로트보다 크면 전수 검사(샘플 = 로트)."""
    qty = int(round(lot_qty))
    code = next(c for limit, c in LOT_SIZE_CODES if qty <= limit)
    n, ac = AQL_PLANS[aql][code]
    return code, min(n, qty), ac, ac + 1


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    iqc_required = fields.Boolean(
        'Incoming Inspection Required',
        help="Vendor receipts of this product wait in the inspection hold location until inspected.")
    iqc_aql = fields.Selection(AQL_SELECTION, 'AQL', default='1.0',
                               help="Acceptable quality level (% defective) for the sampling plan.")


class StockLocation(models.Model):
    _inherit = 'stock.location'

    iqc_kind = fields.Selection([('hold', 'Inspection Hold'), ('reject', 'Rejected')], 'Incoming Inspection',
                                help="Sits outside the warehouse stock, so nothing here is reserved.")


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    iqc_inspection_ids = fields.One2many('iqc.inspection', 'picking_id', 'Inspections')
    iqc_count = fields.Integer(compute='_compute_iqc_count')

    @api.depends('iqc_inspection_ids')
    def _compute_iqc_count(self):
        for picking in self:
            picking.iqc_count = len(picking.iqc_inspection_ids)

    def _action_done(self):
        res = super()._action_done()
        self.filtered(lambda p: p.picking_type_code == 'incoming' and p.location_id.usage == 'supplier'
                      and p.state == 'done')._iqc_hold()
        return res

    def _iqc_hold(self):
        """검사 대상 품목을 검사 대기 위치로 바로 옮기고, 품목마다 검사 한 건을 만든다.

        입고 자체는 표준 그대로 둔다(발주 입고 수량·금액이 표준대로 잡히게). 그 뒤 같은 트랜잭션에서
        재고(Stock) 밖 위치로 옮기므로 검사 전에는 출하·제조 예약에 잡히지 않는다.
        """
        Inspection = self.env['iqc.inspection']
        for picking in self:
            lines = picking.move_ids.filtered(lambda m: m.product_id.iqc_required and m.state == 'done').move_line_ids
            lines = lines.filtered(lambda ml: not float_is_zero(ml.quantity, precision_rounding=ml.product_uom_id.rounding))
            if not lines:
                continue
            warehouse = picking.picking_type_id.warehouse_id
            hold = Inspection._iqc_location(warehouse, 'hold')
            parts = [(ml.product_id, ml.lot_id, ml.quantity_product_uom, ml.location_dest_id) for ml in lines]
            hold_picking = Inspection._iqc_transfer(warehouse, parts, hold, picking.name)
            for product in lines.product_id:
                mine = lines.filtered(lambda ml: ml.product_id == product)
                Inspection.create({
                    'picking_id': picking.id,
                    'product_id': product.id,
                    'lot_ids': [fields.Command.set(mine.lot_id.ids)],
                    'qty': sum(mine.mapped('quantity_product_uom')),
                    'aql': product.iqc_aql or '1.0',
                    'hold_picking_id': hold_picking.id,
                })

    def action_view_iqc(self):
        return {
            'type': 'ir.actions.act_window', 'name': _('Inspections'), 'res_model': 'iqc.inspection',
            'view_mode': 'list,form', 'domain': [('picking_id', 'in', self.ids)],
        }


class IqcInspection(models.Model):
    """수입검사 한 건 = 입고 한 건의 한 품목."""
    _name = 'iqc.inspection'
    _description = 'Incoming Inspection'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(required=True, copy=False, readonly=True, default=lambda self: _('New'))
    state = fields.Selection([
        ('pending', 'Waiting'), ('accepted', 'Accepted'), ('rejected', 'Rejected'),
        ('returned', 'Returned'), ('concession', 'Accepted by Concession'),
    ], default='pending', required=True, readonly=True, tracking=True)
    picking_id = fields.Many2one('stock.picking', 'Receipt', required=True, readonly=True, index=True)
    company_id = fields.Many2one(related='picking_id.company_id', store=True)
    partner_id = fields.Many2one('res.partner', 'Vendor', compute='_compute_partner', store=True, index=True)
    purchase_id = fields.Many2one(related='picking_id.purchase_id', string='Purchase Order')
    date = fields.Datetime('Received', related='picking_id.date_done', store=True)
    product_id = fields.Many2one('product.product', required=True, readonly=True)
    uom_id = fields.Many2one(related='product_id.uom_id')
    lot_ids = fields.Many2many('stock.lot', string='Lots', readonly=True)
    qty = fields.Float('Received Qty', digits='Product Unit', readonly=True)

    aql = fields.Selection(AQL_SELECTION, 'AQL', required=True)
    code_letter = fields.Char('Code', compute='_compute_plan', store=True)
    sample_size = fields.Integer('Sample Size', compute='_compute_plan', store=True)
    accept_no = fields.Integer('Ac', compute='_compute_plan', store=True,
                               help="Accept the lot when the sample has this many defects or fewer.")
    reject_no = fields.Integer('Re', compute='_compute_plan', store=True,
                               help="Reject the lot when the sample has this many defects or more.")
    defect_qty = fields.Integer('Defects in Sample', tracking=True)
    note = fields.Text('Findings')
    concession_reason = fields.Text('Concession Reason', tracking=True)
    decided_by = fields.Many2one('res.users', readonly=True)
    decided_at = fields.Datetime(readonly=True)

    hold_picking_id = fields.Many2one('stock.picking', 'Hold Transfer', readonly=True)
    release_picking_id = fields.Many2one('stock.picking', 'Release Transfer', readonly=True,
                                         help="To stock when accepted, to the reject location when rejected.")
    return_picking_id = fields.Many2one('stock.picking', 'Return to Vendor', readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('iqc.inspection') or _('New')
        return super().create(vals_list)

    @api.depends('picking_id.partner_id')
    def _compute_partner(self):
        for insp in self:
            insp.partner_id = insp.picking_id.partner_id.commercial_partner_id

    @api.depends('qty', 'aql')
    def _compute_plan(self):
        for insp in self:
            if insp.qty and insp.aql:
                insp.code_letter, insp.sample_size, insp.accept_no, insp.reject_no = sampling_plan(insp.qty, insp.aql)
            else:
                insp.code_letter, insp.sample_size, insp.accept_no, insp.reject_no = False, 0, 0, 0

    # 위치·이동 ---------------------------------------------------------------
    @api.model
    def _iqc_location(self, warehouse, kind):
        """창고 아래, 재고(Stock)와 나란히 둔다. 재고 밖이라 예약에 잡히지 않는다."""
        Location = self.env['stock.location']
        return Location.search([('iqc_kind', '=', kind), ('warehouse_id', '=', warehouse.id)], limit=1) \
            or Location.create({
                'name': _('Inspection Hold') if kind == 'hold' else _('Rejected'),
                'usage': 'internal',
                'location_id': warehouse.view_location_id.id,
                'iqc_kind': kind,
                'company_id': warehouse.company_id.id,
            })

    @api.model
    def _iqc_transfer(self, warehouse, parts, dest, origin):
        """parts = [(품목, 로트, 수량, 출발 위치)]를 dest로 옮기는 내부 이동을 만들고 바로 완료한다.

        내부 이동은 확정하면서 먼저 들어온 로트부터 자동 예약하므로, 그 예약을 지우고 줄을 직접 만든다.
        """
        picking = self.env['stock.picking'].create({
            'picking_type_id': warehouse.int_type_id.id,
            'location_id': parts[0][3].id,
            'location_dest_id': dest.id,
            'origin': origin,
            'company_id': warehouse.company_id.id,
        })
        by_move = defaultdict(list)
        for product, lot, qty, src in parts:
            by_move[(product, src)].append((lot, qty))
        moves = self.env['stock.move']
        for (product, src), lots in by_move.items():
            moves |= moves.create({
                'picking_id': picking.id, 'product_id': product.id, 'product_uom': product.uom_id.id,
                'product_uom_qty': sum(q for _lot, q in lots),
                'location_id': src.id, 'location_dest_id': dest.id, 'company_id': warehouse.company_id.id,
            })
        moves._action_confirm(merge=False)
        moves.move_line_ids.unlink()
        self.env['stock.move.line'].create([{
            'move_id': move.id, 'picking_id': picking.id, 'product_id': move.product_id.id,
            'product_uom_id': move.product_id.uom_id.id, 'lot_id': lot.id, 'quantity': qty,
            'location_id': move.location_id.id, 'location_dest_id': dest.id,
        } for move in moves for lot, qty in by_move[(move.product_id, move.location_id)]])
        moves.picked = True
        picking._action_done()
        return picking

    def _iqc_parts(self, location):
        """이 검사의 품목·로트가 location에 있는 수량. 검사 수량까지만 잡는다.

        로트 없는 품목은 여러 입고가 같은 위치에 섞여 있으므로, 수량 제한이 없으면 다른 입고분까지 옮기게 된다.
        """
        quants = self.env['stock.quant'].search([
            ('product_id', '=', self.product_id.id), ('location_id', '=', location.id),
            ('lot_id', 'in', self.lot_ids.ids or [False]), ('quantity', '>', 0),
        ], order='in_date, id')
        left, parts = self.qty, []
        for q in quants:
            take = min(q.quantity, left)
            if float_is_zero(take, precision_rounding=self.product_id.uom_id.rounding):
                break
            parts.append((q.product_id, q.lot_id, take, q.location_id))
            left -= take
        return parts

    def _iqc_move(self, src_kind, dest):
        warehouse = self.picking_id.picking_type_id.warehouse_id
        src = self._iqc_location(warehouse, src_kind)
        parts = self._iqc_parts(src)
        if not parts:
            raise UserError(_("%(product)s is no longer in %(location)s.",
                              product=self.product_id.display_name, location=src.display_name))
        return self._iqc_transfer(warehouse, parts, dest, self.name)

    # 판정 ---------------------------------------------------------------------
    def action_judge(self):
        """샘플 불량 수로 판정한다: Ac 이하면 합격(재고로), Re 이상이면 불합격(불합격 위치로)."""
        for insp in self:
            if insp.state != 'pending':
                raise UserError(_("%s is already judged.", insp.name))
            if insp.defect_qty < 0 or insp.defect_qty > insp.sample_size:
                raise UserError(_("Defects must be between 0 and the sample size (%s).", insp.sample_size))
            warehouse = insp.picking_id.picking_type_id.warehouse_id
            accepted = insp.defect_qty <= insp.accept_no
            dest = warehouse.lot_stock_id if accepted else insp._iqc_location(warehouse, 'reject')
            insp.write({
                'release_picking_id': insp._iqc_move('hold', dest).id,
                'state': 'accepted' if accepted else 'rejected',
                'decided_by': self.env.uid,
                'decided_at': fields.Datetime.now(),
            })
        return True

    def action_return(self):
        """불합격 수량을 공급사로 돌려보내는 출고를 만든다(준비 상태). 실제로 보낼 때 확인한다."""
        self.ensure_one()
        if self.state != 'rejected':
            raise UserError(_("Only rejected inspections can be returned."))
        warehouse = self.picking_id.picking_type_id.warehouse_id
        reject = self._iqc_location(warehouse, 'reject')
        parts = self._iqc_parts(reject)
        if not parts:
            raise UserError(_("%(product)s is no longer in %(location)s.",
                              product=self.product_id.display_name, location=reject.display_name))
        ptype = self.picking_id.picking_type_id.return_picking_type_id or warehouse.out_type_id
        vendor_loc = self.picking_id.location_id
        picking = self.env['stock.picking'].create({
            'picking_type_id': ptype.id,
            'partner_id': self.partner_id.id,
            'location_id': reject.id,
            'location_dest_id': vendor_loc.id,
            'origin': f'{self.name} {self.picking_id.name}',
            'company_id': self.company_id.id,
        })
        move = self.env['stock.move'].create({
            'picking_id': picking.id, 'product_id': self.product_id.id, 'product_uom': self.product_id.uom_id.id,
            'product_uom_qty': sum(q for _p, _l, q, _s in parts),
            'location_id': reject.id, 'location_dest_id': vendor_loc.id, 'company_id': self.company_id.id,
        })
        move._action_confirm(merge=False)
        move.move_line_ids.unlink()
        self.env['stock.move.line'].create([{
            'move_id': move.id, 'picking_id': picking.id, 'product_id': p.id, 'product_uom_id': p.uom_id.id,
            'lot_id': lot.id, 'quantity': qty, 'location_id': reject.id, 'location_dest_id': vendor_loc.id,
        } for p, lot, qty, _s in parts])
        self.write({'return_picking_id': picking.id, 'state': 'returned'})
        return self.action_open_return()

    def action_open_return(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'res_id': self.return_picking_id.id,
                'view_mode': 'form', 'views': [(False, 'form')]}

    def action_concession(self):
        """특채: 불합격이지만 쓰기로 한 것. 재고 관리자만, 사유를 남겨야 한다."""
        self.ensure_one()
        if not self.env.user.has_group('stock.group_stock_manager'):
            raise UserError(_("Only inventory managers can accept rejected parts by concession."))
        if self.state != 'rejected':
            raise UserError(_("Only rejected inspections can be accepted by concession."))
        if not (self.concession_reason or '').strip():
            raise UserError(_("Write the concession reason first (who approved it and why)."))
        warehouse = self.picking_id.picking_type_id.warehouse_id
        self.write({
            'release_picking_id': self._iqc_move('reject', warehouse.lot_stock_id).id,
            'state': 'concession',
            'decided_by': self.env.uid,
            'decided_at': fields.Datetime.now(),
        })
        return True
