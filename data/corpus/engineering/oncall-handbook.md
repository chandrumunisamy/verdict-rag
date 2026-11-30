---
title: On-call and Incident Handbook
doc_id: oncall-handbook
effective_date: 2024-11-05
version: "3.0"
status: active
owner: Engineering Operations
---

# On-call and Incident Handbook

## Severity Levels

- SEV1: customer robots halted or unsafe, or a full outage of a customer-facing service.
- SEV2: significant degradation or data loss affecting customers.
- SEV3: minor degradation with a workaround.
- SEV4: cosmetic issues or internal-only impact.

## Response Times

- SEV1 pages must be acknowledged within 5 minutes.
- SEV2 pages must be acknowledged within 15 minutes.
- SEV3 and SEV4 issues are handled the next business day.

## Roles

Every SEV1 and SEV2 has an incident commander (IC). The IC coordinates the response and decides when to escalate; they do not debug themselves. Customer Success owns customer communication during the incident.

## Postmortems

A blameless postmortem is required for every SEV1 and SEV2. It is due within 10 business days of the incident being resolved and is reviewed in the weekly reliability meeting.

## Compensation and Handoff

Primary on-call engineers receive $350 per week of primary on-call. Rotations hand off on Mondays at 10:00 local time.
