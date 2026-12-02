import re

from odoo import api, models


def format_brn(value):
    """사업자등록번호를 000-00-00000 모양으로. 숫자가 10자리가 아니면 그대로 둔다."""
    if not value:
        return value
    digits = re.sub(r'\D', '', value)
    if len(digits) != 10:
        return value
    return f'{digits[:3]}-{digits[3:5]}-{digits[5:]}'


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _kr_brn_applies(self, vals):
        country_id = vals.get('country_id') if 'country_id' in vals else (self.country_id.id if self else False)
        kr = self.env.ref('base.kr').id
        return country_id == kr or (not country_id and self.env.company.country_id.id == kr)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('vat') and self._kr_brn_applies(vals):
                vals['vat'] = format_brn(vals['vat'])
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('vat'):
            for partner in self:
                if partner._kr_brn_applies(vals):
                    vals = dict(vals, vat=format_brn(vals['vat']))
                    break
        return super().write(vals)
