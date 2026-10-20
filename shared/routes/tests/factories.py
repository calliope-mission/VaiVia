"""Shared test factories."""

from __future__ import annotations

from vaivia_routes.assemble import WalkedEdge


def edge(
    edge_id: int = 1,
    forward: bool = True,
    length_m: float = 100.0,
    coords: list | None = None,
    profile_m: list | None = None,
    ascent_m: float | None = 0.0,
    descent_m: float | None = 0.0,
    surface: str | None = None,
    sac: str | None = None,
    mtb_scale: str | None = None,
    highway: str | None = "path",
    bike: bool = True,
    urban_m: float | None = None,
    source: int | None = None,
    target: int | None = None,
) -> WalkedEdge:
    return WalkedEdge(
        edge_id,
        forward,
        length_m,
        coords or [(9.30, 45.90), (9.31, 45.91)],
        profile_m,
        ascent_m,
        descent_m,
        surface,
        sac,
        mtb_scale,
        highway,
        bike,
        urban_m=urban_m,
        source=source,
        target=target,
    )
