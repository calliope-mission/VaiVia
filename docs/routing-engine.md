# Routing engine evaluation (superseded)

On 2026-08-17/18 GraphHopper 12 was evaluated against custom routing in Neo4j GDS, on
the same Lecco extract. GraphHopper drew rounder loops and gave elevation for free, but
it meant a sixth service and a second source of geometry. Neither option shipped: routes
are drawn at ask time over the exported pack by `shared/routes/`
(`docs/route-design.md`, "Alternatives considered"). The measurements are in git
history.
