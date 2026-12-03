from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL

# 이동 줄 하나가 범위(창고) 경계를 넘을 때 어느 칸에 들어가는지. 반대편 위치의 종류로 나눈다.
IN_KINDS = {'supplier': 'in_purchase', 'production': 'in_production', 'customer': 'in_return'}
OUT_KINDS = {'customer': 'out_sale', 'production': 'out_production'}
QTY_COLUMNS = ['in_purchase', 'in_production', 'in_return', 'in_other', 'out_sale', 'out_production', 'out_other']


class StockLedger(models.TransientModel):
    """재고 수불부: 기간·창고를 정하면 품목마다 기초 → 입고 → 출고 → 기말을 계산한다."""
    _name = 'sl.ledger'
    _description = 'Stock Ledger'

    def _default_date_from(self):
        return fields.Date.context_today(self).replace(day=1)

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date_from = fields.Date('From', required=True, default=_default_date_from)
    date_to = fields.Date('To', required=True, default=fields.Date.context_today)
    warehouse_id = fields.Many2one(
        'stock.warehouse', domain="[('company_id', '=', company_id)]",
        help="Leave empty for every warehouse of the company. Transfers between warehouses then do not count.")
    categ_id = fields.Many2one('product.category', 'Product Category', help="This category and its subcategories.")
    line_ids = fields.One2many('sl.ledger.line', 'ledger_id')

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for ledger in self:
            if ledger.date_from > ledger.date_to:
                raise UserError(self.env._("The start date is after the end date."))

    def _utc(self, day):
        """사용자 시간대의 그날 0시 → DB(UTC). 한국에서 1일 0~9시 이동이 전달로 가지 않게."""
        tz = pytz.timezone(self.env.context.get('tz') or self.env.user.tz or 'UTC')
        return tz.localize(datetime.combine(day, time.min)).astimezone(pytz.utc).replace(tzinfo=None)

    def _bounds(self):
        return self._utc(self.date_from), self._utc(self.date_to + timedelta(days=1))

    def _flows_query(self):
        """범위 경계를 넘는 완료 이동 줄. 범위 안 위치끼리 옮긴 것은 수불이 아니므로 뺀다.

        금액은 이동(stock.move)에 붙은 값을 이동 줄 수량 비율로 나눈다(로트가 여러 개인 이동).
        """
        self.ensure_one()
        scope = SQL("loc.usage = 'internal' AND loc.company_id = %s", self.company_id.id)
        if self.warehouse_id:
            scope = SQL("%s AND loc.parent_path LIKE %s", scope, self.warehouse_id.view_location_id.parent_path + '%')
        categ = SQL("TRUE")
        if self.categ_id:
            categ = SQL("pt.categ_id IN (SELECT id FROM product_category WHERE parent_path LIKE %s)",
                        self.categ_id.parent_path + '%')
        in_kind = SQL("CASE ls.usage %s ELSE 'in_other' END",
                      SQL(" ").join(SQL("WHEN %s THEN %s", k, v) for k, v in IN_KINDS.items()))
        out_kind = SQL("CASE ld.usage %s ELSE 'out_other' END",
                       SQL(" ").join(SQL("WHEN %s THEN %s", k, v) for k, v in OUT_KINDS.items()))
        return SQL("""
            WITH scope AS (SELECT loc.id FROM stock_location loc WHERE %(scope)s),
            lines AS (
                SELECT ml.id, ml.product_id, m.date, ml.quantity_product_uom AS qty,
                       ml.location_dest_id IN (SELECT id FROM scope) AS to_in,
                       ml.location_id IN (SELECT id FROM scope) AS from_in,
                       ls.usage AS src, ld.usage AS dst, m.is_in, m.is_out, m.value,
                       SUM(ml.quantity_product_uom) OVER (PARTITION BY ml.move_id) AS move_qty,
                       %(in_kind)s AS in_kind, %(out_kind)s AS out_kind
                  FROM stock_move_line ml
                  JOIN stock_move m ON m.id = ml.move_id
                  JOIN stock_location ls ON ls.id = ml.location_id
                  JOIN stock_location ld ON ld.id = ml.location_dest_id
                  JOIN product_product pp ON pp.id = ml.product_id
                  JOIN product_template pt ON pt.id = pp.product_tmpl_id
                 WHERE m.state = 'done' AND m.company_id = %(company)s AND m.date < %(end)s
                   AND pt.is_storable AND %(categ)s
            )
            SELECT id, product_id, date, to_in, qty,
                   CASE WHEN to_in THEN in_kind ELSE out_kind END AS kind,
                   CASE WHEN (to_in AND is_in) OR (from_in AND is_out)
                        THEN COALESCE(value, 0) * qty / NULLIF(move_qty, 0) ELSE 0 END AS val
              FROM lines
             WHERE to_in <> from_in
        """, scope=scope, categ=categ, in_kind=in_kind, out_kind=out_kind,
                   company=self.company_id.id, end=self._bounds()[1])

    def _compute_rows(self):
        start, _end = self._bounds()
        kinds = SQL(", ").join(
            SQL("COALESCE(SUM(qty) FILTER (WHERE date >= %s AND kind = %s), 0) AS %s", start, k, SQL.identifier(k))
            for k in QTY_COLUMNS)
        self.env.flush_all()
        self.env.cr.execute(SQL("""
            WITH flows AS (%(flows)s)
            SELECT product_id,
                   COALESCE(SUM(CASE WHEN to_in THEN qty ELSE -qty END) FILTER (WHERE date < %(start)s), 0) AS opening_qty,
                   COALESCE(SUM(CASE WHEN to_in THEN val ELSE -val END) FILTER (WHERE date < %(start)s), 0) AS opening_value,
                   COALESCE(SUM(val) FILTER (WHERE date >= %(start)s AND to_in), 0) AS in_value,
                   COALESCE(SUM(val) FILTER (WHERE date >= %(start)s AND NOT to_in), 0) AS out_value,
                   %(kinds)s
              FROM flows
             GROUP BY product_id
        """, flows=self._flows_query(), start=start, kinds=kinds))
        return self.env.cr.dictfetchall()

    def _make_lines(self):
        self.ensure_one()
        self.line_ids.unlink()
        rows = self._compute_rows()
        # 이동이 하나도 없는데 재고만 있는 품목도 차이로 보여야 하므로 현재 재고 품목을 더한다
        quant_domain = [('company_id', '=', self.company_id.id), ('location_id.usage', '=', 'internal'),
                        ('product_id.is_storable', '=', True)]
        if self.warehouse_id:
            quant_domain.append(('location_id', 'child_of', self.warehouse_id.view_location_id.id))
        if self.categ_id:
            quant_domain.append(('product_id.categ_id', 'child_of', self.categ_id.id))
        seen = {r['product_id'] for r in rows}
        zero = dict.fromkeys(['opening_qty', 'opening_value', 'in_value', 'out_value', *QTY_COLUMNS], 0.0)
        rows += [zero | {'product_id': pid} for pid in self.env['stock.quant'].search(quant_domain).product_id.ids if pid not in seen]
        products = self.env['product.product'].browse([r['product_id'] for r in rows])
        # 품목 코드 순으로 만든다(PDF는 만든 순서대로 찍힌다)
        order = {p.id: i for i, p in enumerate(products.sorted(lambda p: (p.default_code or '', p.name)))}
        rows.sort(key=lambda r: order[r['product_id']])
        # Odoo가 보는 기말 시점 현재고. 수불 기말과 다르면 이동 없이 재고가 바뀐 것이다
        ctx = {'to_date': self._bounds()[1], 'warehouse_id': self.warehouse_id.id} if self.warehouse_id \
            else {'to_date': self._bounds()[1]}
        onhand = {p.id: p.qty_available for p in products.with_company(self.company_id).with_context(**ctx)}
        vals = []
        for r in rows:
            moved = any(r[k] for k in QTY_COLUMNS)
            if not moved and not r['opening_qty'] and not onhand.get(r['product_id']):
                continue
            vals.append({'ledger_id': self.id, 'onhand_qty': onhand.get(r['product_id'], 0.0), **r})
        self.env['sl.ledger.line'].create(vals)

    def action_compute(self):
        self._make_lines()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Stock Ledger %(start)s ~ %(end)s", start=self.date_from, end=self.date_to),
            'res_model': 'sl.ledger.line',
            'view_mode': 'list',
            'domain': [('ledger_id', '=', self.id)],
        }

    def action_print(self):
        self._make_lines()
        return self.env.ref('stock_ledger.action_report_stock_ledger').report_action(self)

    def report_fields(self):
        return ['opening_qty', 'opening_value', 'in_purchase', 'in_production', 'in_return', 'in_other', 'in_value',
                'out_sale', 'out_production', 'out_other', 'out_value', 'closing_qty', 'closing_value', 'diff_qty']

    def format_amount(self, value):
        """PDF 칸: 0은 비워서 읽기 쉽게, 나머지는 천 단위 쉼표"""
        return f'{value:,.0f}' if round(value) else ''

    def _move_line_ids(self, product):
        """한 품목의 기간 수불 근거가 되는 이동 줄"""
        start, _end = self._bounds()
        self.env.flush_all()
        self.env.cr.execute(SQL("WITH flows AS (%s) SELECT id FROM flows WHERE product_id = %s AND date >= %s",
                                self._flows_query(), product.id, start))
        return [r[0] for r in self.env.cr.fetchall()]


