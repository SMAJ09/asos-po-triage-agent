# Child PO Split Rules

Owner: Merch Operations
Last reviewed: 2025-07-20

Governs when a parent PO should be sub-divided into one or more child POs.

## §1 When to Split

A parent PO **should be split** into child POs when any of the following holds:

- Confirmed quantity is less than **60% of ordered quantity** AND the outstanding gap exceeds **£10,000** in value. A child PO is raised for the shortfall.
- The PO covers both Retail and Wholesale channels (mixed-channel POs are not permitted at goods receipt — split before receipting).
- Partial delivery with a confirmed second shipment more than 14 days after the first.
- Supplier requests a split for warehousing or capacity reasons (must be logged with the reason code).

## §2 Sizing Rules

- Each child PO must be **at least £2,500** in value. Smaller shortfalls are written off through the under-delivery reconciliation process, not split.
- A parent may have **at most 3 child POs**. If more splits are needed, cancel and re-raise the parent.
- Child POs inherit the supplier, currency, and category of the parent. They receive a new `po_id` and the parent's `po_id` is recorded as `parent_po_id`.

## §3 Retail vs Wholesale Split Logic

When a mixed-channel parent PO is split:

- The Retail child PO takes the SKUs flagged with `channel: retail` in the master SKU file.
- The Wholesale child PO takes the SKUs flagged with `channel: wholesale`.
- If a SKU is dual-channel, allocate to Retail first, Wholesale second, by the demand forecast proportion for the upcoming 8-week window.

## §4 Sign-Off

Splits below £25,000 total parent value: Merch Planner approval.
Splits £25,000 – £100,000: Senior Merch Planner approval.
Splits above £100,000: Head of Buying approval.

## §5 Audit

Record the parent → child mapping in the PO Audit Ledger. Child POs must reference the parent via `parent_po_id` and the split reason code (`shortfall`, `channel`, `partial_delivery`, `supplier_request`).
