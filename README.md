# Retail Stock Replenishment Request
 
Custom Odoo addon: store staff create a stock request, an authorized manager
approves it, and Odoo creates a linked internal transfer using standard Inventory.
 
- **Odoo version:** 19.0 Community
- **Technical name:** `stock_replenishment_request`
- **Depends on:** `stock` only. No core code is changed.
 
## Features
 
| Area | Behaviour |
|---|---|
| Request | Menu (Inventory → Operations), list, form and search views. Each request has a company, source and destination locations, product lines (product, quantity) and a status. It reuses standard products and locations. |
| Approval | **Approve** creates one internal `stock.picking` with matching moves, confirms it (it is **not** validated), links it to the request and sets the status to **Approved**. |
| Cancel | **Cancel** (managers only) sets the request to **Cancelled** and also cancels its linked transfer. It is blocked if the transfer is already done. |
| Locked transfer | The generated transfer is flagged `replenishment_locked`. Its products, demand and locations cannot be changed, it must be delivered in full (no partial delivery, no backorder), and it can only be cancelled through the request. |
| Report | **Inventory → Reporting → Replenishment Summary** prints a PDF for a period (Today, This Month, This Year or Custom dates) and a company. It counts approved, pending approval, pending transfer, done and cancelled requests, and can list the products of pending requests. Details: [module README](stock_replenishment_request/README.md). |
| Access | Staff (Inventory: **User**) create and edit drafts. Only Inventory: **Administrator** can approve or cancel. Multi-company record rules limit access to the user's allowed companies. |
 
Status flow: `Draft → Approved`, with `Draft / Approved → Cancelled`. The brief asks for
Draft and Approved; Cancelled is an extra state for correcting mistakes. There is
deliberately no "reset to draft", so an approved request can never become editable again.
 
### Usability additions
 
- **Approver + activity:** the request has an optional *Approver* field, limited to inventory
  managers of the request's company. On save, the approver gets an "Approve Replenishment"
  activity. If the approver is changed, the activity moves to the new approver (no duplicate).
  Approving marks it done, and cancelling removes it. Any inventory manager of the company can
  still approve. There is also a "To Approve by Me" search filter.
- **Transfer status on the request:** the list, the form and the smart button show the linked
  transfer's live status (Waiting / Ready / Done / Cancelled).
- **On hand at source:** each product line shows the current on-hand quantity in the source
  location (sub-locations included), in red when it is less than the requested quantity. This
  is informational only and does not block approval, because availability checks are out of scope.
 
### Locked transfer (all in the backend)
 
The transfer is still processed the normal Odoo way: Check Availability, set quantities, Validate.
Only what was approved is frozen. On a transfer with `replenishment_locked = True`:
 
- `stock.move`: product, demand (`product_uom_qty`), UoM, locations and picking cannot be
  changed. Products cannot be added (including through the picking form) or removed.
- `stock.picking`: locations, operation type, company, shipping policy, the lock flag, the
  request link and Odoo's *Unlock* (`is_locked`) cannot be changed. The transfer cannot be
  deleted.
- **Cancel** on the transfer is refused for everyone (managers too). Cancelling the request is
  the only way, so the rule "only managers can cancel" also covers the transfer.
- **Full delivery only:** validation is refused unless every move's quantity equals its demand
  (`_pre_action_done_hook` and `_action_done`). This blocks partial delivery, backorders and
  extra quantities. The shipping policy is set to *When all products are ready*.
- Writing a field with its current value is not treated as an edit, because Odoo itself
  sometimes rewrites values.
- The picking form shows a banner and a **Request** smart button, and the locked fields are
  read-only.
- Other transfers are not affected.
 
### Approval checks (all in the backend)
 
- At least one product line
- All quantities greater than 0
- Source and destination are different
- Both locations are `internal` and belong to the request's company
- Products belong to the request's company (or are shared)
 
### Backend security (not only hidden buttons)
 
- `action_approve()` and `action_cancel()` check the manager group and record rules
  (`check_access('write')`).
- Values for `state` (other than draft), `picking_id` and the approved/cancelled by/date fields
  are rejected when passed to `write()` or `create()` (for example by a crafted RPC call).
  `create()` also ignores defaults for these fields, both `default_*` context keys and stored
  `ir.default` values, so a new request always starts as a plain draft. Only the Approve and
  Cancel methods can set them, using a private in-process token that cannot be sent from a client.
- Approved and cancelled requests are locked. Header fields, approver, and product lines
  (create/write/unlink on the line model) are all blocked. A request linked to a transfer
  cannot be deleted.
- Repeated approval raises an error, so no duplicate transfer is created. A cancelled request
  cannot be approved. The rows are locked with `SELECT ... FOR UPDATE` during approve/cancel as
  a cheap guard against a double click.
