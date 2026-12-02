from odoo import fields, models
from odoo.tools import SQL


class ArAging(models.Model):
    """매출채권 연령 분석. Community 버전에는 이 보고서가 없어서 SQL 뷰로 만든다.

    대상: 전기된 전표의 매출채권 계정 줄 중 아직 남은 금액(amount_residual)이 있는 것.
    경과일 = 오늘 - 만기일(만기일이 없으면 전표일).
    """
    _name = 'ow.ar.aging'
    _description = 'Receivable Aging'
    _auto = False
    _rec_name = 'move_id'
    _order = 'days_overdue desc'
    # 같은 트랜잭션에서 방금 바꾼 전표도 보이게, 조회 전에 아래 필드를 DB에 먼저 쓰게 한다.
    _depends = {
        'account.move.line': ['account_id', 'partner_id', 'move_id', 'company_id', 'company_currency_id',
                              'date', 'date_maturity', 'amount_residual', 'parent_state'],
        'account.account': ['account_type'],
    }

    partner_id = fields.Many2one('res.partner', string='Customer', readonly=True)
    move_id = fields.Many2one('account.move', string='Journal Entry', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    date = fields.Date(readonly=True)
    date_maturity = fields.Date(string='Due Date', readonly=True)
    days_overdue = fields.Integer(string='Days Overdue', readonly=True, aggregator='max')
    residual = fields.Monetary(string='Open Amount', readonly=True)
    not_due = fields.Monetary(string='Not Due', readonly=True)
    d1_30 = fields.Monetary(string='1-30', readonly=True)
    d31_60 = fields.Monetary(string='31-60', readonly=True)
    d61_90 = fields.Monetary(string='61-90', readonly=True)
    d90_plus = fields.Monetary(string='90+', readonly=True)

    @property
    def _table_query(self):
        return SQL("""
            WITH open_lines AS (
                SELECT aml.id,
                       aml.partner_id,
                       aml.move_id,
                       aml.company_id,
                       aml.company_currency_id AS currency_id,
                       aml.date,
                       COALESCE(aml.date_maturity, aml.date) AS date_maturity,
                       CURRENT_DATE - COALESCE(aml.date_maturity, aml.date) AS days_overdue,
                       aml.amount_residual AS residual
                  FROM account_move_line aml
                  JOIN account_account acc ON acc.id = aml.account_id
                 WHERE acc.account_type = 'asset_receivable'
                   AND aml.parent_state = 'posted'
                   AND aml.amount_residual <> 0
            )
            SELECT id, partner_id, move_id, company_id, currency_id, date, date_maturity, days_overdue, residual,
                   CASE WHEN days_overdue <= 0 THEN residual ELSE 0 END AS not_due,
                   CASE WHEN days_overdue BETWEEN 1 AND 30 THEN residual ELSE 0 END AS d1_30,
                   CASE WHEN days_overdue BETWEEN 31 AND 60 THEN residual ELSE 0 END AS d31_60,
                   CASE WHEN days_overdue BETWEEN 61 AND 90 THEN residual ELSE 0 END AS d61_90,
                   CASE WHEN days_overdue > 90 THEN residual ELSE 0 END AS d90_plus
              FROM open_lines
        """)
