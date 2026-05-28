# Backorder Reconciliation

Owner: Customer Operations × Merch Planning
Last reviewed: 2025-09-10

Defines when a backorder is raised against a PO, how customers are notified, and the maximum permissible delay.

## §1 Backorder Creation

A backorder is raised when:

- Confirmed quantity is below ordered quantity AND the shortfall cannot be filled from another open PO within 7 days.
- ETA slip exceeds 14 days for SKUs already on a published go-live date.
- Supplier confirms inability to deliver any of the ordered quantity (full backorder).

Backorders inherit the PO's value band for sign-off but always require **at minimum Senior Merch Planner** approval, even on low-value POs, because of customer-comms impact.

## §2 Customer Comms Thresholds

| Backorder duration  | Action                                       |
|---------------------|----------------------------------------------|
| ≤ 7 days            | No customer notification (silent fix).        |
| 8 – 21 days         | Automated apology email + revised ETA.        |
| 22 – 45 days        | Apology + refund offer + revised ETA.         |
| > 45 days           | Cancel customer orders, refund, escalate PO.  |

## §3 Maximum Permissible Delay

No backorder may remain open longer than **45 calendar days**. At 45 days the PO must be escalated for cancellation and the customer orders refunded automatically.

## §4 Interaction with Variance SOP

If a PO is flagged with ETA Slip > 14 days, the variance SOP defers to this document for ETA-driven action. The variance severity tier still applies for sign-off routing but does not override the customer-comms requirement here.

## §5 Audit

All backorders must be logged in the Backorder Register with: PO id, SKU, shortfall qty, ETA at creation, current ETA, customer-comms tier applied, resolution date.
