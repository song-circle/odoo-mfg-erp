from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import float_compare, float_is_zero, float_round

RFQ_STATES = ('draft', 'sent', 'to approve')
OPEN_MOVE_STATES = ('waiting', 'confirmed', 'assigned', 'partially_available')  # 표준 재고 예측과 같은 기준


class MpPlanLine(models.Model):
    """자재 소요 계획 한 줄 = 품목 하나의 순소요 요약. 날짜별 계획 오더는 mp.plan.order.

    표준 보충(재주문 규칙)은 한 단계씩만 본다. 완제품 제조 오더가 확정되기 전에는 그 부품의 부족이
    보이지 않는다. 여기서는 BOM을 끝까지 내려가며 단계마다 재고를 빼고(순소요), 아직 만들지 않은
    상위 품목의 계획 오더까지 하위 품목의 소요로 넘긴다. 수요·공급은 날짜별로 놓고 계산한다.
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
    lead_days = fields.Integer('Lead Time (Days)', readonly=True,
                               help="Buy: the vendor's delivery lead time. Make: the BOM's manufacturing lead time.")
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
                                 help="On Hand + Incoming - Outgoing + In RFQ - Planned Use, at the end of all known dates.")
    shortage_qty = fields.Float('Shortage', digits='Product Unit', readonly=True,
                                help="Sum of the shortages found date by date. Supply that arrives after the need does not cover it.")
    suggested_qty = fields.Float('Suggested', digits='Product Unit', readonly=True,
                                 help="Make: the shortage. Buy: each shortage raised to the vendor's minimum quantity.")
    first_need_date = fields.Date('First Shortage', readonly=True)
    order_by_date = fields.Date('Order By', readonly=True,
                                help="First shortage minus the lead time: the last day to place the first order.")
    late = fields.Boolean('Late', readonly=True, help="Order By is already past: expedite or move the delivery date.")
    needed_by = fields.Char('Needed By', readonly=True)
    order_ids = fields.One2many('mp.plan.order', 'line_id', 'Planned Orders', readonly=True)
    reschedule_ids = fields.One2many('mp.plan.reschedule', 'line_id', 'Reschedule Messages', readonly=True)
    reschedule_count = fields.Integer('Reschedule', readonly=True,
                                      help="Existing purchase or manufacturing orders that should be expedited, postponed or cancelled.")
    computed_at = fields.Datetime('Computed At', readonly=True)

    # 계산 -----------------------------------------------------------------

    @api.model
    def action_compute(self):
        self._mp_compute()
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    @api.model
    def _mp_compute(self):
        company = self.env.company
        today = fields.Date.context_today(self)
        self.search([('company_id', '=', company.id)]).unlink()
        Product = self.env['product.product'].with_company(company)
        products = Product.search([('is_storable', '=', True), ('company_id', 'in', [False, company.id])])
        children, boms = self._mp_bom_children(products, company)
        order, level = self._mp_low_level_order(products.ids, children)
        nodes = Product.browse(order)  # 한 번에 읽어서 재고 계산을 묶는다
        moves, rfqs, receipts = self._mp_events(nodes, company)

        dependent = defaultdict(list)  # 부품 id: [(필요일, 수량, 상위 품목 코드)]
        now = fields.Datetime.now()
        vals_list = []
        for product in nodes:
            pid = product.id
            rounding = product.uom_id.rounding
            make = pid in children
            bom = boms.get(pid, self.env['mrp.bom'])
            seller = self.env['product.supplierinfo'] if make else product._prepare_sellers()[:1]
            min_qty = seller.product_uom_id._compute_quantity(seller.min_qty, product.uom_id) if seller else 0.0
            lead = bom.produce_delay if make else seller.delay

            timeline = moves[pid] + rfqs[pid] + [(d, -q) for d, q, _code in dependent[pid]]
            planned, messages = self._mp_net(product.qty_available, timeline, lead, min_qty, rounding, today,
                                             receipts[pid])
            if make:
                for p in planned:
                    # 부품은 상위 품목 제조 시작일에 필요하다. 시작일이 지났으면 오늘 필요하다.
                    start = max(p['order_date'], today)
                    for comp_id, per_unit in children[pid].items():
                        dependent[comp_id].append((start, p['qty'] * per_unit, product.default_code or product.name))

            dep = sum(q for _d, q, _c in dependent[pid])
            in_rfq = sum(q for _d, q in rfqs[pid])
            if not planned and not messages and all(float_is_zero(q, precision_rounding=rounding)
                                   for q in (product.outgoing_qty, dep, in_rfq)):
                continue  # 수요도 부족도 없는 품목은 목록에 올리지 않는다
            parents = defaultdict(float)
            for _d, q, code in dependent[pid]:
                parents[code] += q
            vals_list.append({
                'company_id': company.id,
                'product_id': pid,
                'level': level[pid],
                'make_or_buy': 'make' if make else 'buy',
                'bom_id': bom.id,
                'vendor_id': seller.partner_id.id,
                'lead_days': lead,
                'qty_available': product.qty_available,
                'incoming_qty': product.incoming_qty,
                'outgoing_qty': product.outgoing_qty,
                'rfq_qty': in_rfq,
                'dependent_qty': dep,
                'projected_qty': product.qty_available + sum(q for _d, q in timeline)
                                 + sum(r['qty'] for r in receipts[pid]),
                'shortage_qty': sum(p['shortage_qty'] for p in planned),
                'suggested_qty': sum(p['qty'] for p in planned),
                'first_need_date': planned[0]['need_date'] if planned else False,
                'order_by_date': planned[0]['order_date'] if planned else False,
                'late': any(p['late'] for p in planned),
                'needed_by': ', '.join(f'{code} {q:g}' for code, q in parents.items()),
                'order_ids': [Command.create(p) for p in planned],
                'reschedule_ids': [Command.create(m) for m in messages],
                'reschedule_count': len(messages),
                'computed_at': now,
            })
        return self.create(vals_list)

    @api.model
    def _mp_events(self, products, company):
        """품목별 날짜가 있는 수요(-)·공급(+): 진행 중인 재고 이동과 견적 요청 초안.

        재고 이동은 표준 재고 예측(입고 예정·출고 예정)과 같은 조건으로 고른다. 그래서 수주 출하,
        구매 입고, 제조 오더의 완성품 입고와 부품 투입이 모두 들어간다. 날짜는 이동 예정일이다.
        """
        moves, rfqs, receipts = defaultdict(list), defaultdict(list), defaultdict(list)
        _quant, dom_in, dom_out = products._get_domain_locations()
        todo = Domain('product_id', 'in', products.ids) & Domain('state', 'in', OPEN_MOVE_STATES)
        Move = self.env['stock.move'].with_context(active_test=False)
        for m in Move.search_read(todo & Domain(dom_out), ['product_id', 'date', 'product_qty']):
            moves[m['product_id'][0]].append((self._mp_local_date(m['date']), -m['product_qty']))
        # 입고 중 확정 구매 발주·제조 오더에서 온 것은 날짜를 당기거나 미루자고 제안할 수 있는 '확정 입고'로 따로 둔다.
        # 반품·이동 같은 나머지 입고는 날짜를 바꿀 대상이 없으니 그대로 공급으로 센다.
        in_moves = Move.search_read(todo & Domain(dom_in),
                                    ['product_id', 'date', 'product_qty', 'purchase_line_id', 'production_id'])
        po_of_line = {l.id: l.order_id for l in self.env['purchase.order.line'].browse(
            {m['purchase_line_id'][0] for m in in_moves if m['purchase_line_id']})}
        for m in in_moves:
            pid, day = m['product_id'][0], self._mp_local_date(m['date'])
            if m['purchase_line_id']:
                po = po_of_line[m['purchase_line_id'][0]]
                doc = {'res_model': 'purchase.order', 'res_id': po.id, 'document': po.name, 'partner_id': po.partner_id.id}
            elif m['production_id']:
                doc = {'res_model': 'mrp.production', 'res_id': m['production_id'][0],
                       'document': m['production_id'][1], 'partner_id': False}
            else:
                moves[pid].append((day, m['product_qty']))
                continue
            receipts[pid].append({**doc, 'date': day, 'qty': m['product_qty']})
        for line in self.env['purchase.order.line'].search_read(
                [('order_id.state', 'in', RFQ_STATES), ('company_id', '=', company.id), ('product_id', 'in', products.ids)],
                ['product_id', 'date_planned', 'product_uom_qty']):
            rfqs[line['product_id'][0]].append((self._mp_local_date(line['date_planned']), line['product_uom_qty']))
        return moves, rfqs, receipts

    @api.model
    def _mp_local_date(self, dt):
        """DB의 UTC 시각 → 사용자 시간대 날짜. 한국 시간 00~09시가 전날로 잘리지 않게."""
        return fields.Datetime.context_timestamp(self, dt).date()

    @api.model
    def _mp_utc(self, day):
        """사용자 시간대 날짜 → 그날 정오의 UTC 시각(DB 저장용). 정오라서 시간대 차이로 날짜가 넘어가지 않는다."""
        tz = pytz.timezone(self.env.context.get('tz') or self.env.user.tz or 'UTC')
        return tz.localize(datetime.combine(day, time(12))).astimezone(pytz.utc).replace(tzinfo=None)

    @api.model
    def _mp_net(self, on_hand, timeline, lead_days, min_qty, rounding, today, receipts=()):
        """날짜 순으로 재고를 굴리다가 마이너스가 되는 날마다 계획 오더를 하나 만든다. (계획 오더, 재일정 메시지)

        - timeline: 날짜를 바꿀 수 없는 수요(-)·공급(+). receipts: 확정 발주·제조 오더 입고
          {'date', 'qty', 'res_model', 'res_id', 'document', 'partner_id'}. 날짜를 당기거나 미루자고 제안할 수 있다.
        - 지난 날짜의 수요·공급은 오늘로 모은다(늦은 수주도 지금 필요하다).
        - 같은 날의 공급과 수요는 합쳐서 본다(그날 들어오면 그날 쓸 수 있다고 본다).
        - 부족한 날에는 먼저 뒤에 들어올 확정 입고를 가까운 것부터 그날로 당긴다(앞당김 메시지).
          이미 있는 발주를 당기는 편이 새로 발주하는 것보다 낫다. 그래도 모자라면 계획 오더를 만든다.
        - 최소 주문 수량으로 올려서 남는 양은 다음 날짜로 넘어간다.
        - 발주(시작)일 = 필요일 - 리드타임. 오늘보다 앞이면 늦은 것이다.
        - 다 정한 뒤, 확정 입고를 늦은 것부터 하나씩 빼 본다. 빼도 끝까지 부족이 없으면 필요 없는 입고(취소),
          빼면 원래 입고일보다 뒤에 처음 부족해지면 그날로 미뤄도 된다(미룸).
        """
        def short(x):
            return float_compare(x, 0.0, precision_rounding=rounding) < 0

        fixed = defaultdict(float)
        for d, q in timeline:
            fixed[max(d, today)] += q
        recs = sorted(({**r, 'at': max(r['date'], today)} for r in receipts), key=lambda r: (r['at'], r['res_id']))
        for r in recs:
            r['new'] = r['at']

        running = on_hand
        planned = []
        counted = set()  # 재고에 더한 확정 입고
        for d in sorted(set(fixed) | {r['at'] for r in recs}):
            running += fixed.get(d, 0.0)
            for i, r in enumerate(recs):
                if r['at'] == d and i not in counted:
                    running += r['qty']
                    counted.add(i)
            for i, r in enumerate(recs):
                if not short(running):
                    break
                if i not in counted and r['at'] > d:
                    r['new'] = d
                    running += r['qty']
                    counted.add(i)
            if not short(running):
                continue
            missing = float_round(-running, precision_rounding=rounding, rounding_method='UP')
            qty = max(missing, min_qty)
            running += qty
            order_date = d - timedelta(days=lead_days)
            planned.append({'need_date': d, 'order_date': order_date, 'qty': qty, 'shortage_qty': missing,
                            'late': order_date < today})

        def first_shortage(without):
            bal = defaultdict(float, fixed)
            for p in planned:
                bal[p['need_date']] += p['qty']
            for i, r in enumerate(recs):
                if i not in without:
                    bal[r['new']] += r['qty']
            stock = on_hand
            for d in sorted(bal):
                stock += bal[d]
                if short(stock):
                    return d
            return None

        # 빼 봤을 때 처음 부족해지는 날 = 이 입고가 실제로 필요한 날. 빼면 이 입고일 전에는 변하는 것이 없으니
        # 그날은 지금 날짜보다 앞서지 않는다. 앞당긴 입고도 다시 본다: 최소 주문 수량으로 올린 계획 오더가
        # 그 몫까지 메웠으면 필요 없어진다.
        cancelled = set()
        for i in sorted(range(len(recs)), key=lambda i: (recs[i]['at'], recs[i]['res_id']), reverse=True):
            d = first_shortage(cancelled | {i})
            if d is None:
                cancelled.add(i)
            else:
                recs[i]['new'] = d

        messages = []
        for i, r in enumerate(recs):
            if i in cancelled:
                action, new = 'cancel', False
            elif r['new'] < r['at']:
                action, new = 'in', r['new']
            elif r['new'] > r['at']:
                action, new = 'out', r['new']
            else:
                continue
            messages.append({'action': action, 'res_model': r['res_model'], 'res_id': r['res_id'],
                             'document': r['document'], 'partner_id': r['partner_id'],
                             'current_date': r['date'], 'new_date': new, 'qty': r['qty']})
        return planned, messages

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
        return self.order_ids.action_create_orders()


class MpPlanOrder(models.Model):
    """계획 오더: 품목 하나를 언제(필요일) 얼마나, 언제까지 발주(시작)해야 하는지."""
    _name = 'mp.plan.order'
    _description = 'Material Plan Planned Order'
    _order = 'order_date, line_id'

    line_id = fields.Many2one('mp.plan.line', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='line_id.company_id', store=True)
    product_id = fields.Many2one(related='line_id.product_id', store=True)
    uom_id = fields.Many2one(related='line_id.uom_id')
    make_or_buy = fields.Selection(related='line_id.make_or_buy', store=True)
    vendor_id = fields.Many2one(related='line_id.vendor_id', store=True)
    bom_id = fields.Many2one(related='line_id.bom_id')
    need_date = fields.Date('Need Date', readonly=True)
    order_date = fields.Date('Order By', readonly=True, help="Need Date minus the lead time.")
    shortage_qty = fields.Float('Shortage', digits='Product Unit', readonly=True)
    qty = fields.Float('Quantity', digits='Product Unit', readonly=True,
                       help="The shortage, raised to the vendor's minimum quantity for bought products.")
    late = fields.Boolean('Late', readonly=True)

    def action_create_orders(self):
        """선택한 계획 오더로 공급사별 견적 요청(초안)과 제조 오더(확정)를 만들고 다시 계산한다.

        견적 요청은 구매 담당이 확인하도록 초안으로 둔다. 초안도 공급으로 세기 때문에 다시 눌러도 중복 발주되지 않는다.
        제조 오더는 확정해야 부품 소요가 재고 예측에 잡힌다. 시작일은 '발주일'이다. 지났어도 그대로 두어야
        완료일(시작일 + 제조 리드타임)이 필요일과 맞고, 다시 계산했을 때 같은 오더가 또 제안되지 않는다.
        """
        company = self.env.company
        Line = self.env['mp.plan.line']
        orders = self.filtered(lambda o: o.company_id == company and o.qty > 0)
        no_vendor = orders.filtered(lambda o: o.make_or_buy == 'buy' and not o.vendor_id)
        rfqs = self.env['purchase.order']
        for vendor, buy in (orders - no_vendor).filtered(lambda o: o.make_or_buy == 'buy').grouped('vendor_id').items():
            rfqs |= rfqs.create({
                'partner_id': vendor.id,
                'company_id': company.id,
                'origin': _('Material Plan'),
                'order_line': [Command.create({
                    'product_id': o.product_id.id,
                    'product_qty': o.qty,
                    'product_uom_id': o.uom_id.id,
                    'date_planned': Line._mp_utc(o.need_date),
                }) for o in buy],
            })
        mos = self.env['mrp.production']
        for o in orders.filtered(lambda o: o.make_or_buy == 'make'):
            mos |= mos.create({
                'product_id': o.product_id.id,
                'product_qty': o.qty,
                'product_uom_id': o.uom_id.id,
                'bom_id': o.bom_id.id,
                'company_id': company.id,
                'date_start': Line._mp_utc(o.order_date),
                'origin': _('Material Plan'),
            })
        mos.action_confirm()
        skipped = ', '.join(no_vendor.product_id.mapped('display_name'))
        Line._mp_compute()  # 지금 줄과 계획 오더(self)는 지워지고 새로 만들어진다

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


class MpPlanReschedule(models.Model):
    """재일정 메시지: 이미 있는 구매 발주·제조 오더의 입고일을 당기거나 미루거나, 취소해도 된다는 제안.

    문서를 직접 고치지 않는다. 공급사·생산 담당과 확인한 뒤 사람이 바꾼다. 바꾸고 다시 계산하면 메시지가 사라진다.
    """
    _name = 'mp.plan.reschedule'
    _description = 'Material Plan Reschedule Message'
    _order = 'new_date, current_date, id'  # 취소(새 날짜 없음)는 맨 아래

    line_id = fields.Many2one('mp.plan.line', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='line_id.company_id', store=True)
    product_id = fields.Many2one(related='line_id.product_id', store=True)
    uom_id = fields.Many2one(related='line_id.uom_id')
    action = fields.Selection([('in', 'Expedite'), ('out', 'Postpone'), ('cancel', 'Cancel')], readonly=True,
                              help="Expedite: needed before it arrives. Postpone: not needed until the new date. "
                                   "Cancel: not needed at all with the current demand.")
    res_model = fields.Char(readonly=True)
    res_id = fields.Integer(readonly=True)
    document = fields.Char('Document', readonly=True)
    partner_id = fields.Many2one('res.partner', 'Vendor', readonly=True)
    current_date = fields.Date('Current Date', readonly=True, help="Scheduled receipt date now.")
    new_date = fields.Date('New Date', readonly=True, help="The date it is actually needed.")
    qty = fields.Float('Quantity', digits='Product Unit', readonly=True, aggregator=False)  # 품목이 섞여 합계는 의미 없음

    def action_open_document(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': self.res_model,
            'res_id': self.res_id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }
