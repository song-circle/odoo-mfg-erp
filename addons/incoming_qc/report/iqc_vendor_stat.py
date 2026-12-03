from odoo import fields, models
from odoo.tools import SQL


class IqcVendorStat(models.Model):
    """공급사별 수입검사 실적. 판정이 끝난 검사만 센다(대기는 뺌).

    불합격률 = 불합격 판정 건수 / 판정 건수(특채도 불합격 판정이었으므로 불합격에 넣는다).
    PPM = 샘플에서 나온 불량 수 / 검사한 샘플 수 × 1,000,000.
    """
    _name = 'iqc.vendor.stat'
    _description = 'Vendor Incoming Quality'
    _auto = False
    _order = 'reject_rate desc, partner_id'
    _depends = {'iqc.inspection': ['partner_id', 'company_id', 'state', 'qty', 'sample_size', 'defect_qty']}

    partner_id = fields.Many2one('res.partner', 'Vendor', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    inspection_count = fields.Integer('Inspections', readonly=True)
    rejected_count = fields.Integer('Rejected', readonly=True)
    reject_rate = fields.Float('Rejection Rate (%)', readonly=True, digits=(16, 1), aggregator=False)
    received_qty = fields.Float('Received Qty', readonly=True)
    sample_qty = fields.Integer('Sampled', readonly=True)
    defect_qty = fields.Integer('Defects', readonly=True)
    ppm = fields.Integer('Defects per Million (PPM)', readonly=True, aggregator=False)
    pending_count = fields.Integer('Waiting', readonly=True)

    @property
    def _table_query(self):
        return SQL("""
            SELECT MIN(id) AS id, partner_id, company_id,
                   COUNT(*) FILTER (WHERE state <> 'pending') AS inspection_count,
                   COUNT(*) FILTER (WHERE state IN ('rejected', 'returned', 'concession')) AS rejected_count,
                   ROUND(100.0 * COUNT(*) FILTER (WHERE state IN ('rejected', 'returned', 'concession'))
                         / NULLIF(COUNT(*) FILTER (WHERE state <> 'pending'), 0), 1) AS reject_rate,
                   COALESCE(SUM(qty) FILTER (WHERE state <> 'pending'), 0) AS received_qty,
                   COALESCE(SUM(sample_size) FILTER (WHERE state <> 'pending'), 0) AS sample_qty,
                   COALESCE(SUM(defect_qty) FILTER (WHERE state <> 'pending'), 0) AS defect_qty,
                   ROUND(1000000.0 * SUM(defect_qty) FILTER (WHERE state <> 'pending')
                         / NULLIF(SUM(sample_size) FILTER (WHERE state <> 'pending'), 0)) AS ppm,
                   COUNT(*) FILTER (WHERE state = 'pending') AS pending_count
              FROM iqc_inspection
             GROUP BY partner_id, company_id
        """)
