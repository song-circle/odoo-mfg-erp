from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

# 결재가 진행 중일 때 바꾸면 안 되는 품의 내용
LOCKED_FIELDS = {'reason', 'line_ids', 'requester_id', 'company_id', 'date_request'}


class ApprovalRouteStep(models.Model):
    """결재선 규칙: 품의 금액이 최소 금액 이상이면 이 단계가 들어간다."""
    _name = 'pa.route.step'
    _description = 'Purchase Approval Step'
    _order = 'company_id, sequence, min_amount, id'

    sequence = fields.Integer(default=10)
    name = fields.Char('Role', required=True, help="For example Team Lead, Plant Manager, CEO")
    user_id = fields.Many2one('res.users', 'Approver', required=True, domain=[('share', '=', False)])
    min_amount = fields.Monetary('From Amount', help="The step applies when the request total (untaxed) is at least this.")
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')

    @api.model
    def _route(self, company, amount):
        return self.search([('company_id', '=', company.id), ('min_amount', '<=', amount)])


class PurchaseRequest(models.Model):
    """구매 품의: 쓰고 → 상신 → 결재선 순서대로 승인 → 공급사별 견적 요청"""
    _name = 'pa.request'
    _description = 'Purchase Request'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char('Reference', readonly=True, copy=False, default=lambda self: _('New'))
    requester_id = fields.Many2one('res.users', 'Requested By', required=True, default=lambda self: self.env.user,
                                   tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date_request = fields.Date('Request Date', required=True, default=fields.Date.context_today)
    reason = fields.Text('Reason', help="Why it is needed. Approvers decide on this.")
    state = fields.Selection([
        ('draft', 'Draft'), ('pending', 'In Approval'), ('approved', 'Approved'),
        ('rejected', 'Rejected'), ('cancel', 'Cancelled'),
    ], default='draft', required=True, readonly=True, tracking=True, copy=False)
    line_ids = fields.One2many('pa.request.line', 'request_id', copy=True)
    amount_total = fields.Monetary('Total (Untaxed)', compute='_compute_amount', store=True)
    round = fields.Integer('Round', readonly=True, copy=False, help="How many times it was submitted.")
    step_ids = fields.One2many('pa.request.step', 'request_id', readonly=True, copy=False)
    current_step_ids = fields.One2many('pa.request.step', compute='_compute_current_steps')
    pending_step_id = fields.Many2one('pa.request.step', compute='_compute_pending', store=True)
    pending_user_id = fields.Many2one('res.users', 'Waiting For', compute='_compute_pending', store=True)
    can_approve = fields.Boolean(compute='_compute_can_approve', search='_search_can_approve')
    purchase_ids = fields.One2many('purchase.order', 'pa_request_id', 'Requests for Quotation',
                                   groups='purchase.group_purchase_user')
    purchase_count = fields.Integer(compute='_compute_purchase_count')

    @api.depends('line_ids.subtotal')
    def _compute_amount(self):
        for req in self:
            req.amount_total = sum(req.line_ids.mapped('subtotal'))

    @api.depends('step_ids.round', 'round')
    def _compute_current_steps(self):
        for req in self:
            req.current_step_ids = req.step_ids.filtered(lambda s: s.round == req.round)

    @api.depends('step_ids.state')
    def _compute_pending(self):
        for req in self:
            step = req.step_ids.filtered(lambda s: s.state == 'pending')[:1]
            req.pending_step_id = step
            req.pending_user_id = step.user_id

    @api.depends('pending_user_id')
    @api.depends_context('uid')
    def _compute_can_approve(self):
        for req in self:
            req.can_approve = req.state == 'pending' and bool(req._acting_for(req.pending_step_id))

    def _search_can_approve(self, operator, value):
        if operator not in ('in', 'not in'):
            return NotImplemented
        principals = self.env.user | self.env['res.users']._pa_principals_of(self.env.user)
        domain = Domain([('state', '=', 'pending'), ('pending_user_id', 'in', principals.ids)])
        return domain if (True in value) == (operator == 'in') else ~domain

    def _compute_purchase_count(self):
        for req in self:
            # 요청자·결재자가 구매 권한이 없어도 개수는 보이게
            req.purchase_count = self.env['purchase.order'].sudo().search_count([('pa_request_id', '=', req.id)])

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('pa.request') or _('New')
        return super().create(vals_list)

    def write(self, vals):
        if LOCKED_FIELDS & set(vals):
            self._check_editable()
        return super().write(vals)

    def _check_editable(self):
        for req in self:
            if req.state not in ('draft', 'rejected'):
                raise UserError(_("%(name)s is %(state)s. Only draft or rejected requests can be changed.",
                                  name=req.name, state=dict(self._fields['state'].selection)[req.state]))

    def unlink(self):
        if any(req.state != 'draft' or req.round for req in self):
            raise UserError(_("Only requests never submitted can be deleted. Cancel it instead."))
        return super().unlink()

    # 결재 ---------------------------------------------------------------------
    def _acting_for(self, step):
        """지금 사용자가 이 단계를 결재할 수 있으면 원래 결재자를 돌려준다(본인 또는 대결)."""
        user = self.env.user
        if not step:
            return self.env['res.users']
        if step.user_id == user or step.user_id in self.env['res.users']._pa_principals_of(user):
            return step.user_id
        return self.env['res.users']

    def action_submit(self):
        for req in self:
            req._check_editable()
            if not req.line_ids:
                raise UserError(_("Add the products to buy."))
            if not (req.reason or '').strip():
                raise UserError(_("Write why they are needed."))
            missing = req.line_ids.filtered(lambda l: not l.partner_id or l.price_unit <= 0)
            if missing:
                raise UserError(_("Every line needs a vendor and an estimated price: %s",
                                  ', '.join(missing.product_id.mapped('display_name'))))
            route = self.env['pa.route.step']._route(req.company_id, req.amount_total)
            if not route:
                raise UserError(_("No approval line is set for %s. Ask a purchase manager to set approval steps.",
                                  req.company_id.name))
            req.round += 1
            steps = self.env['pa.request.step'].sudo().create([{
                'request_id': req.id, 'round': req.round, 'sequence': i, 'name': s.name, 'user_id': s.user_id.id,
            } for i, s in enumerate(route, 1)])
            req.state = 'pending'
            req.message_post(body=_("Submitted for approval (round %(round)s): %(line)s",
                                    round=req.round, line=' → '.join(f'{s.name} {s.user_id.name}' for s in steps)))
            req._activate(steps[0])

    def _activate(self, step):
        step.sudo().state = 'pending'
        self.activity_schedule(
            'mail.mail_activity_data_todo', user_id=step.user_id.id,
            summary=_("Approve purchase request %s", self.name),
            note=_("%(requester)s, %(amount)s", requester=self.requester_id.name,
                   amount=self.currency_id.format(self.amount_total)))

    def _close_activity(self, step, feedback):
        self.sudo().activity_ids.filtered(lambda a: a.user_id == step.user_id).action_feedback(feedback=feedback)

    def action_approve(self, comment=None):
        self.ensure_one()
        step = self.pending_step_id
        principal = self._acting_for(step)
        if self.state != 'pending' or not principal:
            raise UserError(_("%s is not waiting for your approval.", self.name))
        by = self.env.user
        step.sudo().write({'state': 'approved', 'acted_by': by.id, 'date': fields.Datetime.now(),
                           'comment': comment or False})
        note = _("%(role)s %(user)s approved", role=step.name, user=principal.name)
        if by != principal:
            note = _("%(note)s (substitute: %(by)s)", note=note, by=by.name)
        self._close_activity(step, note)
        self.message_post(body=note + (f": {comment}" if comment else ''))
        nxt = self.current_step_ids.filtered(lambda s: s.state == 'waiting').sorted('sequence')[:1]
        if nxt:
            self._activate(nxt)
        else:
            self.state = 'approved'
            self._create_rfqs()
        return True

    def action_open_reject(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'pa.reject.wizard', 'view_mode': 'form',
                'target': 'new', 'context': {'default_request_id': self.id}}

    def action_reject(self, comment):
        self.ensure_one()
        step = self.pending_step_id
        principal = self._acting_for(step)
        if self.state != 'pending' or not principal:
            raise UserError(_("%s is not waiting for your approval.", self.name))
        if not (comment or '').strip():
            raise UserError(_("Write why it is rejected. The requester fixes the request from it."))
        step.sudo().write({'state': 'rejected', 'acted_by': self.env.user.id, 'date': fields.Datetime.now(),
                           'comment': comment})
        self.current_step_ids.filtered(lambda s: s.state == 'waiting').sudo().state = 'skipped'
        self.state = 'rejected'
        note = _("%(role)s %(user)s rejected: %(comment)s", role=step.name, user=principal.name, comment=comment)
        self._close_activity(step, note)
        self.message_post(body=note, partner_ids=self.requester_id.partner_id.ids)
        return True

    def action_cancel(self):
        for req in self:
            if req.state in ('approved', 'cancel'):
                raise UserError(_("%s is already approved or cancelled.", req.name))
            if self.env.user != req.requester_id and not self.env.user.has_group('purchase.group_purchase_manager'):
                raise UserError(_("Only the requester or a purchase manager can cancel %s.", req.name))
            open_steps = req.current_step_ids.filtered(lambda s: s.state in ('waiting', 'pending'))
            for step in open_steps.filtered(lambda s: s.state == 'pending'):
                req.sudo().activity_ids.filtered(lambda a: a.user_id == step.user_id).unlink()
            open_steps.sudo().state = 'skipped'
            req.state = 'cancel'
        return True

    def _create_rfqs(self):
        """공급사마다 견적 요청 하나. 결재자에게 구매 권한이 없어도 만들어지게 sudo."""
        by_vendor = defaultdict(lambda: self.env['pa.request.line'])
        for line in self.line_ids:
            by_vendor[line.partner_id] |= line
        orders = self.env['purchase.order']
        for vendor, lines in by_vendor.items():
            orders |= self.env['purchase.order'].sudo().with_company(self.company_id).create({
                'partner_id': vendor.id, 'company_id': self.company_id.id, 'origin': self.name,
                'pa_request_id': self.id, 'user_id': self.requester_id.id,
                'order_line': [fields.Command.create({
                    'product_id': l.product_id.id, 'product_qty': l.qty, 'product_uom_id': l.uom_id.id,
                    'price_unit': l.price_unit, 'date_planned': l.date_needed or fields.Date.context_today(self),
                }) for l in lines],
            })
        self.message_post(body=_("Approved. Requests for quotation: %s", ', '.join(orders.mapped('name'))))
        return orders

    def action_open_purchases(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _("Requests for Quotation"), 'res_model': 'purchase.order',
                'view_mode': 'list,form', 'domain': [('pa_request_id', '=', self.id)]}

    def _approved_amount(self, vendor):
        return sum(self.line_ids.filtered(lambda l: l.partner_id == vendor).mapped('subtotal'))


class PurchaseRequestLine(models.Model):
    _name = 'pa.request.line'
    _description = 'Purchase Request Line'
    _order = 'request_id, id'

    request_id = fields.Many2one('pa.request', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='request_id.currency_id')
    product_id = fields.Many2one('product.product', required=True, domain=[('purchase_ok', '=', True)])
    qty = fields.Float('Quantity', digits='Product Unit', required=True, default=1.0)
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    price_unit = fields.Float('Estimated Price', digits='Product Price')
    partner_id = fields.Many2one('res.partner', 'Vendor')
    date_needed = fields.Date('Needed By')
    subtotal = fields.Monetary('Subtotal', compute='_compute_subtotal', store=True)

    @api.depends('qty', 'price_unit')
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.qty * line.price_unit

    @api.onchange('product_id', 'qty')
    def _onchange_product(self):
        """공급사 단가표가 있으면 그 공급사·단가, 없으면 품목 원가"""
        if not self.product_id:
            return
        seller = self.product_id._select_seller(quantity=self.qty, uom_id=self.product_id.uom_id)
        if seller:
            self.partner_id = seller.partner_id
            self.price_unit = seller.price
        elif not self.price_unit:
            self.price_unit = self.product_id.standard_price

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.request_id._check_editable()
        return lines

    def write(self, vals):
        self.request_id._check_editable()
        return super().write(vals)

    def unlink(self):
        self.request_id._check_editable()
        return super().unlink()


class PurchaseRequestStep(models.Model):
    """품의 한 건의 결재선 한 칸. 상신할 때마다(round) 새로 만들고 이전 회차는 이력으로 남긴다."""
    _name = 'pa.request.step'
    _description = 'Purchase Request Approval Step'
    _order = 'request_id, round desc, sequence'

    request_id = fields.Many2one('pa.request', required=True, ondelete='cascade', index=True)
    round = fields.Integer(required=True)
    sequence = fields.Integer(required=True)
    name = fields.Char('Role', required=True)
    user_id = fields.Many2one('res.users', 'Approver', required=True)
    state = fields.Selection([
        ('waiting', 'Waiting'), ('pending', 'Awaiting Approval'), ('approved', 'Approved'),
        ('rejected', 'Rejected'), ('skipped', 'Skipped'),
    ], default='waiting', required=True)
    acted_by = fields.Many2one('res.users', 'Done By')
    substitute = fields.Boolean(compute='_compute_substitute', help="Approved by the approver's substitute")
    date = fields.Datetime('Date')
    comment = fields.Text()

    @api.depends('acted_by', 'user_id')
    def _compute_substitute(self):
        for step in self:
            step.substitute = bool(step.acted_by) and step.acted_by != step.user_id


class RejectWizard(models.TransientModel):
    _name = 'pa.reject.wizard'
    _description = 'Reject Purchase Request'

    request_id = fields.Many2one('pa.request', required=True)
    comment = fields.Text('Reason', required=True)

    def action_reject(self):
        self.request_id.action_reject(self.comment)
        return {'type': 'ir.actions.act_window_close'}


class ResUsers(models.Model):
    _inherit = 'res.users'

    pa_substitute_id = fields.Many2one('res.users', 'Approval Substitute', domain=[('share', '=', False)],
                                       help="Can approve purchase requests on your behalf (for example while on leave).")
    pa_substitute_until = fields.Date('Substitute Until', help="Leave empty for no end date.")

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ['pa_substitute_id', 'pa_substitute_until']

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + ['pa_substitute_id', 'pa_substitute_until']

    @api.model
    def _pa_principals_of(self, user):
        """user를 대결자로 지정한 결재자(기간 안)"""
        today = fields.Date.context_today(self)
        return self.sudo().search([('pa_substitute_id', '=', user.id), '|', ('pa_substitute_until', '=', False),
                                   ('pa_substitute_until', '>=', today)])


class ResCompany(models.Model):
    _inherit = 'res.company'

    pa_po_limit = fields.Monetary(
        'Purchase Request Required From', currency_field='currency_id',
        help="Purchase orders at or above this untaxed amount need an approved purchase request. 0 turns it off.")


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    pa_currency_id = fields.Many2one(related='company_id.currency_id', string='Approval Limit Currency')
    pa_po_limit = fields.Monetary(related='company_id.pa_po_limit', readonly=False, currency_field='pa_currency_id')


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    pa_request_id = fields.Many2one('pa.request', 'Purchase Request', readonly=True, copy=False, index='btree_not_null')

    def _confirmation_error_message(self):
        msg = super()._confirmation_error_message()
        if msg:
            return msg
        limit = self.company_id.pa_po_limit
        amount = self.currency_id._convert(self.amount_untaxed, self.company_id.currency_id, self.company_id,
                                           self.date_order or fields.Date.today())
        if not limit or self.company_id.currency_id.compare_amounts(amount, limit) < 0:
            return False
        req = self.pa_request_id
        if not req or req.state != 'approved':
            return _("%(order)s is %(amount)s, at or above %(limit)s. It needs an approved purchase request.",
                     order=self.name, amount=self.company_id.currency_id.format(amount),
                     limit=self.company_id.currency_id.format(limit))
        approved = req._approved_amount(self.partner_id)
        if self.company_id.currency_id.compare_amounts(amount, approved) > 0:
            return _("%(order)s is %(amount)s, more than the %(approved)s approved in %(request)s. "
                     "Lower it or submit a new request.", order=self.name,
                     amount=self.company_id.currency_id.format(amount),
                     approved=self.company_id.currency_id.format(approved), request=req.name)
        return False
