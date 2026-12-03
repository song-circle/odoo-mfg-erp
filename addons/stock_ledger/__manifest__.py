{
    'name': 'Stock Ledger: Monthly Receipts and Issues by Product',
    'version': '19.0.1.1.0',
    'category': 'Inventory/Inventory',
    'summary': 'Opening, receipts (purchase, production, returns), issues (sales, production use) and closing '
               'quantity and value per product for a period, checked against on-hand stock, printable as PDF',
    'description': """
Stock ledger (Korean "수불부") for a period and a warehouse:

* Per product: opening quantity and value, receipts split into purchase / production / customer returns / other,
  issues split into sales / production use / other, and closing quantity and value.
* Values are the values Odoo put on each stock move.
* Check column: on-hand quantity at the end date minus the ledger closing quantity. Anything other than zero
  means stock changed without a stock move.
* Drill down from a line to the move lines behind it, and print the ledger as a landscape PDF.
* Monthly close: fix each month at the monthly total average cost (opening + receipts), carry the closing
  into next month's opening, compare with Odoo's valuation, and block stock moves dated in closed months.
""",
    'depends': ['stock_account'],
    'data': [
        'security/ir.model.access.csv',
        'views/stock_ledger_views.xml',
        'report/stock_ledger_report.xml',
        'views/stock_close_views.xml',
    ],
    'author': 'song-circle',
    'license': 'LGPL-3',
    'installable': True,
}
