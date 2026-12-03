from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    mc_minutes = fields.Float(
        'Standard Minutes', digits=(16, 2),
        help="Standard work minutes to make one unit. The month's conversion cost is allocated to "
             "manufacturing orders by standard minutes x quantity produced.")


class StockPeriodClose(models.Model):
    """월 마감에 제조원가 계산을 더한다.

    제조 오더 원가 = 재료비(부품 소비 수량 × 그달 부품 총평균 단가) + 가공비(그달 가공비를 표준 공수로 배부).
    생산 입고 금액을 Odoo 표준원가 대신 이 실제원가로 바꾸므로 부품 → 반제품 → 완제품 순서로 계산한다.
    """
    _inherit = 'sl.period.close'

    conversion_cost = fields.Monetary(
        'Conversion Cost', readonly=True,
        help="Labour and factory overhead of the month, allocated to manufacturing orders by standard minutes.")
    production_cost_ids = fields.One2many('mc.production.cost', 'close_id', readonly=True)
    production_count = fields.Integer(compute='_compute_production_count')

    @api.depends('production_cost_ids')
    def _compute_production_count(self):
        for close in self:
            close.production_count = len(close.production_cost_ids)

    # 마감 계산 hook ------------------------------------------------------------
    @api.model
    def _mc_productions(self, work):
        """그달(사용자 시간대) 완성 입고가 끝난 제조 오더. 완성품 이동 날짜로 판단한다(수불부와 같은 기준)."""
        if 'mc_productions' not in work:
            start, end = work['ledger']._bounds()
            finished = self.env['stock.move'].search([
                ('production_id', '!=', False), ('state', '=', 'done'),
                ('company_id', '=', work['company'].id), ('date', '>=', start), ('date', '<', end)])
            productions = finished.production_id.filtered(lambda p: p.state == 'done')
            work['mc_productions'] = productions.sorted(lambda p: (p.date_finished or p.date_start, p.id))
            work['mc_conversion'] = self._mc_allocate(work['mc_productions'], work)
        return work['mc_productions']

    @api.model
    def _mc_minutes(self, production):
        return production.product_id.mc_minutes * production.product_uom_id._compute_quantity(
            production.qty_produced, production.product_id.uom_id)

    @api.model
    def _mc_allocate(self, productions, work):
        """가공비를 표준 공수 비율로 나눈다. 원 단위 반올림 나머지는 마지막 오더에."""
        currency = work['company'].currency_id
        total = work['values'].get('conversion_cost') or 0.0
        minutes = {p: self._mc_minutes(p) for p in productions}
        total_minutes = sum(minutes.values())
        if not total or not productions:
            return dict.fromkeys(productions, 0.0)
        if not total_minutes:
            raise UserError(_("There is conversion cost to allocate, but no manufacturing order of %s has "
                              "standard minutes. Set Standard Minutes on the produced products.",
                              work['month'].strftime('%Y-%m')))
        result, left = {}, total
        weighted = [p for p in productions if minutes[p]]
        for production in productions:
            if production == weighted[-1]:
                result[production] = currency.round(left)
            elif minutes[production]:
                result[production] = currency.round(total * minutes[production] / total_minutes)
                left -= result[production]
            else:
                result[production] = 0.0
        return result

    @api.model
    def _close_order(self, products, work):
        """그달 제조 오더로 부품 → 완성품 관계를 만들고 부품부터 계산한다(위상 정렬)."""
        order = super()._close_order(products, work)
        productions = self._mc_productions(work)
        if not productions:
            return order
        parents = defaultdict(set)   # 부품 → 그 부품을 쓴 완성품
        pending = defaultdict(int)   # 완성품 → 아직 계산 안 된 부품 수
        for production in productions:
            for comp in production.move_raw_ids.filtered(lambda m: m.state == 'done').product_id:
                if production.product_id not in parents[comp]:
                    parents[comp].add(production.product_id)
                    pending[production.product_id] += 1
        products = order | productions.product_id | productions.move_raw_ids.product_id
        ready = [p for p in order if not pending[p]] + [p for p in products - order if not pending[p]]
        result = []
        while ready:
            product = ready.pop(0)
            result.append(product)
            for parent in sorted(parents[product], key=lambda p: (p.default_code or '', p.name)):
                pending[parent] -= 1
                if not pending[parent]:
                    ready.append(parent)
        if len(result) < len(products):
            raise UserError(_("Manufacturing orders of %s make a loop (a product is used to make itself).",
                              work['month'].strftime('%Y-%m')))
        return self.env['product.product'].union(*[p for p in result if p in order])

    @api.model
    def _close_in_value(self, product, row, lines, work):
        in_value = super()._close_in_value(product, row, lines, work)
        productions = self._mc_productions(work).filtered(lambda p: p.product_id == product)
        if not productions:
            return in_value
        currency = work['company'].currency_id
        costs = work.setdefault('mc_costs', [])
        for production in productions:
            comp_lines, material = [], 0.0
            for move in production.move_raw_ids.filtered(lambda m: m.state == 'done'):
                qty = move.product_uom._compute_quantity(move.quantity, move.product_id.uom_id)
                done = lines.get(move.product_id)
                # 재고 관리 안 하는 소모품처럼 마감 줄이 없는 부품은 품목 원가로
                unit = done['avg_cost'] if done else move.product_id.with_company(work['company']).standard_price
                value = currency.round(qty * unit)
                material += value
                comp_lines.append({'product_id': move.product_id.id, 'qty': qty, 'unit_cost': unit, 'value': value})
            finished = production.move_finished_ids.filtered(
                lambda m: m.state == 'done' and m.product_id == product)
            odoo_value = sum(finished.mapped('value'))
            conversion = work['mc_conversion'][production]
            costs.append({
                'production_id': production.id, 'product_id': product.id,
                'qty': production.qty_produced, 'minutes': self._mc_minutes(production),
                'material_cost': material, 'conversion_cost': conversion, 'odoo_value': odoo_value,
                'line_ids': [fields.Command.create(v) for v in comp_lines],
            })
            # 생산 입고 금액: Odoo가 매긴 값(표준원가)을 빼고 실제원가를 넣는다
            in_value += material + conversion - odoo_value
        return in_value

    @api.model
    def _close_extra(self, lines, work):
        extra = super()._close_extra(lines, work)
        costs = work.get('mc_costs', [])
        if costs:
            extra['production_cost_ids'] = [fields.Command.create(v) for v in costs]
        return extra

    def action_open_production_costs(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _("Production Cost %s", self.name),
            'res_model': 'mc.production.cost', 'view_mode': 'list,form',
            'domain': [('close_id', '=', self.id)],
        }


