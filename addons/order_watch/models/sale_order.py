from odoo import _, models
from odoo.exceptions import UserError
from odoo.tools.misc import formatLang


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def action_confirm(self):
        if not self.env.user.has_group('order_watch.group_credit_override'):
            for order in self:
                order._ow_check_credit_limit()
        return super().action_confirm()

    def _ow_uninvoiced_backlog(self, partner):
        """확정된 수주 중 아직 청구 안 된 금액(세금 포함, 회사 통화). 출하 여부와 상관없다."""
        lines = self.env['sale.order.line'].sudo().search([
            ('order_id.partner_id', 'child_of', partner.id),
            ('order_id.company_id', '=', self.company_id.id),
            ('state', '=', 'sale'),
            ('display_type', '=', False),
            ('product_uom_qty', '>', 0),
        ])
        total = 0.0
        for line in lines:
            remaining = max(line.product_uom_qty - line.qty_invoiced, 0.0)
            total += line.price_total * remaining / line.product_uom_qty / (line.order_id.currency_rate or 1.0)
        return total

    def _ow_check_credit_limit(self):
        """수주 확정 전 여신 확인: 미수 잔액 + 청구 전 수주 + 이 주문 금액 > 한도이면 막는다.

        Odoo 표준은 견적 화면에 노란 경고만 띄운다(account.move._build_credit_warning_message).
        여기서는 확정 자체를 막는다. 표준의 credit_to_invoice는 '청구할 수 있는 금액'이라
        출하 기준 청구 품목은 출하 전까지 0으로 잡힌다. 제조업 여신에서는 출하 전 수주도
        위험 노출이므로, 청구 안 된 수주 잔액 전체를 직접 더한다(_ow_uninvoiced_backlog).
        """
        self.ensure_one()
        order = self.with_company(self.company_id)
        if not order.company_id.account_use_credit_limit:
            return
        partner = order.partner_id.commercial_partner_id.sudo()
        limit = partner.credit_limit
        if not limit:
            return
        current = order.amount_total / (order.currency_rate or 1.0)
        backlog = order._ow_uninvoiced_backlog(partner)
        used = partner.credit + backlog + current
        if used <= limit:
            return
        cur = order.company_id.currency_id
        raise UserError(_(
            "Credit limit exceeded for %(partner)s.\n"
            "Receivable %(credit)s + uninvoiced orders %(to_invoice)s + this order %(current)s = %(used)s "
            "(limit %(limit)s).\n"
            "Ask a user with \"Credit Limit Override\" to confirm this order.",
            partner=partner.name,
            credit=formatLang(self.env, partner.credit, currency_obj=cur),
            to_invoice=formatLang(self.env, backlog, currency_obj=cur),
            current=formatLang(self.env, current, currency_obj=cur),
            used=formatLang(self.env, used, currency_obj=cur),
            limit=formatLang(self.env, limit, currency_obj=cur),
        ))
