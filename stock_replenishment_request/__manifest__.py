{
    "name": "Retail Stock Replenishment Request",
    "version": "19.0.1.3.1",
    "summary": "Store staff request stock, managers approve, Odoo creates an internal transfer",
    "description": """
Store staff create stock replenishment requests; an inventory manager approves
them and Odoo creates a linked internal transfer (not validated). The transfer
is locked: products, demand and locations cannot change, it must be delivered
in full, and it can only be cancelled from the request.
See README.md for setup, sample data and verification steps.
""",
    "category": "Inventory/Inventory",
    "author": "Karim Ullah Chowdhury",
    "license": "LGPL-3",
    "depends": ["stock"],
    "data": [
        "security/ir.model.access.csv",
        "security/replenishment_security.xml",
        "data/ir_sequence_data.xml",
        "data/mail_activity_type_data.xml",
        "views/replenishment_request_views.xml",
        "views/stock_picking_views.xml",
        "wizard/replenishment_report_wizard_views.xml",
        "report/replenishment_summary_report.xml",
    ],
    "installable": True,
    "application": False,
}