class ProductionCost(models.Model):
    """제조 오더 원가 계산서(마감한 달의 실제원가)"""
    _name = 'mc.production.cost'
    _description = 'Manufacturing Order Actual Cost'
    _order = 'close_id desc, id'
    _rec_name = 'production_id'

    close_id = fields.Many2one('sl.period.close', required=True, ondelete='cascade', index=True)
    month = fields.Char(related='close_id.name', store=True, string='Month')
    currency_id = fields.Many2one(related='close_id.currency_id')
    production_id = fields.Many2one('mrp.production', 'Manufacturing Order', required=True, readonly=True)
    product_id = fields.Many2one('product.product', required=True, readonly=True)
    qty = fields.Float('Produced', digits='Product Unit', aggregator=False)
    minutes = fields.Float('Standard Minutes', digits=(16, 0), help="Standard minutes per unit x quantity produced")
    material_cost = fields.Monetary('Material')
    conversion_cost = fields.Monetary('Conversion')
    total_cost = fields.Monetary('Actual Cost', compute='_compute_cost', store=True)
    unit_cost = fields.Float('Unit Cost', digits='Product Price', compute='_compute_cost', store=True, aggregator=False)
    odoo_value = fields.Monetary('Odoo Value', help="Value Odoo put on the finished goods receipt (standard cost)")
    variance = fields.Monetary('Variance', compute='_compute_cost', store=True,
                               help="Actual cost − Odoo value. Positive: it cost more than standard.")
    line_ids = fields.One2many('mc.production.cost.line', 'cost_id', readonly=True)

    @api.depends('material_cost', 'conversion_cost', 'qty', 'odoo_value')
    def _compute_cost(self):
        for cost in self:
            cost.total_cost = cost.material_cost + cost.conversion_cost
            cost.unit_cost = cost.total_cost / cost.qty if cost.qty else 0.0
            cost.variance = cost.total_cost - cost.odoo_value


class ProductionCostLine(models.Model):
    _name = 'mc.production.cost.line'
    _description = 'Manufacturing Order Actual Cost: Component'
    _order = 'cost_id, id'

    cost_id = fields.Many2one('mc.production.cost', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='cost_id.currency_id')
    product_id = fields.Many2one('product.product', 'Component', required=True)
    qty = fields.Float('Consumed', digits='Product Unit')
    unit_cost = fields.Float('Average Cost', digits='Product Price', aggregator=False, help="The component's total average cost of the month")
    value = fields.Monetary('Value')


class SlCloseWizard(models.TransientModel):
    _inherit = 'sl.period.close.wizard'

    currency_id = fields.Many2one(related='company_id.currency_id')
    conversion_cost = fields.Monetary(
        'Conversion Cost', help="Labour and factory overhead of the month from accounting. "
                                "Allocated to the month's manufacturing orders by standard minutes.")

    def _close_values(self):
        return {**super()._close_values(), 'conversion_cost': self.conversion_cost}
