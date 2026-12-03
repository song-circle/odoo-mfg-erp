{
    'name': 'Purchase Approval: Purchase Requests with Amount-Based Approval Lines',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Purchase',
    'summary': 'Purchase requests approved step by step (team lead, plant manager, CEO by amount), '
               'rejection with comments and resubmission, substitutes, RFQs per vendor, '
               'and purchase orders over a limit blocked without an approved request',
    'description': """
Purchase request and approval (Korean "구매 품의 / 결재"):

* Anyone can write a purchase request: products, quantities, estimated prices, vendors, needed dates, reason.
* The approval line is built from amount-based steps: each step applies when the request total reaches its
  minimum amount (for example team lead from 0, plant manager from 1,000,000, CEO from 10,000,000).
* Approvers approve in order. The current approver gets an activity. Rejection needs a comment; the requester
  edits and resubmits, and the history of every round is kept.
* Substitutes: an approver names a substitute until a date; the substitute's approval is recorded as such.
* On final approval, requests for quotation are created, one per vendor.
* Purchase orders at or above the company's approval limit cannot be confirmed without an approved request,
  and not above the approved amount for that vendor.
""",
    'depends': ['purchase'],
    'data': [
        'security/purchase_approval_security.xml',
        'security/ir.model.access.csv',
        'data/purchase_approval_data.xml',
        'views/purchase_approval_views.xml',
    ],
    'author': 'song-circle',
    'license': 'LGPL-3',
    'installable': True,
}
