---
title: Q-Series Mk4 Technical Specification
doc_id: q-series-mk4-spec
effective_date: 2025-04-01
version: "1.0"
status: active
owner: Product Engineering
---

# Q-Series Mk4 Technical Specification

The Q-Series Mk4 is Quillon's fourth-generation autonomous mobile robot (AMR) for warehouses and factories.

## Payload and Dimensions

- Maximum payload: 450 kg
- Robot weight: 310 kg
- Footprint: 1,200 mm x 800 mm
- Ingress protection: IP54

## Motion

- Top speed: 2.2 m/s (unloaded), 1.6 m/s at maximum payload
- Turning: on-the-spot rotation

## Battery and Charging

- Runtime: 10 hours of continuous operation at rated payload.
- Charging: 0 to 80% in 55 minutes; a full charge takes 90 minutes.
- Opportunity charging is supported at any Quillon charging dock.

## Sensors and Navigation

- Two 360-degree safety lidars
- Front and rear stereo cameras
- Navigation uses routes from the Atlas path-planning service; the robot performs a safe stop if no route is available.

## Connectivity

- Wi-Fi 6 and optional private 5G
- Telemetry is streamed to the Beacon pipeline over MQTT.
