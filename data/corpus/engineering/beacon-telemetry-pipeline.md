---
title: Beacon Telemetry Pipeline - Service Overview
doc_id: beacon-telemetry-pipeline
effective_date: 2025-03-02
version: "2.1"
status: active
owner: Team Osprey
---

# Beacon Telemetry Pipeline

Beacon collects telemetry from every robot in the field: battery level, motor temperatures, position, error codes and task timings. Customers see this data in Fleet Console, and our support engineers use it to diagnose problems.

## Data Flow

1. Robots publish events over MQTT to regional brokers.
2. Brokers forward events into Kafka topics, one topic per event family.
3. Consumers write events into a ClickHouse cluster for querying.

Kafka keeps events for 6 hours. If consumers fall more than 6 hours behind, events that have not yet been written to ClickHouse are lost.

## Scale

Beacon ingests about 1.8 million events per minute at peak.

## Service Level Objectives

- Freshness: 99.9% of events are queryable within 60 seconds of being emitted.
- Completeness: no more than 0.01% of events dropped per month.

## Retention

Raw telemetry is retained for 400 days, in line with the Data Retention Policy. Aggregated metrics are kept longer.
