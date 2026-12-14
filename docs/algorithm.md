# From baskets to item associations

This document covers the three algorithmic parts of the project: the weighted co-occurrence graph, the heap that selects the top results, and the breadth-first search that groups connected items. It gives the time and memory cost of each.

Whole milk and other vegetables form the most frequent pair in the course data. Are other vegetables more common in baskets containing whole milk? They occur in 222 of the 2,363 baskets containing whole milk (9.39%), below their rate across all baskets (1,827 out of 14,963, or 12.21%). Dividing the two rates gives a lift of 0.769. The web page defaults to **lift with a minimum of 20 shared baskets** and offers a count ranking for comparison.

## Representation and construction

[ItemCooccurrenceGraph](../backend/services/item_graph.py) uses a weighted undirected adjacency list. Each vertex represents a normalised item. For a basket containing `bread, milk, milk, tea` the distinct set is bread, milk and tea. It generates exactly three unordered contributions.

| Pair | Change in edge weight |
| --- | ---: |
| bread + milk | +1 |
| bread + tea | +1 |
| milk + tea | +1 |

1. Deduplicate each member-day basket. A basket with `m` distinct items contributes `m(m − 1)/2` pairs. Check the cumulative workload against the configured budget of 1,000,000 before building edges.
2. Count each non-empty basket and increment each distinct item's basket count once. A one-item basket contributes to the denominator even if its vertex has no neighbours.
3. Visit each unordered pair and increment both directions of the adjacency list. When listing all pairs, report each edge once by keeping only the direction in which the first name sorts before the second.

Weighted degree is the sum of an item's incident edge weights. The example contributes two to milk's weighted degree but only one to milk's basket count. In the course data, whole milk leads with weighted degree 4,533 across 2,363 baskets. This identifies an item involved in many observed pairings. Its position is sensitive to basket size and overall popularity.

## Population and score

The common-pairs table uses the complete baskets matching the Overview filters. For recommendations and the network, the system removes the product text and exact-match flag but retains member, date, basket-size and minimum-frequency conditions. The recommendation input identifies one product in this broader population. Restricting the baseline to baskets containing that exact product would make its presence certain. Every observed neighbour would then have lift one. See the [selection rules](database.md).

Let `N` be the baseline basket count, `a` and `b` the counts containing A and B, and `c` their shared count.

| Measure | Calculation | Interpretation |
| --- | --- | --- |
| Support | `c / N` | Share of all baskets containing both |
| Confidence A → B | `c / a` | Share of A baskets containing B |
| Baseline rate | `b / N` | Share containing B overall |
| Lift | `cN / (ab)` | Co-occurrence relative to the rate expected under independence |

Of the three measures, only confidence changes when A and B are swapped. For a fixed source A, count and confidence yield the same order because all candidates share denominator `a`. Lift adjusts for each candidate's prevalence. A large lift based on very few baskets can be unstable.

[RecommendationService](../backend/services/recommendation.py) applies the shared-basket minimum before selecting the top `k` neighbours. The minimum changes eligibility while leaving all denominators intact. The service chooses one ordering function per request. The count key is also valid for confidence because the source denominator is constant. The lift key breaks ties by higher shared count, then alphabetically. Unknown and isolated items yield no candidates. The web form requests five results by default and allows 1–50. For direct service calls, pass `rank_by="lift", min_shared_baskets=20` to reproduce the web defaults.

Ranking uses the unrounded scores. When three decimal places would hide a small difference from one, the display shows six places or the direction of the difference. For example, canned fish and root vegetables share eight baskets in the course data. Their lift is 0.999908, just below one.

The recommendation table can include lift below one. The network displays up to 20 qualifying edges with lift strictly above one from across the baseline graph, ordered by lift. An edge missing from the drawing is not necessarily absent from the data: it may fall below one of the two thresholds or outside the top 20.

## Connectivity depends on which edges are visible

