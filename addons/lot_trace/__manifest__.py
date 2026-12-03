{
    'name': 'Lot Trace: Common Cause and Recall Scope',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Inventory',
    'summary': 'From customer complaint lots, find the shared component lot, then list affected lots, customers and stock, and quarantine it',
    'description': """
Quality case for lot-tracked products (for example automotive-grade parts):

* Complaint lots: walk down the manufacturing orders to every component lot, and rank the component lots
  that the complaint lots have in common (with vendor and receipt).
* Suspect lot: walk up to every lot made from it, the customers it was shipped to (with sales order and quantity,
  returns subtracted) and the stock still on hand.
* Quarantine: one internal transfer that moves the on-hand affected lots to a quarantine location
  outside the warehouse stock, so they are not reserved for deliveries.
""",
    'depends': ['mrp', 'sale_stock', 'purchase_stock'],
    'data': [
        'security/ir.model.access.csv',
        'data/lot_trace_data.xml',
        'views/lot_trace_views.xml',
    ],
    'author': 'song-circle',
    'license': 'LGPL-3',
    'installable': True,
}
