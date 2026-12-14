# Running application

These Edge screenshots show a local Django session in an isolated database loaded from the course CSV. The operator is a temporary test account. The SQL and record views use a display limit or a filter. Screens 06 and 09 use exactly the same population and threshold. Captures show the relevant part of each page.

| Screen | Reproduction and expected output |
| --- | --- |
| [01 Cleaning preview](01-preview.png) | Original DD-MM-YYYY source, preserve repeats. Preview reports 38,765 accepted rows. |
| [02 Records](02-records.png) | Select member 1808. All ten observations appear. |
| [03 Edit](03-edit.png) | Open record 1. The form retains the original date and product. |
| [04 SQL](04-sql.png) | Run common pairs with limit 5. The top pair occurs in 222 baskets. |
| [05 Overview](05-overview.png) | Reset the filters. Inspect totals, item reach, months, the histogram and empirical cumulative distribution. |
| [06 Lift ranking](06-recommendations.png) | Enter sausage, require 30 baskets, choose lift. Curd leads with 44 baskets and lift 1.447. |
| [07 Invalid dates](07-invalid-dates.png) | Enter a reversed range for 1808. The application hides results and exports until corrected. |
| [08 Product network](08-network.png) | At the default threshold of 20, the 20 leading positive pairs connect 28 products. |
| [09 Count ranking](09-count-ranking.png) | Repeat screen 06 using shared baskets. Whole milk now leads with 134 baskets and lift 0.940. |
| [10 Recommendation suggestions](10-autocomplete.png) | Type `milk` in **Recommend from item**. Four matching product names appear with their basket counts. Choose one full name. |
| [11 Basket search](11-filter.png) | Enter `milk` in **Basket contains item** with partial matching. The 2,958 qualifying baskets contain 8,827 observations, 2,087 members and 159 distinct products. Other vegetables appear in 276 of these baskets. |

Raising the threshold can remove high-lift pairs. The comparison in screens 06 and 09 changes only the score. The [whole-milk regression](../analysis/ranking_regression.json) also checks the previous release against the new ordering at 20 shared baskets.
