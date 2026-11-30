---
title: Atlas Path Planner - Service Overview
doc_id: atlas-path-planner
effective_date: 2025-04-20
version: "3.4"
status: active
owner: Team Kestrel
---

# Atlas Path Planner

Atlas computes collision-free routes for every robot in a customer fleet. Robots request a route when they receive a new task, and Atlas answers with a sequence of waypoints and timing reservations so that two robots never claim the same aisle segment at the same time.

## Architecture

Atlas is written in Rust. It was rewritten from C++ in 2024 (see ADR-007). It runs on Kubernetes in three regions: us-east, eu-west and ap-southeast. Each customer site is pinned to one region.

Atlas reads site layouts from zone maps. Zone maps are polygons that describe aisles, charging docks, no-go areas and speed-limited areas. They are delivered by Cartographer, the configuration service run by Team Platform.

## Service Level Objectives

- Latency: the p99 latency for a route request must stay under 120 ms.
- Availability: 99.95% of route requests succeed, measured monthly.

If the error budget for the month is exhausted, feature launches are frozen until reliability work brings it back.

## Failure Behaviour

If a robot cannot get a route within 2 seconds, it performs a safe stop and waits. A halted fleet is safe but blocks the customer's warehouse operations, so Atlas outages are treated as SEV1.

## On-call

Team Kestrel runs a weekly on-call rotation for Atlas. Pages go to the primary on-call engineer first and escalate to the secondary after 10 minutes.
