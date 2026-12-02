from odoo import api, fields, models


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    ow_due_date = fields.Date(
        string='Due Date', compute='_compute_ow_due_date', store=True,
        help="Delivery date promised to the customer (order's Delivery Date).")
    ow_remaining_qty = fields.Float(
        string='Remaining to Deliver', compute='_compute_ow_remaining_qty', store=True,
        digits='Product Unit')
    ow_days_late = fields.Integer(string='Days Late', compute='_compute_ow_days_late')
    ow_is_late = fields.Boolean(string='Late', compute='_compute_ow_days_late', search='_search_ow_is_late')

    @api.depends('order_id.commitment_date')
    def _compute_ow_due_date(self):
        for line in self:
            line.ow_due_date = line.order_id.commitment_date and line.order_id.commitment_date.date()

    @api.depends('product_uom_qty', 'qty_delivered')
    def _compute_ow_remaining_qty(self):
        for line in self:
            line.ow_remaining_qty = max(line.product_uom_qty - line.qty_delivered, 0.0)

    @api.depends('ow_due_date', 'ow_remaining_qty', 'state')
    @api.depends_context('ow_today')
    def _compute_ow_days_late(self):
        today = self._ow_today()
        for line in self:
            late = (line.state == 'sale' and line.ow_remaining_qty > 0
                    and line.ow_due_date and line.ow_due_date < today)
            line.ow_days_late = (today - line.ow_due_date).days if late else 0
            line.ow_is_late = bool(late)

    def _search_ow_is_late(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            return NotImplemented
        late = [('state', '=', 'sale'), ('ow_remaining_qty', '>', 0), ('ow_due_date', '<', self._ow_today())]
        if (operator == '=') == value:
            return late
        return ['!', '&', '&'] + late

    def _ow_today(self):
        # 테스트에서 기준일을 바꿀 수 있게 context로 받는다.
        return self.env.context.get('ow_today') or fields.Date.context_today(self)
