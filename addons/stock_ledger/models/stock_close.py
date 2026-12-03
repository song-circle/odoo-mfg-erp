from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_is_zero


def month_end(day):
    nxt = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return nxt - timedelta(days=1)


class StockPeriodClose(models.Model):
    """재고 월 마감: 그달 수불을 월 총평균 단가로 확정하고, 그 달 이전으로는 재고 이동 날짜를 못 넣게 잠근다.

    월 총평균 단가 = (기초 금액 + 입고 금액) / (기초 수량 + 입고 수량). 출고 금액 = 출고 수량 × 이 단가.
    기초는 전달 마감의 기말을 그대로 쓴다(첫 마감만 Odoo 이동 금액으로 계산한 기초).
    """
    _name = 'sl.period.close'
    _description = 'Monthly Stock Close'
    _order = 'month desc'

    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    name = fields.Char('Month', compute='_compute_month_fields', store=True)
    month = fields.Date('First Day', required=True, readonly=True, help="First day of the closed month.")
    date_end = fields.Date('Last Day', compute='_compute_month_fields', store=True)
    closed_by = fields.Many2one('res.users', readonly=True, default=lambda self: self.env.user)
    closed_at = fields.Datetime(readonly=True, default=fields.Datetime.now)
    line_ids = fields.One2many('sl.period.close.line', 'close_id', readonly=True)
    closing_value = fields.Monetary('Closing Value', compute='_compute_totals', store=True)
    odoo_value = fields.Monetary('Odoo Valuation', compute='_compute_totals', store=True)
    diff_value = fields.Monetary('Difference', compute='_compute_totals', store=True)

    _month_unique = models.Constraint('UNIQUE(company_id, month)', 'This month is already closed.')

    @api.depends('month')
    def _compute_month_fields(self):
        for close in self:
            close.date_end = month_end(close.month) if close.month else False
            close.name = close.month.strftime('%Y-%m') if close.month else False

    @api.depends('line_ids.closing_value', 'line_ids.odoo_value')
    def _compute_totals(self):
        for close in self:
            close.closing_value = sum(close.line_ids.mapped('closing_value'))
            close.odoo_value = sum(close.line_ids.mapped('odoo_value'))
            close.diff_value = close.odoo_value - close.closing_value

    @api.model
    def _last(self, company):
        return self.search([('company_id', '=', company.id)], order='month desc', limit=1)

    @api.model
    def _lock_date(self, company):
        """이 날짜(포함)까지는 마감됨"""
        return self._last(company).date_end

    @api.model
    def close_month(self, month, company=None, values=None):
        """month(그달 아무 날)를 마감한다. 마감한 달이 있으면 바로 다음 달만 마감할 수 있다.

        values: 마감 기록에 같이 넣을 값(다른 모듈이 쓰는 입력값, 예: 그달 가공비)
        """
        company = company or self.env.company
        if not self.env.user.has_group('stock.group_stock_manager'):
            raise UserError(_("Only inventory managers can close a month."))
        month = month.replace(day=1)
        last = self._last(company)
        if last and month != (last.date_end + timedelta(days=1)):
            raise UserError(_("Close months in order. The next month to close is %s.",
                              (last.date_end + timedelta(days=1)).strftime('%Y-%m')))
        if month_end(month) >= fields.Date.context_today(self):
            raise UserError(_("%s is not over yet.", month.strftime('%Y-%m')))

        ledger = self.env['sl.ledger'].with_company(company).create({
            'company_id': company.id, 'date_from': month, 'date_to': month_end(month)})
        ledger._make_lines()
        work = {'month': month, 'company': company, 'ledger': ledger, 'values': dict(values or {})}
        previous = {l.product_id: l for l in last.line_ids}
        rows = {l.product_id: l for l in ledger.line_ids}
        # 판정 대상: 이번 달 수불이 있거나 전달 기말이 남은 품목
        products = self.env['product.product'].browse(
            {p.id for p in rows} | {p.id for p, l in previous.items() if l.closing_qty or l.closing_value})
        to_date = month_end(month)
        odoo_values = {p.id: p.total_value for p in products.with_company(company).with_context(to_date=to_date)}
        lines = {}
        # 계산 순서는 _close_order가 정한다(제조원가를 넣으면 부품 → 반제품 → 완제품 순)
        for product in self._close_order(products, work):
            row = rows.get(product)
            prev = previous.get(product)
            if prev:
                open_q, open_v = prev.closing_qty, prev.closing_value
            else:
                open_q, open_v = (row.opening_qty, row.opening_value) if row else (0.0, 0.0)
            in_q = row.in_qty if row else 0.0
            in_v = self._close_in_value(product, row, lines, work)
            out_q = row.out_qty if row else 0.0
            base_q = open_q + in_q
            rounding = product.uom_id.rounding
            avg = (open_v + in_v) / base_q if not float_is_zero(base_q, precision_rounding=rounding)                 else product.with_company(company).standard_price
            close_q = base_q - out_q
            if float_is_zero(close_q, precision_rounding=rounding):
                # 다 나갔으면 남은 금액(반올림 찌꺼기 포함)은 모두 출고 금액으로
                out_v = open_v + in_v
                close_v = 0.0
            else:
                out_v = company.currency_id.round(out_q * avg)
                close_v = open_v + in_v - out_v
            lines[product] = {
                'product_id': product.id, 'opening_qty': open_q, 'opening_value': open_v,
                'in_qty': in_q, 'in_value': in_v, 'avg_cost': avg, 'out_qty': out_q, 'out_value': out_v,
                'closing_qty': close_q, 'closing_value': close_v, 'odoo_value': odoo_values.get(product.id, 0.0),
            }
        vals = [lines[p] for p in products.sorted(lambda p: (p.default_code or '', p.name))]
        return self.create({'company_id': company.id, 'month': month, **work['values'],
                            'line_ids': [fields.Command.create(v) for v in vals], **self._close_extra(lines, work)})

    @api.model
    def _close_order(self, products, work):
        """품목을 계산할 순서"""
        return products.sorted(lambda p: (p.default_code or '', p.name))

    @api.model
    def _close_in_value(self, product, row, lines, work):
        """그달 입고 금액. 기본은 Odoo 이동 금액 그대로. lines: 앞서 계산한 품목의 마감 값"""
        return row.in_value if row else 0.0

    @api.model
    def _close_extra(self, lines, work):
        """마감 기록에 더 넣을 값"""
        return {}

    def action_reopen(self):
        """마지막 마감만 취소할 수 있다(중간 달을 풀면 그 뒤 달 기초가 틀어진다)."""
        self.ensure_one()
        if not self.env.user.has_group('stock.group_stock_manager'):
            raise UserError(_("Only inventory managers can reopen a month."))
        if self != self._last(self.company_id):
            raise UserError(_("Reopen the latest closed month first."))
        self.unlink()
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}


