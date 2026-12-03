{
    'name': 'Incoming Inspection: AQL Sampling, Hold, Return to Vendor',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Inventory',
    'summary': 'Hold received parts until inspected, sample size and accept number from ISO 2859-1, '
               'release, reject and return to vendor, vendor quality rates',
    'description': """
Incoming quality control for purchased parts:

* Mark a product "Incoming Inspection Required" and pick its AQL.
* When a vendor receipt is validated, those parts move at once to an inspection hold location outside
  the warehouse stock, so deliveries and manufacturing cannot use them. One inspection per product and receipt.
* Sample size and accept/reject numbers come from ISO 2859-1 (normal inspection, general level II, single sampling).
* Enter the defects found in the sample and judge: accepted parts go to stock, rejected parts to a reject location.
* Rejected parts: create the return to the vendor, or (inventory managers only, with a reason) accept by concession.
* Vendor quality: inspections, rejection rate and defects per million sampled parts per vendor.
""",
    'depends': ['purchase_stock'],
    'data': [
        'security/ir.model.access.csv',
        'data/incoming_qc_data.xml',
        'views/incoming_qc_views.xml',
    ],
    'author': 'song-circle',
    'license': 'LGPL-3',
    'installable': True,
}
