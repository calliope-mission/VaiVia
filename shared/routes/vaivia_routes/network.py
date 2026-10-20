"""The routable network: a Pack's edges as one CSR per activity.

Why scipy and not the graph database: every loop, out-and-back and
destination route needs a bounded distance field from the start —
"everything within N km" — dozens of times per ask, and GDS has no cost
cutoff (docs/route-design.md, the measurement table). scipy's
`dijkstra(limit=)` over a CSR of the same arcs does it in tens of
milliseconds and the whole network fits in memory.

The arcs are exactly the pack's cost columns: forward u→v where
`edge_cost_<a>` >= 0, reverse v→u where `edge_cost_<a>_rev` >= 0 — the
same arcs pgRouting saw through `catalogue.v_edges_*`, because the pack
copies those views' costs. A -1 arc does not exist here, so a penalty
can never resurrect it, by construction rather than by CASE expression.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

import numpy as np
from scipy.sparse import csr_array
from scipy.sparse.csgraph import dijkstra

from vaivia_routes.assemble import WalkedEdge
from vaivia_routes.loops import METRES_PER_DEG_LAT
from vaivia_routes.pack import ACTIVITY_COSTS, Pack

#: The soft penalty for already-walked edges: expensive,
#: never illegal — walking back the same valley is sometimes the only way home.
PENALTY_FACTOR = 3.0


@dataclass(frozen=True)
class Network:
    """One activity's directed graph over a pack, plus the arc→edge map.

    The pack is a multigraph — parallel edges between the same vertex pair
    are real (two paths along the same valley) — and scipy's CSR is not:
    coo→csr conversion SUMS duplicate entries. So the full arc list is kept
    sorted by (row, col), and a CSR is reduced from it by taking the
    cheapest arc per pair AFTER penalties are applied. Reducing before
    penalising was measured wrong on the catalogue: the ×3 penalty on a
    walked arc is exactly what makes its dropped parallel the right way
    home, and pgRouting (all arcs) took it where the reduced graph could
    not — 22 of 627 asks drew a different route.
    """

    pack: Pack
    activity: str
    # the full arc list, lexsorted by (row, col, cost)
    data: np.ndarray
    arc_edge: np.ndarray  # per arc: edge index
    arc_forward: np.ndarray  # per arc: walked u→v?
    graph: csr_array  # the unpenalised reduction, for fields
    graph_arc: np.ndarray  # per CSR slot: index into the arc list
    arc_group: np.ndarray  # per arc: its (row, col) pair = its CSR slot
    pair_start: np.ndarray  # first arc index per pair, len n_pairs + 1
    main_component: int
    _cache: dict = field(default_factory=dict, compare=False)

    @classmethod
    def build(cls, pack: Pack, activity: str) -> Network:
        fwd_col, rev_col = ACTIVITY_COSTS[activity]
        n_v = pack.counts["V"]
        u, v = pack["edge_u"], pack["edge_v"]
        fwd_cost, rev_cost = pack[fwd_col], pack[rev_col]
        fwd_ok = fwd_cost >= 0
        rev_ok = rev_cost >= 0
        edge_index = np.arange(len(u))
        rows = np.concatenate((u[fwd_ok], v[rev_ok]))
        cols = np.concatenate((v[fwd_ok], u[rev_ok]))
        data = np.concatenate((fwd_cost[fwd_ok], rev_cost[rev_ok])).astype(np.float64)
        arc_edge = np.concatenate((edge_index[fwd_ok], edge_index[rev_ok]))
        arc_forward = np.concatenate(
            (np.ones(fwd_ok.sum(), bool), np.zeros(rev_ok.sum(), bool))
        )
        order = np.lexsort((data, cols, rows))
        rows, cols, data = rows[order], cols[order], data[order]
        # Arcs are (row, col, cost)-sorted, so each pair's FIRST arc is its
        # cheapest and the reduction is just the pair-start slice. The pair
        # index doubles as the CSR slot: pairs and CSR entries share the
        # (row, col) order.
        new_pair = np.concatenate(
            ([True], (rows[1:] != rows[:-1]) | (cols[1:] != cols[:-1]))
        )
        arc_group = np.cumsum(new_pair) - 1
        pair_start = np.concatenate((np.flatnonzero(new_pair), [len(rows)]))
        winners = pair_start[:-1]
        graph = csr_array(
            (data[winners], (rows[winners], cols[winners])), shape=(n_v, n_v)
        )
        component = pack["vertex_component"]
        counts = np.bincount(component - component.min())
        main = int(counts.argmax() + component.min())
        return cls(
            pack=pack,
            activity=activity,
            data=data,
            arc_edge=arc_edge[order],
            arc_forward=arc_forward[order],
            graph=graph,
            graph_arc=winners,
            arc_group=arc_group,
            pair_start=pair_start,
            main_component=main,
        )

    # -- queries ---------------------------------------------------------

    def field_from(self, source: int, limit: float) -> np.ndarray:
        """Cost to every vertex within `limit`, inf beyond — the bounded
        distance field the shapes are drawn from."""
        return dijkstra(self.graph, indices=source, limit=limit)

    def route(
        self,
        source: int,
        target: int,
        penalised: set[int] | frozenset[int] = frozenset(),
        factor: float = PENALTY_FACTOR,
        two_way_only: bool = False,
    ) -> list[tuple[int, bool]] | None:
        """Cheapest source→target walk as [(edge index, forward)], or None.

        `penalised` multiplies both directions of those edges' costs by
        `factor` (a soft penalty). `two_way_only`
        restricts to edges legal in BOTH directions — what a strict
        out-and-back needs so the way home is legal (`draw_strict_out_and_back`'s
        filter).
        """
        # Start from the two-way-only reduction when asked: it is the same
        # for every call, so it is built once per network.
        if two_way_only:
            gdata, garc = self._two_way_base()
            banned = self._one_way_arcs()
        else:
            gdata, garc = self.graph.data, self.graph_arc
            banned = None
        if penalised:
            pen = np.isin(self.arc_edge, np.fromiter(penalised, dtype=np.int64))
            gdata, garc = self._rereduce(gdata, garc, pen, pen, banned, factor)
        graph, graph_arc = self.graph, garc
        if gdata is not self.graph.data:
            graph = csr_array(
                (gdata, graph.indices, graph.indptr), shape=self.graph.shape
            )
        dist, predecessors = dijkstra(graph, indices=source, return_predecessors=True)
        if target != source and (
            predecessors[target] < 0 or not np.isfinite(dist[target])
        ):
            return None
        path = [target]
        while path[-1] != source:
            path.append(int(predecessors[path[-1]]))
        path.reverse()
        steps = []
        for a, b in itertools.pairwise(path):
            lo, hi = graph.indptr[a], graph.indptr[a + 1]
            slot = lo + int(np.searchsorted(graph.indices[lo:hi], b))
            arc = graph_arc[slot]
            steps.append((int(self.arc_edge[arc]), bool(self.arc_forward[arc])))
        return steps

    def nearest_vertex(self, lon: float, lat: float) -> int:
        """The nearest main-component vertex, by local equirectangular
        distance — the same metric that placed the via rings."""
        main = self._cache.get("main")
        if main is None:
            idx = np.flatnonzero(self.pack["vertex_component"] == self.main_component)
            main = self._cache["main"] = (
                idx,
                self.pack["vertex_lon"][idx],
                self.pack["vertex_lat"][idx],
            )
        idx, vlon, vlat = main
        kx = METRES_PER_DEG_LAT * math.cos(math.radians(lat))
        d2 = (kx * (vlon - lon)) ** 2 + (METRES_PER_DEG_LAT * (vlat - lat)) ** 2
        return int(idx[d2.argmin()])

    def _rereduce(
        self,
        gdata: np.ndarray,
        garc: np.ndarray,
        affected: np.ndarray,
        pen: np.ndarray | None,
        banned: np.ndarray | None,
        factor: float,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Copies of (gdata, garc) with the pairs an adjusted arc belongs
        to re-reduced: penalised arcs cost ×factor, banned arcs are gone.
        The rest of the CSR keeps its cheapest arc as built."""
        gdata, garc = gdata.copy(), garc.copy()
        for pair in np.unique(self.arc_group[affected]):
            lo, hi = self.pair_start[pair], self.pair_start[pair + 1]
            costs = self.data[lo:hi].copy()
            if pen is not None:
                costs[pen[lo:hi]] *= factor
            if banned is not None:
                costs[banned[lo:hi]] = np.inf
            k = int(costs.argmin())
            gdata[pair], garc[pair] = costs[k], lo + k
        return gdata, garc

    def _two_way_base(self) -> tuple[np.ndarray, np.ndarray]:
        """The CSR data and slot→arc map with one-way arcs removed
        (cached per network; callers copy before changing it)."""
        base = self._cache.get("two_way")
        if base is None:
            banned = self._one_way_arcs()
            base = self._cache["two_way"] = self._rereduce(
                self.graph.data, self.graph_arc, banned, None, banned, 1.0
            )
        return base

    def _one_way_arcs(self) -> np.ndarray:
        """Per arc: its edge is NOT legal both ways (cached per network)."""
        banned = self._cache.get("one_way")
        if banned is None:
            fwd_col, rev_col = ACTIVITY_COSTS[self.activity]
            both = (self.pack[fwd_col] >= 0) & (self.pack[rev_col] >= 0)
            banned = self._cache["one_way"] = ~both[self.arc_edge]
        return banned

    # -- hydration -------------------------------------------------------

    def walked(self, steps: list[tuple[int, bool]]) -> list[WalkedEdge]:
        """(edge index, forward) steps as WalkedEdges, decoded from the pack."""
        p = self.pack
        tables = self._cache.get("decoded")
        if tables is None:
            tables = self._cache["decoded"] = {
                name: p.decode(name)
                for name in (
                    "edge_surface",
                    "edge_sac_scale",
                    "edge_mtb_scale",
                    "edge_highway",
                )
            }

        def opt(x: float) -> float | None:
            return None if math.isnan(x) else float(x)

        offsets, lon, lat = p["geom_offsets"], p["geom_lon"], p["geom_lat"]
        ele = p["geom_ele"]
        out = []
        for i, forward in steps:
            lo, hi = offsets[i], offsets[i + 1]
            profile = ele[lo:hi].tolist()
            out.append(
                WalkedEdge(
                    edge_id=int(p["edge_id"][i]),
                    forward=forward,
                    length_m=float(p["edge_length_m"][i]),
                    coords=list(zip(lon[lo:hi].tolist(), lat[lo:hi].tolist())),
                    profile_m=None if any(map(math.isnan, profile)) else profile,
                    ascent_m=opt(p["edge_ascent_m"][i]),
                    descent_m=opt(p["edge_descent_m"][i]),
                    surface=tables["edge_surface"][i],
                    sac_scale=tables["edge_sac_scale"][i],
                    mtb_scale=tables["edge_mtb_scale"][i],
                    highway=tables["edge_highway"][i],
                    routable_bike=bool(p["edge_routable_bike"][i]),
                    urban_m=opt(p["edge_urban_m"][i]),
                    source=int(p["edge_u"][i]),
                    target=int(p["edge_v"][i]),
                )
            )
        return out