The [graph module](../backend/services/item_graph.py) shares one breadth-first search, `connected_components`, between two questions.

| Question | Input | Course result with default settings |
| --- | --- | --- |
| Which items are connected by any chain of observed pairs? | `graph.components()` visits the full adjacency list, including isolated vertices. | 167 vertices, 6,260 edges, 1 component |
| Which items should appear together on screen? | `components_from_edges()` builds adjacency from the ranked edges selected for display. | 28 vertices, 20 edges, 8 components |

The traversal starts a queue at each unvisited vertex and marks neighbours as seen when it enqueues them. This visits each vertex once, even in a cycle. The [layout](../frontend/network.py) gives each displayed component consecutive rows, preserving edge rank when choosing between neighbours. Node size uses weighted degree in the full baseline graph.

For example, removing the bridge B–C from the chain A–B–C–D leaves two visible groups. The complete graph still connects A to D. The eight groups in the course drawing are a result of the display filter, not eight separate product categories. The [component tests](../tests/test_components.py) check the difference.

## Time and memory

Write `R` for observations, `mᵢ` for distinct items in basket i, `V` for vertices, `E` for unique edges and `d` for one item's neighbours. The bounds below assume expected constant-time hash lookups and bounded product-name length.

| Operation | Time | Extra space |
| --- | --- | --- |
| Group observations and prepare sorted, distinct baskets | O(R + Σ mᵢ log(mᵢ + 1)) | O(R + Σ mᵢ) |
| Construct symmetric edges and item counts | O(Σ mᵢ²) | O(V + E) for the graph |
| Sum one vertex's incident weights | O(d) | O(1) |
| Select top k neighbours with a bounded heap | O(d log(k + 1)) | O(k) |
| Select top k pairs across the graph | O(V + E log(k + 1)) | O(k) |
| Traverse components of existing adjacency | O(V + E) | O(V) |
| Build and traverse a displayed subgraph with v vertices and e edges | O(v + e) | O(v + e) |

The service streams candidates into `heapq.nsmallest` with negative scores. A full sort materialises and orders every eligible candidate. The [benchmark](../tests/benchmark_topk.py) first checks that both methods return identical ordered results. The [recorded trials](../deliverables/analysis/topk.json) compare five neighbours per source at two thresholds and ten common pairs across the graph. Compare the median for each workload separately. The heap limits extra memory for long candidate lists. A full sort can win on short lists after filtering. The measurements exclude CSV handling, graph construction, SQL, HTTP and rendering.

## What this structure cannot answer

A pair graph supports one-hop lookup and weighted degree. It loses the identity of the baskets behind each aggregated edge. A triangle could come from three separate two-item baskets or one three-item basket. Investigating larger joint itemsets would require the original basket sets. Apriori could prune candidates using the support of smaller subsets. FP-growth could compress shared prefixes into a tree. Both address a broader search whose possible output can grow exponentially with the number of distinct items. For the pair-only questions here, enumerating observed pairs gives a workload that can be checked before computation.

The [scope comparison](dataset_validation.md) shows how changing the grouping unit reverses the interpretation of the most frequent pair.

## Further reading

- [Agrawal and Srikant (1994)](https://www.vldb.org/conf/1994/P487.PDF) describe support, confidence and the Apriori method of candidate generation.
- [Brin, Motwani and Silverstein (1997)](https://doi.org/10.1145/253260.253327) explain why high confidence alone can be misleading and relate observed co-occurrence to independence.
- [Han, Pei and Yin (2000)](https://doi.org/10.1145/342009.335372) describe FP-growth for longer frequent patterns.
- [Hahsler and Hornik (2007)](https://doi.org/10.3233/IDA-2007-11502) show how chance can produce high lift. The 20-basket cutoff used here is a practical minimum, not a significance test.
- [Raeder and Chawla (2011)](https://doi.org/10.1007/s13278-010-0003-7) discuss product networks for basket analysis.