class StockPeriodCloseLine(models.Model):
    _name = 'sl.period.close.line'
    _description = 'Monthly Stock Close Line'
    _order = 'close_id, default_code, product_id'

    close_id = fields.Many2one('sl.period.close', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='close_id.currency_id')
    month = fields.Date(related='close_id.month', store=True)
    product_id = fields.Many2one('product.product', required=True, readonly=True)
    default_code = fields.Char(related='product_id.default_code', store=True)
    opening_qty = fields.Float('Opening', digits='Product Unit')
    opening_value = fields.Monetary('Opening Value')
    in_qty = fields.Float('In', digits='Product Unit')
    in_value = fields.Monetary('In Value')
    avg_cost = fields.Float('Average Cost', digits='Product Price',
                            help="(Opening value + in value) / (opening qty + in qty)")
    out_qty = fields.Float('Out', digits='Product Unit')
    out_value = fields.Monetary('Out Value', help="Out qty × average cost")
    closing_qty = fields.Float('Closing', digits='Product Unit')
    closing_value = fields.Monetary('Closing Value')
    odoo_value = fields.Monetary('Odoo Valuation', help="Stock value Odoo shows for the last day of the month")
    diff_value = fields.Monetary('Difference', compute='_compute_diff', store=True,
                                 help="Odoo valuation − closing value. Accounting books this as a valuation adjustment.")

    @api.depends('odoo_value', 'closing_value')
    def _compute_diff(self):
        for line in self:
            line.diff_value = line.odoo_value - line.closing_value


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _sl_check_lock(self, dates):
        """마감한 달(사용자 시간대 기준 날짜)에 들어가는 이동 날짜를 막는다"""
        lock = self.env['sl.period.close']._lock_date(self.company_id[:1] or self.env.company)
        if not lock:
            return
        for when in dates:
            if not when:
                continue
            day = fields.Datetime.context_timestamp(self, fields.Datetime.to_datetime(when)).date()
            if day <= lock:
                raise UserError(_("Stock is closed up to %(lock)s, so a stock move cannot be dated %(date)s. "
                                  "Reopen the month first.", lock=lock, date=day))

    def write(self, vals):
        if 'date' in vals:
            # 마감된 달로 옮기는 것, 마감된 달의 완료 이동 날짜를 바꾸는 것 모두 막는다
            self._sl_check_lock([vals['date']] + self.filtered(lambda m: m.state == 'done').mapped('date'))
        return super().write(vals)

    def _action_done(self, cancel_backorder=False):
        moves = super()._action_done(cancel_backorder=cancel_backorder)
        moves._sl_check_lock(moves.mapped('date'))
        return moves


class SlCloseWizard(models.TransientModel):
    _name = 'sl.period.close.wizard'
    _description = 'Close a Stock Month'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    month = fields.Date('Month', required=True, default=lambda self: self._default_month())
    last_closed = fields.Date('Closed Up To', compute='_compute_last_closed')

    def _default_month(self):
        last = self.env['sl.period.close']._last(self.env.company)
        if last:
            return last.date_end + timedelta(days=1)
        today = fields.Date.context_today(self)
        return (today.replace(day=1) - timedelta(days=1)).replace(day=1)

    @api.depends('company_id')
    def _compute_last_closed(self):
        for wiz in self:
            wiz.last_closed = self.env['sl.period.close']._lock_date(wiz.company_id)

    def _close_values(self):
        """마감 기록에 넘길 입력값(다른 모듈이 마법사에 칸을 더하면 여기에)"""
        return {}

    def action_close(self):
        close = self.env['sl.period.close'].close_month(self.month, self.company_id, self._close_values())
        return {'type': 'ir.actions.act_window', 'res_model': 'sl.period.close', 'res_id': close.id,
                'view_mode': 'form', 'views': [(False, 'form')]}
