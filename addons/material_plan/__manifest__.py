{
    'name': 'Material Plan: Multi-level Shortage and Order Proposals',
    'version': '19.0.1.2.0',
    'category': 'Manufacturing/Manufacturing',
    'summary': 'Time-phased net requirements through every BOM level, order-by dates, purchase/manufacturing proposals and reschedule messages',
    'description': """
Simple MRP run for a small manufacturer:

* Uses the same open stock moves as Odoo's forecast, with their dates, so confirmed sales orders,
  purchase orders and manufacturing orders are all counted on the day they happen.
* Rolls stock forward day by day; each day it goes negative becomes a planned order.
  Order-by date = need date - lead time (vendor lead time, or the BOM's manufacturing lead time).
* Walks the BOMs level by level (low-level code), so a component used at several levels is netted once
  with its total requirement.
* Draft RFQs count as supply, so pressing "Create Orders" twice does not order twice.
* Buy lines respect the vendor's minimum quantity; make lines become confirmed manufacturing orders.
* Reschedule messages: confirmed purchase and manufacturing orders that arrive too late are pulled in
  before new orders are proposed; ones that arrive too early or are not needed are flagged to postpone or cancel.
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
