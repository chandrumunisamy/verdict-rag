---
title: "Postmortem INC-2107: Beacon telemetry loss"
doc_id: INC-2107-beacon-data-loss
effective_date: 2025-06-11
version: "1.0"
status: final
owner: Team Osprey
---

# Postmortem INC-2107: Beacon telemetry loss

- Incident date: 2 June 2025
- Severity: SEV2
- Duration of ingestion stall: 9 hours 10 minutes
- Incident commander: Aisha Karim (Osprey primary on-call)

## Summary

Beacon stopped writing telemetry into ClickHouse after one shard's disks filled up. Kafka consumers fell behind. Because Kafka only keeps events for 6 hours, some events expired before they could be written.

As a result, 3 hours and 10 minutes of telemetry was permanently lost for 12 customers. Fleet Console showed gaps in battery and position history for those customers for the affected window.

Note: an early customer update sent on 4 June said that no data had been lost. That update was sent before the investigation finished and was wrong. Customer Success has sent a correction to the 12 affected customers.

## Root Cause

A schema migration on 30 May accidentally removed the TTL setting on the `motor_events` table. Old partitions were no longer cleaned up, and the disks of shard 3 filled within three days. The disk usage alert was set at 95%, which left too little time to react.

## Action Items

1. Restore the TTL and add a migration test that checks TTL settings (owner: Team Osprey).
2. Lower the disk usage alert to 80% and page on growth rate (owner: Team Osprey).
3. Increase Kafka retention for telemetry topics from 6 hours to 24 hours (owner: Team Platform).
