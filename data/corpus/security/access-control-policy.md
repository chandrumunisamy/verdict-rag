---
title: Production Access Control Policy
doc_id: access-control-policy
effective_date: 2024-10-15
version: "1.5"
status: active
owner: Security and Compliance
---

# Production Access Control Policy

## Authentication

All employees sign in through the single sign-on (SSO) portal. Production systems additionally require a hardware security key; one-time codes sent by SMS are not accepted.

## Who Gets Production Access

Standing production access is limited to engineers who are currently on call for a service. Everyone else must request break-glass access.

## Break-glass Access

Break-glass access is requested in the access portal with a ticket reference. It is approved by the service's owning team and expires automatically after 4 hours. Every break-glass session is recorded in the audit log.

## Access Reviews

Managers review their team's access every quarter. Access that is not re-confirmed during the review is removed.

## Offboarding

All access is revoked within 1 hour of an employee's departure being recorded in the HR system.