class StockLedgerLine(models.TransientModel):
    _name = 'sl.ledger.line'
    _description = 'Stock Ledger Line'
    _order = 'default_code, product_id'

    ledger_id = fields.Many2one('sl.ledger', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='ledger_id.currency_id')
    product_id = fields.Many2one('product.product', required=True, readonly=True)
    default_code = fields.Char(related='product_id.default_code', store=True)
    categ_id = fields.Many2one(related='product_id.categ_id', store=True, string='Category')
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')

    opening_qty = fields.Float('Opening', digits='Product Unit', readonly=True)
    opening_value = fields.Monetary('Opening Value', readonly=True)
    in_purchase = fields.Float('Purchase', digits='Product Unit', readonly=True)
    in_production = fields.Float('Produced', digits='Product Unit', readonly=True)
    in_return = fields.Float('Customer Return', digits='Product Unit', readonly=True)
    in_other = fields.Float('Other In', digits='Product Unit', readonly=True,
                            help="Inventory adjustments and receipts from outside the warehouse")
    in_qty = fields.Float('Total In', digits='Product Unit', compute='_compute_totals', store=True)
    in_value = fields.Monetary('In Value', readonly=True)
    out_sale = fields.Float('Delivered', digits='Product Unit', readonly=True)
    out_production = fields.Float('Used in Production', digits='Product Unit', readonly=True)
    out_other = fields.Float('Other Out', digits='Product Unit', readonly=True,
                             help="Inventory adjustments, scrap, vendor returns and transfers out of the warehouse")
    out_qty = fields.Float('Total Out', digits='Product Unit', compute='_compute_totals', store=True)
    out_value = fields.Monetary('Out Value', readonly=True)
    closing_qty = fields.Float('Closing', digits='Product Unit', compute='_compute_totals', store=True)
    closing_value = fields.Monetary('Closing Value', compute='_compute_totals', store=True)
    onhand_qty = fields.Float('On Hand', digits='Product Unit', readonly=True,
                              help="On-hand quantity Odoo shows for the end date")
    diff_qty = fields.Float('Difference', digits='Product Unit', compute='_compute_totals', store=True,
                            help="On hand minus closing. Not zero means stock changed without a stock move.")
    has_activity = fields.Boolean(compute='_compute_totals', store=True)

    @api.depends('opening_qty', 'opening_value', 'in_value', 'out_value', 'onhand_qty', *QTY_COLUMNS)
    def _compute_totals(self):
        for line in self:
            line.in_qty = line.in_purchase + line.in_production + line.in_return + line.in_other
            line.out_qty = line.out_sale + line.out_production + line.out_other
            line.closing_qty = line.opening_qty + line.in_qty - line.out_qty
            line.closing_value = line.opening_value + line.in_value - line.out_value
            line.diff_qty = line.onhand_qty - line.closing_qty
            line.has_activity = bool(line.in_qty or line.out_qty)

    def action_open_moves(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.product_id.display_name,
            'res_model': 'stock.move.line',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self.ledger_id._move_line_ids(self.product_id))],
            'context': {'create': False},
        }
