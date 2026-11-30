---
title: Engineering Teams and Service Ownership
doc_id: teams-and-ownership
effective_date: 2025-05-01
version: "7.0"
status: active
owner: Engineering Operations
---

# Engineering Teams and Service Ownership

This page is the source of truth for which team owns which service. Ownership means the team is on call for the service, approves changes to it and runs its postmortems.

The engineering organization reports to Grace Liu, VP of Engineering.

## Team Kestrel

- Lead: Priya Raman
- Owns: Atlas, the fleet path-planning service.
- Focus: route optimization, traffic management between robots, and zone handling.

## Team Osprey

- Lead: Marcus Bell
- Owns: Beacon, the robot telemetry pipeline.
- Focus: ingestion, storage and querying of telemetry events; data quality.

## Team Heron

- Lead: Dana Okafor
- Owns: Forge, the firmware build and over-the-air (OTA) update platform.
- Focus: robot firmware, bootloaders and safe rollouts.

## Team Plover

- Lead: Tomás Ferreira
- Owns: Fleet Console, the customer-facing web application.
- Focus: live fleet map, alerts and reporting for customers.

## Team Platform

- Lead: Yusuf Adeyemi
- Owns: Cartographer (the zone map configuration service), Kubernetes clusters and CI/CD.
- Focus: infrastructure, deploy tooling and configuration delivery.
