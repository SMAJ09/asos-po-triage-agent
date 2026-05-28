# Variance Detection SOP

Owner: Merch Planning
Last reviewed: 2025-08-15

Defines how PO variances are detected, classified, and routed for action.

## §1 Variance Definitions

Three independent variance types are tracked for every PO:

- **Quantity variance (Qty Var %)** = (confirmed_qty − ordered_qty) / ordered_qty × 100.
- **Value variance (Val Var %)** = (confirmed_value_gbp − ordered_value_gbp) / ordered_value_gbp × 100.
- **ETA variance (ETA Slip)** = confirmed_eta − original_eta, in calendar days.

The PO's **overall severity** is the highest tier reached by any of the three.

## §2 Severity Tiers

| Tier      | Qty Var %      | Val Var %      | ETA Slip (days) |
|-----------|----------------|----------------|-----------------|
| low       | ≤ 5%           | ≤ 5%           | ≤ 7             |
| medium    | 5% – 10%       | 5% – 10%       | 8 – 14          |
| high      | 10% – 25%      | 10% – 25%      | 15 – 30         |
| critical  | > 25%          | > 25%          | > 30            |

Negative variances (under-delivery) are tiered using absolute value.

## §3 Auto-Action vs Human-Review Boundaries

- **Low** severity, PO value < £10,000: auto-amend, no human review.
- **Low or Medium** severity, PO value £10,000 – £50,000: recommend amend, Merch Planner approves.
- **High** severity OR PO value £50,000 – £250,000: recommend amend or split, Senior Merch Planner approves.
- **Critical** severity OR PO value > £250,000: escalate, no auto-action.
- If two variance dimensions land in different tiers, use the higher one.

## §4 ETA Variance Handling

If ETA Slip exceeds 14 days, the backorder reconciliation pathway must be consulted regardless of qty/value variance — customer-comms thresholds may apply.

## §5 Reporting

Variance metrics roll up nightly into the Merch Ops dashboard. Any PO flagged **critical** triggers an alert in the merch-ops Slack channel within 15 minutes of detection.
