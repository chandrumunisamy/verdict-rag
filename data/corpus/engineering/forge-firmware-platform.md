---
title: Forge Firmware and OTA Platform
doc_id: forge-firmware-platform
effective_date: 2025-02-14
version: "1.8"
status: active
owner: Team Heron
---

# Forge Firmware and OTA Platform

Forge builds, signs and ships firmware to robots over the air (OTA).

## Signing

Every firmware image is signed with Ed25519. Robots verify the signature in the bootloader and refuse unsigned or tampered images. Signing keys live in a hardware security module and are never exported.

## Staged Rollouts

Firmware is rolled out in stages:

1. 1% of the fleet (internal test robots and opted-in customers)
2. 10% of the fleet
3. 50% of the fleet
4. 100% of the fleet

The full rollout takes at least 72 hours. Each stage waits for health checks on battery, motor faults and navigation errors before moving to the next one.

## Rollback

If health checks fail, Forge halts the rollout automatically. Robots that already updated are rolled back to the previous image within 15 minutes.

## Requesting a Rollout

Teams that need a firmware change open a rollout request in Forge. Team Heron reviews requests twice a week.
