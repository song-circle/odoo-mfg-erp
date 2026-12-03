{
    'name': 'Material Plan: Multi-level Shortage and Order Proposals',
    'version': '19.0.1.0.0',
    'category': 'Manufacturing/Manufacturing',
    'summary': 'Net requirements through every BOM level, with purchase and manufacturing proposals',
    'description': """
Simple MRP run for a small manufacturer:

* Starts from Odoo's forecast (on hand + incoming - outgoing), so confirmed sales orders,
  purchase orders and manufacturing orders are all counted.
* Walks the BOMs level by level (low-level code), so a component used at several levels is netted once
  with its total requirement.
* Draft RFQs count as supply, so pressing "Create Orders" twice does not order twice.
* Buy lines respect the vendor's minimum quantity; make lines become confirmed manufacturing orders.
""",
    'depends': ['mrp', 'purchase_stock', 'sale_stock'],
    'data': [
        'security/ir.model.access.csv',
        'views/material_plan_views.xml',
    ],
    'author': 'song-circle',
    'license': 'LGPL-3',
    'installable': True,
}
