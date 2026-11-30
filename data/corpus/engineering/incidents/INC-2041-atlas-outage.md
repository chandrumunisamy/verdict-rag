---
title: "Postmortem INC-2041: Atlas outage in eu-west"
doc_id: INC-2041-atlas-outage
effective_date: 2025-03-21
version: "1.0"
status: final
owner: Team Kestrel
---

# Postmortem INC-2041: Atlas outage in eu-west

- Incident date: 14 March 2025
- Severity: SEV1
- Duration: 47 minutes (09:12 to 09:59 UTC)
- Incident commander: Jonas Weber (Kestrel primary on-call)

## Summary

Atlas stopped serving routes in the eu-west region for 47 minutes. 212 robots across 9 customer sites performed a safe stop and waited for routes. No robots collided and nobody was hurt.

## Root Cause

Cartographer pushed a malformed zone map for one customer site. One polygon in the map intersected itself. Atlas did not validate zone maps on load, and the route solver panicked when it tried to triangulate the bad polygon. Because every Atlas pod in eu-west loaded the same map, all pods crashed in a loop.

## Detection

A synthetic route probe alerted 4 minutes after the bad map was published. The on-call engineer acknowledged the page within 2 minutes.

## Resolution

The on-call engineer rolled the zone map back to the previous version in Cartographer. Atlas pods recovered within 3 minutes of the rollback.

## Action Items

1. Validate zone map geometry before Atlas loads it, and reject invalid maps instead of crashing (owner: Team Kestrel).
2. Canary zone map pushes to a single Atlas pod before the whole region (owner: Team Platform).
3. Add a chaos test that injects malformed maps in staging (owner: Team Kestrel).
