"""Weighted undirected co-occurrence graph and bounded construction."""

from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Iterator, Mapping
from itertools import combinations

from backend.exceptions import ResourceLimitError, ValidationError


def connected_components(adjacency: Mapping[str, Iterable[str]]) -> Iterator[tuple[str, ...]]:
    """Visit an undirected graph in vertex and neighbour insertion order.

    Each vertex enters the queue once. BFS takes O(V + E) time and O(V)
    auxiliary space, including isolated vertices with empty neighbour lists.
    """
    seen = set()
    for start in adjacency:
        if start in seen:
            continue
        seen.add(start)
        queue = deque([start])
        component = []
        while queue:
            item = queue.popleft()
            component.append(item)
            for neighbour in adjacency[item]:
                if neighbour not in seen:
                    seen.add(neighbour)
                    queue.append(neighbour)
        yield tuple(component)


def components_from_edges(edges: Iterable[tuple[str, str]]) -> Iterator[tuple[str, ...]]:
    """Group only the supplied endpoints, preserving edge rank for BFS tie breaks."""
    adjacency = defaultdict(list)
    for left, right in edges:
        adjacency[left].append(right)
        adjacency[right].append(left)
    yield from connected_components(adjacency)


class ItemCooccurrenceGraph:
    """Represent items as vertices and shared baskets as weighted edges.

    Building costs O(sum(k_b ** 2)) after deduplication within each basket,
    where k_b is its distinct-item count. Adjacency storage costs O(V + E).
    A computation budget rejects oversized work rather than truncating data.
    """

    def __init__(self, max_pair_operations: int = 1_000_000) -> None:
        """Validate the pair budget and start with an empty graph."""
        if isinstance(max_pair_operations, bool) or not isinstance(max_pair_operations, int):
            raise ValidationError("The graph pair budget must be an integer.")
        if max_pair_operations < 0:
            raise ValidationError("The graph pair budget cannot be negative.")
        self.max_pair_operations = max_pair_operations
        self.adjacency: dict[str, dict[str, int]] = {}
        self.pair_operations = 0
        self.basket_count = 0
        self._item_baskets: Counter[str] = Counter()

    @property
    def node_count(self) -> int:
        """Return the number of distinct items."""
        return len(self.adjacency)

    @property
    def edge_count(self) -> int:
        """Return the number of distinct co-occurring pairs."""
        return sum(len(neighbours) for neighbours in self.adjacency.values()) // 2

    def item_baskets(self, item: str) -> int:
        """Count baskets containing the item, including single-item baskets."""
        return self._item_baskets[item]

    def build(self, baskets: Iterable[Iterable[str]]) -> None:
        """Preflight all pair work, then build a fresh complete graph.

        A failed rebuild clears old state so callers cannot mistake stale
        recommendations for a result from the newly selected dataset.
        """
        self.adjacency = {}
        self.pair_operations = 0
        self.basket_count = 0
        self._item_baskets.clear()
        prepared: list[list[str]] = []
        total_pairs = 0
        for basket in baskets:
            items = set(basket)
            if not items:
                continue
            if any(not isinstance(item, str) or not item for item in items):
                raise ValidationError("Graph items must be non-empty strings.")
            total_pairs += len(items) * (len(items) - 1) // 2
            if total_pairs > self.max_pair_operations:
                raise ResourceLimitError(
                    "The selected baskets exceed the graph computation budget. "
                    "Use narrower member, item, or date filters and try again."
                )
            prepared.append(sorted(items))

        adjacency: dict[str, dict[str, int]] = {}
        item_baskets: Counter[str] = Counter()
        for items in prepared:
            item_baskets.update(items)
            for item in items:
                adjacency.setdefault(item, {})
            for left, right in combinations(items, 2):
                adjacency[left][right] = adjacency[left].get(right, 0) + 1
                adjacency[right][left] = adjacency[right].get(left, 0) + 1
        self.adjacency = adjacency
        self.pair_operations = total_pairs
        self.basket_count = len(prepared)
        self._item_baskets = item_baskets

    def neighbours(self, item: str) -> dict[str, int]:
        """Return a copy, including an empty mapping for an unknown item."""
        return dict(self.adjacency.get(item, {}))

    def iter_neighbours(self, item: str) -> Iterator[tuple[str, int]]:
        """Stream a vertex's incident edges without making a degree-sized copy."""
        yield from self.adjacency.get(item, {}).items()

    def edges(self) -> Iterator[tuple[str, str, int]]:
        """Visit each undirected edge once, smaller item name first."""
        for left, neighbours in self.adjacency.items():
            for right, weight in neighbours.items():
                if left < right:
                    yield left, right, weight

    def weighted_degree(self, item: str) -> int:
        """Sum incident weights in O(d). A basket of m items contributes m - 1."""
        return sum(self.adjacency.get(item, {}).values())

    def components(self) -> Iterator[tuple[str, ...]]:
        """Traverse the complete co-occurrence graph, including single-item products."""
        yield from connected_components(self.adjacency)
