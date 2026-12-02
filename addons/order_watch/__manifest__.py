{
    'name': 'Order Watch: Delivery Delays, Credit Limit, AR Aging',
    'version': '19.0.1.0.0',
    'category': 'Sales/Sales',
    'summary': 'Late order lines, blocking sales confirmation over credit limit, receivable aging report',
    'description': """
Manufacturing order-to-cash checks:

* Late order lines: remaining quantity to deliver and days late per sales order line.
* Credit limit: block sales order confirmation when receivable + uninvoiced orders + this order exceed
  the customer's credit limit. Users in "Credit Limit Override" can still confirm.
* Receivable aging: open receivable amounts by customer, bucketed by days past due (SQL view).
""",
    'depends': ['sale_stock', 'account'],
    'data': [
        'security/order_watch_groups.xml',
        'security/ir.model.access.csv',
        'views/sale_order_line_views.xml',
        'views/ar_aging_views.xml',
    ],
    'author': 'song-circle',
    'license': 'LGPL-3',
    'installable': True,
}
