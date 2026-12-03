{
    'name': 'Manufacturing Cost: Monthly Actual Cost per Manufacturing Order',
    'version': '19.0.1.0.0',
    'category': 'Manufacturing/Manufacturing',
    'summary': 'At the monthly stock close, cost each finished manufacturing order with the month\'s average '
               'material costs and allocated conversion cost, and value production receipts at that actual cost',
    'description': """
Monthly actual cost (Korean "제조원가 계산") on top of the monthly stock close of stock_ledger:

* Enter the month's conversion cost (labour and factory overhead) when closing the month.
* It is allocated to the manufacturing orders finished in the month by standard minutes
  (standard minutes per unit on the product x quantity produced).
* Material cost of an order = components consumed x the month's total average cost of each component.
* Products are costed bottom-up (parts, then sub-assemblies, then finished goods), so a sub-assembly made
  this month enters its parent at its actual cost.
* Production receipts in the close are valued at this actual cost instead of Odoo's standard cost, so the
  finished goods' average cost, issues and closing value follow from it.
* Cost sheet per order: components, material, conversion, unit cost, and the difference from Odoo's value.
""",
    'depends': ['stock_ledger', 'mrp'],
    'data': [
        'security/ir.model.access.csv',
        'views/mfg_cost_views.xml',
    ],
    'author': 'song-circle',
    'license': 'LGPL-3',
    'installable': True,
}
