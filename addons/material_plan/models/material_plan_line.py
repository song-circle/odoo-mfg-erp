from collections import defaultdict

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_is_zero, float_round

RFQ_STATES = ('draft', 'sent', 'to approve')


class MpPlanLine(models.Model):
    """자재 소요 계획 한 줄 = 품목 하나의 순소요.

    표준 보충(재주문 규칙)은 한 단계씩만 본다. 완제품 제조 오더가 확정되기 전에는 그 부품의 부족이
    보이지 않는다. 여기서는 BOM을 끝까지 내려가며 단계마다 재고를 빼고(순소요), 아직 만들지 않은
    상위 품목의 계획 수량까지 하위 품목의 소요로 넘긴다.
    """
    _name = 'mp.plan.line'
    _description = 'Material Plan Line'
    _order = 'level, make_or_buy, product_id'

    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True,
                                 default=lambda self: self.env.company)
    product_id = fields.Many2one('product.product', required=True, readonly=True)
    default_code = fields.Char(related='product_id.default_code')
    uom_id = fields.Many2one(related='product_id.uom_id')
    level = fields.Integer('BOM Level', readonly=True,
                           help="0 = not used as a component. A component used at several levels gets the deepest one, "
                                "so its total requirement is known before it is netted.")
    make_or_buy = fields.Selection([('make', 'Make'), ('buy', 'Buy')], readonly=True)
    bom_id = fields.Many2one('mrp.bom', readonly=True)
    vendor_id = fields.Many2one('res.partner', 'Vendor', readonly=True)
    lead_days = fields.Integer('Vendor Lead Time', readonly=True)
    qty_available = fields.Float('On Hand', digits='Product Unit', readonly=True)
    incoming_qty = fields.Float('Incoming', digits='Product Unit', readonly=True,
                                help="Confirmed purchase orders and manufacturing orders not received yet.")
    outgoing_qty = fields.Float('Outgoing', digits='Product Unit', readonly=True,
                                help="Confirmed sales orders not delivered yet and components of confirmed manufacturing orders.")
    rfq_qty = fields.Float('In RFQ', digits='Product Unit', readonly=True,
                           help="Draft requests for quotation. Counted as supply so the same shortage is not ordered twice.")
    dependent_qty = fields.Float('Planned Use', digits='Product Unit', readonly=True,
                                 help="Needed by parent products that this plan proposes to make.")
    projected_qty = fields.Float('Projected', digits='Product Unit', readonly=True,
                                 help="On Hand + Incoming - Outgoing + In RFQ - Planned Use")
    shortage_qty = fields.Float('Shortage', digits='Product Unit', readonly=True)
    suggested_qty = fields.Float('Suggested', digits='Product Unit', readonly=True,
                                 help="Make: the shortage. Buy: the shortage, raised to the vendor's minimum quantity.")
    needed_by = fields.Char('Needed By', readonly=True)
    computed_at = fields.Datetime('Computed At', readonly=True)

    # 계산 -----------------------------------------------------------------

    @api.model
    def action_compute(self):
        self._mp_compute()
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    @api.model
    def _mp_compute(self):
        company = self.env.company
        self.search([('company_id', '=', company.id)]).unlink()
        Product = self.env['product.product'].with_company(company)
        products = Product.search([('is_storable', '=', True), ('company_id', 'in', [False, company.id])])
        children, boms = self._mp_bom_children(products, company)
        order, level = self._mp_low_level_order(products.ids, children)
        nodes = Product.browse(order)  # 한 번에 읽어서 재고 계산을 묶는다
        rfq = {product.id: qty for product, qty in self.env['purchase.order.line']._read_group(
            [('order_id.state', 'in', RFQ_STATES), ('company_id', '=', company.id), ('product_id', 'in', order)],
            ['product_id'], ['product_uom_qty:sum'])}

        dependent = defaultdict(float)
        needed_by = defaultdict(list)
        now = fields.Datetime.now()
        vals_list = []
        for product in nodes:
            pid = product.id
            rounding = product.uom_id.rounding
            dep = dependent[pid]
            in_rfq = rfq.get(pid, 0.0)
            projected = product.qty_available + product.incoming_qty - product.outgoing_qty + in_rfq - dep
            shortage = float_round(max(-projected, 0.0), precision_rounding=rounding, rounding_method='UP')
            make = pid in children
            seller = self.env['product.supplierinfo']
            if make:
                suggested = shortage
                for comp_id, per_unit in children[pid].items():
                    if suggested:
                        dependent[comp_id] += suggested * per_unit
                        needed_by[comp_id].append(f"{product.default_code or product.name} {suggested * per_unit:g}")
            else:
                seller = product._prepare_sellers()[:1]
                min_qty = seller.product_uom_id._compute_quantity(seller.min_qty, product.uom_id) if seller else 0.0
                suggested = max(shortage, min_qty) if shortage else 0.0
            if all(float_is_zero(q, precision_rounding=rounding)
                   for q in (product.outgoing_qty, dep, shortage, in_rfq)):
                continue  # 수요도 부족도 없는 품목은 목록에 올리지 않는다
            vals_list.append({
                'company_id': company.id,
                'product_id': pid,
                'level': level[pid],
                'make_or_buy': 'make' if make else 'buy',
                'bom_id': boms[pid].id if make else False,
                'vendor_id': seller.partner_id.id,
                'lead_days': seller.delay,
                'qty_available': product.qty_available,
                'incoming_qty': product.incoming_qty,
                'outgoing_qty': product.outgoing_qty,
                'rfq_qty': in_rfq,
                'dependent_qty': dep,
                'projected_qty': projected,
                'shortage_qty': shortage,
                'suggested_qty': suggested,
                'needed_by': ', '.join(needed_by[pid]),
                'computed_at': now,
            })
        return self.create(vals_list)

    @api.model
    def _mp_bom_children(self, products, company):
        """{부모 id: {부품 id: 부모 1단위(부모 기본 단위)당 부품 수량(부품 기본 단위)}}, {부모 id: BOM}.

        BOM은 '이 수량을 만들 때'(product_qty, 단위 product_uom_id) 기준이라 부모 1단위로 환산한다.
        재고 관리를 하지 않는 부품(소모품)은 빼고, 세트(kit) BOM은 다루지 않는다.
        """
        bom_by_product = self.env['mrp.bom']._bom_find(products, company_id=company.id, bom_type='normal')
        children, boms = {}, {}
        for product in products:
            bom = bom_by_product.get(product)
            if not bom:
                continue
            factor = product.uom_id._compute_quantity(1.0, bom.product_uom_id, round=False) / bom.product_qty
            per_unit = defaultdict(float)
            for line in bom.bom_line_ids:
                comp = line.product_id
                if not comp.is_storable or line._skip_bom_line(product):
                    continue
                per_unit[comp.id] += line.product_uom_id._compute_quantity(
                    line.product_qty * factor, comp.uom_id, round=False)
            children[product.id] = dict(per_unit)
            boms[product.id] = bom
        return children, boms

    @api.model
    def _mp_low_level_order(self, product_ids, children):
        """부모가 항상 부품보다 먼저 오는 순서와 품목별 BOM 단계(low-level code).

        같은 부품이 여러 단계에 쓰여도 모든 부모를 처리한 뒤에 한 번만 순소요를 계산해야 맞다.
        위상 정렬이 끝나지 않으면 BOM이 돌고 있는 것이다.
        """
        nodes = set(product_ids) | {c for comps in children.values() for c in comps}
        indegree = dict.fromkeys(nodes, 0)
        for comps in children.values():
            for c in comps:
                indegree[c] += 1
        level = dict.fromkeys(nodes, 0)
        queue = sorted(n for n in nodes if not indegree[n])
        order = []
        while queue:
            pid = queue.pop(0)
            order.append(pid)
            for c in sorted(children.get(pid, {})):
                level[c] = max(level[c], level[pid] + 1)
                indegree[c] -= 1
                if not indegree[c]:
                    queue.append(c)
        if len(order) != len(nodes):
            stuck = self.env['product.product'].browse(sorted(n for n in nodes if indegree[n]))
            raise UserError(_("These products are in a BOM loop (a product is its own component): %s",
                              ', '.join(stuck.mapped('display_name'))))
        return order, level

    # 발주·제조 오더 만들기 -----------------------------------------------

    def action_create_orders(self):
        """선택한 줄로 공급사별 견적 요청(초안)과 제조 오더(확정)를 만들고 다시 계산한다.

        견적 요청은 구매 담당이 확인하도록 초안으로 둔다. 초안도 공급으로 세기 때문에 다시 눌러도 중복 발주되지 않는다.
        제조 오더는 확정해야 부품 소요가 재고 예측에 잡힌다.
        """
        company = self.env.company
        lines = self.filtered(lambda l: l.company_id == company and l.suggested_qty > 0)
        no_vendor = lines.filtered(lambda l: l.make_or_buy == 'buy' and not l.vendor_id)
        rfqs = self.env['purchase.order']
        for vendor, buy in (lines - no_vendor).filtered(lambda l: l.make_or_buy == 'buy').grouped('vendor_id').items():
            rfqs |= rfqs.create({
                'partner_id': vendor.id,
                'company_id': company.id,
                'origin': _('Material Plan'),
                'order_line': [Command.create({
                    'product_id': l.product_id.id,
                    'product_qty': l.suggested_qty,
                    'product_uom_id': l.uom_id.id,
                }) for l in buy],
            })
        mos = self.env['mrp.production']
        for l in lines.filtered(lambda l: l.make_or_buy == 'make'):
            mos |= mos.create({
                'product_id': l.product_id.id,
                'product_qty': l.suggested_qty,
                'product_uom_id': l.uom_id.id,
                'bom_id': l.bom_id.id,
                'company_id': company.id,
                'origin': _('Material Plan'),
            })
        mos.action_confirm()
        skipped = ', '.join(no_vendor.product_id.mapped('display_name'))
        self._mp_compute()  # 지금 줄(self)은 지워지고 새로 만들어진다

        message = _("RFQs: %(rfqs)s. Manufacturing orders: %(mos)s.",
                    rfqs=', '.join(rfqs.mapped('name')) or '-', mos=', '.join(mos.mapped('name')) or '-')
        if skipped:
            message += ' ' + _("No vendor, not ordered: %s", skipped)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'message': message,
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }
