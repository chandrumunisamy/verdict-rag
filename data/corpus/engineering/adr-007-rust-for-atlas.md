---
title: "ADR-007: Rewrite Atlas in Rust"
doc_id: adr-007-rust-for-atlas
effective_date: 2024-02-20
version: "1.0"
status: accepted
owner: Team Kestrel
---

# ADR-007: Rewrite Atlas in Rust

Status: Accepted on 20 February 2024.

## Context

Atlas was originally written in C++. In 2023 it had three SEV2 incidents caused by memory safety bugs (two use-after-free errors and one data race in the reservation table). Each one took more than a day to diagnose.

## Decision

We will rewrite Atlas in Rust, one module at a time, behind the existing gRPC interface.

## Consequences

- In our benchmark, the Rust prototype reduced p99 route latency from 180 ms to 95 ms, mainly through better memory layout and fewer allocations.
- Memory safety bugs of the kind seen in 2023 become compile-time errors.
- Team Kestrel needs time to learn Rust; we budget two engineering quarters for the migration.
- The C++ version will be retired once the Rust version has handled 100% of traffic for 30 days.
