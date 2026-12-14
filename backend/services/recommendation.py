"""Explainable rankings from observed item co-occurrence."""

from collections.abc import Callable, Iterator
from heapq import nsmallest

from backend.exceptions import ValidationError

from .item_graph import ItemCooccurrenceGraph


class RecommendationService:
    """Rank graph neighbours; weights are basket counts, not probabilities."""

    def __init__(self, graph: ItemCooccurrenceGraph) -> None:
        """Rank neighbours from the supplied co-occurrence graph."""
        self.graph = graph

    @staticmethod
    def _validate_top_k(top_k: int) -> None:
        if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 50:
            raise ValidationError("Top-k must be an integer between 1 and 50.")

    @staticmethod
    def _validate_minimum(min_shared_baskets: int) -> None:
        if type(min_shared_baskets) is not int or min_shared_baskets < 1:
            raise ValidationError("Minimum shared baskets must be a positive integer.")

    def _lift(self, source: str, target: str, shared: int) -> float:
        """Return the lift of an observed pair. Both basket counts are strictly positive."""
        return shared * self.graph.basket_count / (
            self.graph.item_baskets(source) * self.graph.item_baskets(target)
        )

    def _ranking_key(self, item: str, rank_by: str) -> Callable[[tuple[str, int]], tuple]:
        """Choose one ordering per request, before iterating over eligible pairs."""
        def by_count(pair: tuple[str, int]) -> tuple[int, str]:
            target, shared = pair
            return -shared, target

        def by_lift(pair: tuple[str, int]) -> tuple[float, int, str]:
            target, shared = pair
            return -self._lift(item, target, shared), -shared, target

        # For one source, confidence divides every count by the same positive value.
        orderings = {"count": by_count, "confidence": by_count, "lift": by_lift}
        if not isinstance(rank_by, str) or rank_by not in orderings:
            raise ValidationError("Choose count, confidence or lift as the ranking.")
        return orderings[rank_by]

    def recommend(
        self, item: str, top_k: int = 5, min_shared_baskets: int = 1, rank_by: str = "count"
    ) -> list[dict]:
        """Select from d neighbours in O(d log(k+1)) time and O(k) extra space.

        For one fixed source, confidence and shared count order identically.
        At equal lift prefer more evidence, then alphabetical order.
        """
        self._validate_top_k(top_k)
        self._validate_minimum(min_shared_baskets)
        priority = self._ranking_key(item, rank_by)

        eligible = (
            (name, count)
            for name, count in self.graph.iter_neighbours(item)
            if count >= min_shared_baskets
        )
        ranked = nsmallest(top_k, eligible, key=priority)
        return [{"item": neighbour, "cooccurrence": weight} for neighbour, weight in ranked]

    def associations(
        self, item: str, top_k: int = 5, min_shared_baskets: int = 1, rank_by: str = "count"
    ) -> list[dict]:
        """Explain each returned edge using a single population of complete baskets.

        Build this graph using the selected member and date range, before applying
        any item filter. Every observed edge has positive marginal basket counts.
        Empty graphs, unknown items and isolated vertices produce no rules.
        """
        ranked = self.recommend(item, top_k, min_shared_baskets, rank_by)
        total = self.graph.basket_count
        source_count = self.graph.item_baskets(item)
        rows = []
        for edge in ranked:
            target_count = self.graph.item_baskets(edge["item"])
            shared = edge["cooccurrence"]
            support = shared / total
            confidence = shared / source_count
            baseline_rate = target_count / total
            rows.append({
                **edge,
                "source_baskets": source_count,
                "target_baskets": target_count,
                "total_baskets": total,
                "support": support,
                "confidence": confidence,
                "baseline_rate": baseline_rate,
                "lift": self._lift(item, edge["item"], shared),
                "support_pct": support * 100,
                "confidence_pct": confidence * 100,
                "baseline_pct": baseline_rate * 100,
            })
        return rows

    def common_pairs(self, top_k: int = 10) -> list[dict]:
        """Rank all E undirected edges by count with O(k) extra space."""
        self._validate_top_k(top_k)
        edges = nsmallest(
            top_k, self.graph.edges(), key=lambda edge: (-edge[2], edge[0], edge[1])
        )
        return [
            {"item_a": left, "item_b": right, "baskets": weight}
            for left, right, weight in edges
        ]

    def network_edges(self, min_shared_baskets: int = 20, top_k: int = 20) -> list[dict]:
        """Return up to k above-baseline edges from the complete graph."""
        self._validate_top_k(top_k)
        self._validate_minimum(min_shared_baskets)

        def candidates() -> Iterator[tuple[str, str, int, float]]:
            for left, right, shared in self.graph.edges():
                if shared >= min_shared_baskets:
                    lift = self._lift(left, right, shared)
                    if lift > 1:
                        yield left, right, shared, lift

        edges = nsmallest(
            top_k, candidates(), key=lambda edge: (-edge[3], -edge[2], edge[0], edge[1])
        )
        return [
            {"item_a": left, "item_b": right, "baskets": shared, "lift": lift}
            for left, right, shared, lift in edges
        ]