- Multi-company: global `ir.rule` on both models plus `check_company=True` on related fields.
 
## Setup
 
1. Copy `stock_replenishment_request` into your addons path.
2. Restart Odoo, then go to **Apps → Update Apps List**.
3. Install **Retail Stock Replenishment Request**. It installs Inventory if needed.
 
```bash
./odoo-bin -d replenishment_db --addons-path=addons,/path/to/custom_addons \
    -i stock_replenishment_request
```
 
## Sample data
 
1. **Inventory → Configuration → Settings** → enable **Storage Locations** (this is required to
   use more than one internal location and the internal transfer type).
2. **Inventory → Configuration → Locations** → create `Store B` (type *Internal*) with parent
   `WH`. The warehouse stock location `WH/Stock` acts as the *Central Warehouse*.
3. **Inventory → Products → Products** → create `Rice` and `Milk` (type *Goods*, *Track
   Inventory* ticked). On each product use **On Hand → New** to set 100 units in `WH/Stock`.
   The transfer can then be fully reserved and validated, and "On Hand (Source)" has values.
4. **Settings → Users & Companies → Users**:
   - `Store Staff`: Inventory = **User**
   - `Manager`: Inventory = **Administrator**
5. Optional multi-company test: create *Company B* (Settings → Users & Companies → Companies)
   and a user allowed only in Company B, with Inventory = **Administrator**.
 
## Verify the workflow
 
1. Log in as **Store Staff** → **Inventory → Operations → Replenishment Requests → New**.
2. Source `WH/Stock`, destination `WH/Store B`, Approver = `Manager`,
   lines: Rice × 20, Milk × 50 → Save.
   - The request gets a reference like `RPL/2026/00001` in **Draft**.
   - Staff do **not** see the Approve or Cancel buttons.
   - The "On Hand (Source)" column shows current stock at `WH/Stock`.
   - `Manager` has a new "Approve Replenishment" activity (clock icon in the top bar).
3. Log in as **Manager** → open the request → **Approve**.
   - The status becomes **Approved**, and the **Transfer** smart button opens a `WH/INT/xxxxx`
     internal transfer with the same products, quantities and locations, in *Waiting/Ready*
     state (not done). The request shows this status as a badge.
   - The approval activity is marked done.
   - The form and lines become read-only, and the chatter logs the approval.
4. Open the transfer (as Staff or Manager):
   - A banner says it comes from the request. Product, Demand, From and To are read-only, and
     there is no Cancel button.
   - Set a quantity lower than the demand → **Validate** → error (no partial delivery).
   - Set the full quantities → **Validate** → Done. The request shows *Transfer: Done*.
5. On another approved request (transfer not done), as **Manager**, click **Cancel** and confirm.
   - The request becomes **Cancelled**, and the linked transfer is **Cancelled** too.
   - The request stays read-only and cannot be approved again.
   - Use **Duplicate** (gear menu) to raise a corrected request.
6. Negative checks:
   - Approve with no lines, quantity 0, or the same source and destination → error.
   - Pick a location of another company → company inconsistency error.
   - A user of another company cannot see, approve or cancel the request.
   - Approve a request, validate its transfer, then try Cancel → the button is hidden, and the
     backend also refuses.
 
## Automated tests
 
23 tests in `stock_replenishment_request/tests/`:
 
| File | Tests | Covers |
|---|---|---|
| `test_replenishment_request.py` | 17 | Approve, cancel and full delivery; approval checks; locked requests and transfers; staff cannot approve or set the status, including through crafted values or defaults; multi-company access |
| `test_replenishment_report.py` | 6 | Counts for a period, preset periods, pending products, report HTML, multi-company access |
 
Run them from the Odoo root on a **test database** that already has the module installed
(`-u` upgrades the module there):
 
```bash
./odoo-bin -c odoo.conf -d <test_db> -u stock_replenishment_request \
    --test-enable --test-tags /stock_replenishment_request \
    --stop-after-init --http-port=8099
```
 
Expected result: `0 failed, 0 error(s) of 23 tests`. The PDF output and the browser screens are
not tested automatically.
 
## Known limitations
 
- There is no "reset to draft". A mistake is fixed by Cancel + Duplicate, which keeps the
  audit trail.
- Full delivery only: if stock is short, the transfer waits until stock is available, or a
  manager cancels the request and raises a new one.
- Lots/serial numbers and detailed move lines are not restricted. Only the approved demand
  is locked.
- A *Return* of a done transfer is a normal, unlocked transfer.
- There is no stock availability check and no inter-company transfer (both out of scope).
- The approver activity is a notification only. Approval is not restricted to the chosen approver.
- Only rows are locked during approve/cancel. Advanced concurrency handling is out of scope.
- The internal operation type comes from the source location's warehouse, with a fallback to
  any internal type of the company.
 
