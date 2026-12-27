# Retail Stock Replenishment Request

Store staff create stock replenishment requests; an inventory manager approves
them and Odoo creates a linked, locked internal transfer.

## Replenishment Summary report

Menu: **Inventory > Reporting > Replenishment Summary**.

Choose a period (Today, This Month, This Year or Custom dates) and a company,
then click **Print PDF**. Days are counted in your timezone and the end date
is included. The PDF shows five counts for the period:

| Count            | Requests counted                                              |
|------------------|---------------------------------------------------------------|
| Approved         | approved in the period                                        |
| Pending approval | still in Draft, created in the period                         |
| Pending transfer | approved in the period, transfer not done and not cancelled   |
| Done             | approved in the period, transfer done                         |
| Cancelled        | cancelled in the period                                       |

Tick **Show pending products** to add one row per product line of every
pending request (pending approval or pending transfer), with source and
destination, transfer and transfer status.

The report reads records with your own access rights, so you only see
requests of companies you are allowed to access.

Note: Odoo only shows the *Inventory > Reporting* menu to Inventory
Administrators. Inventory Users have access to the wizard, but they see this
menu entry only if they can see the Reporting menu.

## Tests

```
./odoo-bin -d test_db -u stock_replenishment_request --test-enable \
    --test-tags /stock_replenishment_request --stop-after-init
```
