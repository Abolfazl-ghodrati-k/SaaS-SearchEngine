# All Phase 3 tenant/query and resource results

Frozen original aggregate, per-tenant and per-query gates use p95 strictly <400 ms, p99 strictly <800 ms and success >=99%. The full tenant×query distributions and all individual failures are also retained in analysis.json; these intersections are descriptive rather than additional frozen gates.

## attribution-reference

5000 products/tenant; 15 users; 274/274 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|92|100.00|365.3|1111.7|1367.6|1,1000,5000|FAIL|
|pilot-focused-20261015-khaneh|91|100.00|449.5|1085.3|1330.1|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|91|100.00|386.9|1014.2|1401.5|1,5000,1000|FAIL|
|broad|55|100.00|401.2|893.4|985.3|5000|FAIL|
|facets|56|100.00|423.6|953.3|1085.3|5000|FAIL|
|identifier|64|100.00|216.4|650.4|797.4|1|FAIL|
|moderate|57|100.00|324.5|951.0|1014.2|1000|FAIL|
|pagination|42|100.00|779.0|1330.1|1401.5|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 162.9/667.1/823.7.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.894|1.893|14.3|106.4|
|postgres|0.184|0.000|0.0|978.6|
|opensearch|0.243|0.000|0.0|1871.0|
|kafka|0.368|6.955|32.0|576.8|
|phase1-driver|0.090|0.291|3.9|83.1|

Host CPU busy 59.3%; CPU PSI some 2.674s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 1}; disk {'utilization_fraction': 0.07148814828656841, 'average_read_write_await_ms': 0.7713161346742458, 'completed_read_write_ios': 2287}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'7': 526}; sampled maximum application DB connections: 5. Startup identities and actual pool observations remain in analysis.json.

## attribution-selected

5000 products/tenant; 15 users; 315/315 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|106|100.00|190.8|754.8|1041.8|1000,1,5000|FAIL|
|pilot-focused-20261015-khaneh|104|100.00|150.0|715.3|967.3|1000,1,5000|FAIL|
|pilot-focused-20261015-pars|105|100.00|149.5|803.2|945.1|5000,1,1000|FAIL|
|broad|65|100.00|125.0|666.1|803.2|5000|FAIL|
|facets|62|100.00|197.7|868.8|1096.2|5000|FAIL|
|identifier|70|100.00|78.7|602.7|700.6|1|FAIL|
|moderate|64|100.00|175.2|801.5|945.1|1000|FAIL|
|pagination|54|100.00|379.5|984.4|1073.2|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 85.4/503.7/675.8.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.020|5.436|32.2|219.3|
|postgres|0.210|0.167|1.3|988.1|
|opensearch|0.290|0.000|0.0|1865.6|
|kafka|0.374|7.525|33.8|583.8|
|phase1-driver|0.101|0.290|4.2|83.3|

Host CPU busy 59.8%; CPU PSI some 2.848s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 1}; disk {'utilization_fraction': 0.08278872020266813, 'average_read_write_await_ms': 0.765648624130632, 'completed_read_write_ios': 3307}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 372, '9': 242}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## matrix-a-r1

5000 products/tenant; 15 users; 1289/1289 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|430|100.00|282.9|898.8|1235.7|5000,1,1000|FAIL|
|pilot-focused-20261015-khaneh|429|100.00|280.2|870.0|1151.3|1000,1,5000|FAIL|
|pilot-focused-20261015-pars|430|100.00|284.6|906.8|1225.8|1,1000,5000|FAIL|
|broad|268|100.00|251.0|710.4|901.8|5000|FAIL|
|facets|253|100.00|307.1|873.3|1172.4|5000|FAIL|
|identifier|290|100.00|154.3|525.1|780.5|1|FAIL|
|moderate|267|100.00|259.1|709.4|870.0|1000|FAIL|
|pagination|211|100.00|654.0|1216.6|1371.6|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 124.9/518.4/703.7.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.856|6.526|11.6|109.3|
|postgres|0.183|0.023|0.2|1012.0|
|opensearch|0.268|0.000|0.0|1867.9|
|kafka|0.299|29.485|26.7|584.8|
|phase1-driver|0.094|1.271|3.0|85.3|

Host CPU busy 58.4%; CPU PSI some 13.554s; swap deltas {'pswpin': 5, 'pswpout': 0, 'pgmajfault': 4}; disk {'utilization_fraction': 0.07698029982278834, 'average_read_write_await_ms': 0.763530090922211, 'completed_read_write_ios': 13858}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'7': 2499}; sampled maximum application DB connections: 4. Startup identities and actual pool observations remain in analysis.json.

## matrix-a-r2

5000 products/tenant; 15 users; 1252/1252 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|417|100.00|328.9|931.7|1317.4|1000,1,5000|FAIL|
|pilot-focused-20261015-khaneh|417|100.00|277.5|932.2|1208.2|1000,5000,1|FAIL|
|pilot-focused-20261015-pars|418|100.00|330.5|1001.3|1261.4|1,5000,1000|FAIL|
|broad|257|100.00|295.4|740.4|932.0|5000|FAIL|
|facets|250|100.00|326.5|843.3|1058.3|5000|FAIL|
|identifier|283|100.00|201.0|533.3|673.5|1|FAIL|
|moderate|259|100.00|305.6|754.3|872.9|1000|FAIL|
|pagination|203|100.00|727.6|1325.2|1480.5|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 146.7/544.1/685.5.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.900|7.731|15.2|95.5|
|postgres|0.194|0.063|0.3|1001.9|
|opensearch|0.278|0.000|0.0|1867.2|
|kafka|0.325|34.123|29.4|584.1|
|phase1-driver|0.099|2.213|3.6|85.8|

Host CPU busy 60.4%; CPU PSI some 13.993s; swap deltas {'pswpin': 3, 'pswpout': 0, 'pgmajfault': 7}; disk {'utilization_fraction': 0.07464492614928896, 'average_read_write_await_ms': 0.7805371739976644, 'completed_read_write_ios': 12845}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'7': 2424}; sampled maximum application DB connections: 4. Startup identities and actual pool observations remain in analysis.json.

## matrix-b-r1

5000 products/tenant; 15 users; 1425/1425 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|475|100.00|158.0|561.2|932.6|5000,1000,1|FAIL|
|pilot-focused-20261015-khaneh|476|100.00|158.8|717.5|1133.7|1,5000,1000|FAIL|
|pilot-focused-20261015-pars|474|100.00|162.1|523.2|970.8|5000,1,1000|FAIL|
|broad|291|100.00|135.5|553.4|972.0|5000|FAIL|
|facets|281|100.00|173.2|673.1|1008.6|5000|FAIL|
|identifier|306|100.00|90.6|319.2|697.7|1|PASS|
|moderate|290|100.00|136.9|529.3|1157.2|1000|FAIL|
|pagination|257|100.00|285.6|795.1|1678.5|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 79.7/314.2/585.9.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.000|25.781|29.4|220.4|
|postgres|0.215|0.085|0.1|1016.4|
|opensearch|0.324|0.087|0.2|1868.9|
|kafka|0.324|31.438|29.3|582.0|
|phase1-driver|0.109|1.322|3.6|85.7|

Host CPU busy 61.6%; CPU PSI some 15.182s; swap deltas {'pswpin': 2, 'pswpout': 0, 'pgmajfault': 4}; disk {'utilization_fraction': 0.08500734771597526, 'average_read_write_await_ms': 0.810516213066429, 'completed_read_write_ios': 14587}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 1603, '10': 1198}; sampled maximum application DB connections: 4. Startup identities and actual pool observations remain in analysis.json.

## matrix-b-r2

5000 products/tenant; 15 users; 1450/1450 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|482|100.00|177.2|527.3|777.8|5000,1,1000|FAIL|
|pilot-focused-20261015-khaneh|485|100.00|169.5|492.5|796.7|1,5000,1000|FAIL|
|pilot-focused-20261015-pars|483|100.00|164.0|482.9|767.7|1,5000,1000|FAIL|
|broad|299|100.00|142.7|410.5|603.2|5000|FAIL|
|facets|281|100.00|194.8|587.8|796.7|5000|FAIL|
|identifier|315|100.00|89.5|315.9|425.9|1|PASS|
|moderate|289|100.00|163.8|489.8|745.4|1000|FAIL|
|pagination|266|100.00|271.6|656.8|972.9|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 81.8/306.0/460.5.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.013|20.612|26.9|219.5|
|postgres|0.215|0.220|1.1|994.7|
|opensearch|0.334|0.006|0.1|1864.2|
|kafka|0.315|29.333|27.9|591.3|
|phase1-driver|0.112|2.109|3.7|86.0|

Host CPU busy 62.2%; CPU PSI some 14.502s; swap deltas {'pswpin': 5, 'pswpout': 0, 'pgmajfault': 5}; disk {'utilization_fraction': 0.08651962681262546, 'average_read_write_await_ms': 0.791167770108466, 'completed_read_write_ios': 14198}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 1158, '9': 1693}; sampled maximum application DB connections: 4. Startup identities and actual pool observations remain in analysis.json.

## matrix-c-r1

5000 products/tenant; 15 users; 1259/1259 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|420|100.00|326.2|941.3|1157.7|1000,1,5000|FAIL|
|pilot-focused-20261015-khaneh|420|100.00|285.8|924.9|1340.4|5000,1000,1|FAIL|
|pilot-focused-20261015-pars|419|100.00|346.5|966.4|1198.3|1,1000,5000|FAIL|
|broad|256|100.00|307.2|790.2|964.5|5000|FAIL|
|facets|250|100.00|357.8|845.4|1068.9|5000|FAIL|
|identifier|284|100.00|190.9|584.7|793.5|1|FAIL|
|moderate|260|100.00|298.0|772.2|1117.8|1000|FAIL|
|pagination|209|100.00|619.9|1330.1|1473.4|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 140.1/558.5/766.9.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.906|7.741|14.7|96.2|
|postgres|0.198|0.015|0.1|1019.7|
|opensearch|0.290|0.000|0.0|1861.9|
|kafka|0.333|33.106|30.0|589.5|
|phase1-driver|0.100|2.151|4.0|85.2|

Host CPU busy 61.0%; CPU PSI some 14.206s; swap deltas {'pswpin': 2, 'pswpout': 0, 'pgmajfault': 4}; disk {'utilization_fraction': 0.07667483069858, 'average_read_write_await_ms': 0.8110372942775177, 'completed_read_write_ios': 13246}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'7': 2443}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## matrix-c-r2

5000 products/tenant; 15 users; 1227/1227 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|408|100.00|395.0|1015.3|1430.4|5000,1000,1|FAIL|
|pilot-focused-20261015-khaneh|409|100.00|316.6|1008.0|1214.6|1000,5000,1|FAIL|
|pilot-focused-20261015-pars|410|100.00|370.6|999.7|1290.1|5000,1000,1|FAIL|
|broad|256|100.00|329.6|847.3|1137.0|5000|FAIL|
|facets|243|100.00|436.1|924.5|1290.1|5000|FAIL|
|identifier|277|100.00|201.8|646.1|871.4|1|FAIL|
|moderate|258|100.00|300.8|833.1|1008.1|1000|FAIL|
|pagination|193|100.00|821.8|1371.4|1832.4|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 150.6/602.2/835.8.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.894|7.484|14.1|104.4|
|postgres|0.192|0.206|0.3|1002.5|
|opensearch|0.275|0.006|0.1|1866.5|
|kafka|0.331|33.362|30.1|573.7|
|phase1-driver|0.097|1.883|3.9|85.3|

Host CPU busy 61.1%; CPU PSI some 14.663s; swap deltas {'pswpin': 7, 'pswpout': 0, 'pgmajfault': 8}; disk {'utilization_fraction': 0.07505075305481479, 'average_read_write_await_ms': 0.7826637847506894, 'completed_read_write_ios': 13417}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'7': 2370}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## matrix-d-r1

5000 products/tenant; 15 users; 1441/1441 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|480|100.00|144.8|549.6|725.5|1,5000,1000|FAIL|
|pilot-focused-20261015-khaneh|483|100.00|157.2|521.1|930.4|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|478|100.00|159.0|574.0|923.7|5000,1000,1|FAIL|
|broad|295|100.00|129.3|482.7|892.8|5000|FAIL|
|facets|287|100.00|168.3|501.5|822.3|5000|FAIL|
|identifier|309|100.00|87.1|363.1|618.8|1|PASS|
|moderate|297|100.00|132.4|424.1|579.3|1000|FAIL|
|pagination|253|100.00|324.8|775.9|1081.9|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 80.1/303.8/496.7.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.009|23.214|27.9|220.6|
|postgres|0.219|0.022|0.1|1016.3|
|opensearch|0.323|0.000|0.0|1868.8|
|kafka|0.342|33.678|31.0|588.7|
|phase1-driver|0.111|2.364|4.1|85.6|

Host CPU busy 62.5%; CPU PSI some 14.750s; swap deltas {'pswpin': 8, 'pswpout': 0, 'pgmajfault': 7}; disk {'utilization_fraction': 0.08506152454568973, 'average_read_write_await_ms': 0.7827301846929735, 'completed_read_write_ios': 14673}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 1352, '9': 1474}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## matrix-d-r2

5000 products/tenant; 15 users; 1445/1445 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|480|100.00|166.0|547.1|753.4|5000,1,1000|FAIL|
|pilot-focused-20261015-khaneh|482|100.00|157.1|502.4|864.6|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|483|100.00|160.4|515.2|719.0|5000,1,1000|FAIL|
|broad|296|100.00|146.2|391.8|622.2|5000|PASS|
|facets|286|100.00|176.3|520.6|719.0|5000|FAIL|
|identifier|306|100.00|102.4|382.8|618.4|1|PASS|
|moderate|302|100.00|126.4|352.6|431.9|1000|PASS|
|pagination|255|100.00|316.1|745.4|993.1|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 81.8/297.0/478.2.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.006|20.257|26.7|218.2|
|postgres|0.222|0.069|0.3|1018.7|
|opensearch|0.327|0.000|0.0|1862.4|
|kafka|0.326|34.115|29.2|586.3|
|phase1-driver|0.112|2.600|4.2|86.0|

Host CPU busy 61.6%; CPU PSI some 14.905s; swap deltas {'pswpin': 5, 'pswpout': 0, 'pgmajfault': 9}; disk {'utilization_fraction': 0.08561442905090495, 'average_read_write_await_ms': 0.7961501177122282, 'completed_read_write_ios': 14442}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 1571, '10': 1268}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## production-smoke

5000 products/tenant; 15 users; 329/329 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|111|100.00|150.1|524.6|1062.5|5000,1000,1|FAIL|
|pilot-focused-20261015-khaneh|109|100.00|167.0|467.0|788.7|1000,1,5000|FAIL|
|pilot-focused-20261015-pars|109|100.00|170.1|598.0|1040.6|5000,1,1000|FAIL|
|broad|67|100.00|155.1|419.7|1040.6|5000|FAIL|
|facets|65|100.00|178.9|700.0|1382.5|5000|FAIL|
|identifier|70|100.00|81.9|302.0|1194.8|1|FAIL|
|moderate|67|100.00|147.7|496.4|759.8|1000|FAIL|
|pagination|60|100.00|237.1|598.0|1004.0|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 78.6/274.7/666.5.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.921|2.792|19.1|219.9|
|postgres|0.227|0.077|0.8|999.0|
|opensearch|0.316|0.000|0.0|1865.4|
|kafka|0.378|8.406|36.0|584.2|
|phase1-driver|0.109|0.321|4.2|83.7|

Host CPU busy 62.5%; CPU PSI some 3.099s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 0}; disk {'utilization_fraction': 0.08550667946207895, 'average_read_write_await_ms': 0.8299295774647887, 'completed_read_write_ios': 2840}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## quota-2cpu-r1

5000 products/tenant; 15 users; 704/704 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|235|100.00|145.7|514.8|735.2|5000,1,1000|FAIL|
|pilot-focused-20261015-khaneh|236|100.00|156.0|468.1|598.9|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|233|100.00|155.0|550.6|720.9|5000,1,1000|FAIL|
|broad|142|100.00|141.0|457.0|603.4|5000|FAIL|
|facets|139|100.00|166.4|516.2|598.9|5000|FAIL|
|identifier|152|100.00|78.1|275.2|587.9|1|PASS|
|moderate|144|100.00|131.2|318.9|583.9|1000|PASS|
|pagination|127|100.00|291.8|670.6|789.7|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 77.0/282.0/413.5.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.998|1.203|5.8|217.4|
|postgres|0.225|0.077|0.6|995.4|
|opensearch|0.329|0.000|0.0|1865.6|
|kafka|0.345|16.804|31.2|577.4|
|phase1-driver|0.117|1.155|4.7|91.8|

Host CPU busy 62.6%; CPU PSI some 7.496s; swap deltas {'pswpin': 1, 'pswpout': 0, 'pgmajfault': 1}; disk {'utilization_fraction': 0.08537080920044524, 'average_read_write_await_ms': 0.8120549759894022, 'completed_read_write_ios': 6039}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 813, '10': 570}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## quota-2cpu-r2

5000 products/tenant; 15 users; 678/678 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|226|100.00|157.0|571.0|674.7|5000,1,1000|FAIL|
|pilot-focused-20261015-khaneh|225|100.00|193.0|634.0|877.4|1,1000,5000|FAIL|
|pilot-focused-20261015-pars|227|100.00|197.0|636.3|909.9|1,1000,5000|FAIL|
|broad|139|100.00|150.3|531.1|732.0|5000|FAIL|
|facets|133|100.00|240.6|598.2|777.6|5000|FAIL|
|identifier|150|100.00|90.1|341.0|473.5|1|PASS|
|moderate|140|100.00|127.7|533.8|845.4|1000|FAIL|
|pagination|116|100.00|378.8|781.7|966.3|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 85.0/341.9/551.6.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.991|2.336|8.9|220.5|
|postgres|0.217|0.050|0.4|992.8|
|opensearch|0.311|0.141|0.2|1866.0|
|kafka|0.360|16.296|32.1|577.4|
|phase1-driver|0.112|0.987|4.2|84.9|

Host CPU busy 62.0%; CPU PSI some 7.218s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 26}; disk {'utilization_fraction': 0.08255695800529118, 'average_read_write_await_ms': 0.8354011579818031, 'completed_read_write_ios': 6045}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 686, '10': 636}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## quota-fixed-r1

5000 products/tenant; 15 users; 693/693 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|234|100.00|150.9|665.3|1183.8|5000,1000,1|FAIL|
|pilot-focused-20261015-khaneh|229|100.00|150.6|567.8|1028.9|5000,1000,1|FAIL|
|pilot-focused-20261015-pars|230|100.00|146.5|560.7|811.2|5000,1,1000|FAIL|
|broad|143|100.00|119.8|491.4|811.2|5000|FAIL|
|facets|137|100.00|170.6|580.6|888.6|5000|FAIL|
|identifier|148|100.00|78.9|363.0|709.8|1|PASS|
|moderate|142|100.00|131.1|484.8|1055.5|1000|FAIL|
|pagination|123|100.00|302.8|800.4|1498.1|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 75.5/302.7/632.4.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.000|10.551|27.7|211.2|
|postgres|0.219|0.062|0.2|989.4|
|opensearch|0.322|0.000|0.0|1871.8|
|kafka|0.305|13.995|27.5|579.6|
|phase1-driver|0.111|1.100|3.9|84.7|

Host CPU busy 61.9%; CPU PSI some 7.222s; swap deltas {'pswpin': 4, 'pswpout': 0, 'pgmajfault': 10}; disk {'utilization_fraction': 0.08521865417989558, 'average_read_write_await_ms': 0.8170890188434048, 'completed_read_write_ios': 6156}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 646, '9': 715}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## quota-fixed-r2

5000 products/tenant; 15 users; 681/681 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|227|100.00|157.0|794.1|1765.8|1,5000,1000|FAIL|
|pilot-focused-20261015-khaneh|227|100.00|154.2|1078.4|2168.3|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|227|100.00|156.7|682.3|1389.8|1000,1,5000|FAIL|
|broad|138|100.00|131.3|1075.1|1313.2|5000|FAIL|
|facets|132|100.00|184.8|1029.4|1809.1|5000|FAIL|
|identifier|147|100.00|89.8|533.8|1338.9|1|FAIL|
|moderate|139|100.00|131.9|926.5|1765.8|1000|FAIL|
|pagination|125|100.00|250.4|1002.8|3200.6|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 78.1/395.1/1245.2.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.021|11.837|28.4|220.3|
|postgres|0.235|0.113|0.6|994.0|
|opensearch|0.333|0.000|0.0|1865.7|
|kafka|0.336|16.503|30.2|586.3|
|phase1-driver|0.119|1.478|5.2|84.4|

Host CPU busy 65.5%; CPU PSI some 9.536s; swap deltas {'pswpin': 18, 'pswpout': 0, 'pgmajfault': 18}; disk {'utilization_fraction': 0.0825585722258002, 'average_read_write_await_ms': 0.8002423140996516, 'completed_read_write_ios': 6603}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 678, '10': 662}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## reference-u15

5000 products/tenant; 15 users; 293/293 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|99|100.00|272.6|905.2|1279.2|5000,1,1000|FAIL|
|pilot-focused-20261015-khaneh|96|100.00|288.8|829.2|977.6|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|98|100.00|278.7|861.9|961.0|5000,1,1000|FAIL|
|broad|59|100.00|281.9|829.2|905.2|5000|FAIL|
|facets|59|100.00|302.4|807.6|880.9|5000|FAIL|
|identifier|65|100.00|150.4|528.6|740.0|1|FAIL|
|moderate|60|100.00|258.4|765.1|828.5|1000|FAIL|
|pagination|50|100.00|587.2|990.0|1279.2|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 126.3/502.4/661.7.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.872|0.916|13.6|96.2|
|postgres|0.185|0.058|0.4|1020.2|
|opensearch|0.263|0.000|0.0|1861.8|
|kafka|0.358|7.083|33.0|577.4|
|phase1-driver|0.096|0.637|3.6|83.3|

Host CPU busy 60.6%; CPU PSI some 2.735s; swap deltas {'pswpin': 263, 'pswpout': 0, 'pgmajfault': 38}; disk {'utilization_fraction': 0.07891501291617734, 'average_read_write_await_ms': 0.7611837577426015, 'completed_read_write_ios': 2906}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'7': 571}; sampled maximum application DB connections: 5. Startup identities and actual pool observations remain in analysis.json.

## scale-n500-u1

Setup/status: failed. [Errno 2] No such file or directory: '/home/babi/Documents/Codes/SaasSearchEngine/docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49/remediation/targets.json'

## scale-n500-u1-r2

500 products/tenant; 1 users; 109/109 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|36|100.00|87.8|214.1|228.3|100,500,1|PASS|
|pilot-focused-20261015-v48-khaneh|36|100.00|88.2|187.9|188.3|500,1,100|PASS|
|pilot-focused-20261015-v48-pars|37|100.00|94.9|211.3|271.4|1,500,100|PASS|
|broad|22|100.00|85.0|107.2|167.2|500|PASS|
|facets|22|100.00|102.4|119.5|128.1|500|PASS|
|identifier|22|100.00|59.3|73.9|104.9|1|PASS|
|moderate|22|100.00|80.6|103.1|122.0|100|PASS|
|pagination|21|100.00|186.4|228.3|271.4|500|PASS|

HTTP aggregate p50/p95/p99 ms: 58.4/95.8/119.6.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.226|0.018|0.5|210.9|
|postgres|0.079|0.025|0.1|993.7|
|opensearch|0.079|0.000|0.0|1869.1|
|kafka|0.276|28.853|24.8|585.9|
|phase1-driver|0.033|0.303|3.1|60.2|

Host CPU busy 44.0%; CPU PSI some 10.661s; swap deltas {'pswpin': 2, 'pswpout': 0, 'pgmajfault': 7}; disk {'utilization_fraction': 0.02572184659163915, 'average_read_write_await_ms': 0.7236572365723657, 'completed_read_write_ios': 7317}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 217}; sampled maximum application DB connections: 2. Startup identities and actual pool observations remain in analysis.json.

## scale-n500-u15

500 products/tenant; 15 users; 1423/1423 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|475|100.00|154.1|665.2|898.2|100,1,500|FAIL|
|pilot-focused-20261015-v48-khaneh|476|100.00|163.9|694.4|967.8|500,100,1|FAIL|
|pilot-focused-20261015-v48-pars|472|100.00|156.3|665.8|976.5|1,500,100|FAIL|
|broad|294|100.00|127.6|474.9|764.8|500|FAIL|
|facets|275|100.00|167.6|777.3|982.3|500|FAIL|
|identifier|306|100.00|92.0|463.8|639.4|1|FAIL|
|moderate|288|100.00|145.3|564.4|898.2|100|FAIL|
|pagination|260|100.00|274.2|807.5|1249.6|500|FAIL|

HTTP aggregate p50/p95/p99 ms: 79.8/346.3/620.0.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.007|27.837|28.5|219.4|
|postgres|0.219|0.142|0.4|1018.6|
|opensearch|0.303|0.000|0.1|1862.7|
|kafka|0.318|31.420|28.6|583.4|
|phase1-driver|0.112|1.891|3.7|70.7|

Host CPU busy 61.1%; CPU PSI some 14.545s; swap deltas {'pswpin': 6, 'pswpout': 0, 'pgmajfault': 5}; disk {'utilization_fraction': 0.0860150265470116, 'average_read_write_await_ms': 0.7785360631607119, 'completed_read_write_ios': 14946}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 1231, '9': 1569}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## scale-n500-u5

500 products/tenant; 5 users; 535/535 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|179|100.00|102.8|206.7|334.3|100,500,1|PASS|
|pilot-focused-20261015-v48-khaneh|177|100.00|100.5|210.0|331.0|500,100,1|PASS|
|pilot-focused-20261015-v48-pars|179|100.00|104.5|214.1|312.8|1,500,100|PASS|
|broad|108|100.00|100.6|146.2|170.8|500|PASS|
|facets|107|100.00|107.9|146.7|164.1|500|PASS|
|identifier|112|100.00|59.7|100.2|122.9|1|PASS|
|moderate|108|100.00|101.3|145.2|264.9|100|PASS|
|pagination|100|100.00|188.8|255.2|354.7|500|PASS|

HTTP aggregate p50/p95/p99 ms: 59.7/105.6/137.6.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.439|0.961|3.2|211.7|
|postgres|0.122|0.019|0.2|1011.5|
|opensearch|0.144|0.000|0.0|1869.3|
|kafka|0.297|30.121|26.8|585.8|
|phase1-driver|0.056|0.833|2.5|66.8|

Host CPU busy 48.9%; CPU PSI some 11.338s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 8}; disk {'utilization_fraction': 0.044742797673530725, 'average_read_write_await_ms': 0.7172655927302768, 'completed_read_write_ios': 9684}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 432, '9': 626}; sampled maximum application DB connections: 5. Startup identities and actual pool observations remain in analysis.json.

## scale-n5000-u1

5000 products/tenant; 1 users; 108/108 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|36|100.00|96.7|224.5|230.8|1000,5000,1|PASS|
|pilot-focused-20261015-khaneh|36|100.00|90.7|211.6|215.7|5000,1,1000|PASS|
|pilot-focused-20261015-pars|36|100.00|88.5|188.5|235.8|1,5000,1000|PASS|
|broad|22|100.00|87.6|114.8|207.9|5000|PASS|
|facets|21|100.00|103.3|137.3|142.4|5000|PASS|
|identifier|22|100.00|57.0|95.0|110.7|1|PASS|
|moderate|22|100.00|89.8|111.6|127.3|1000|PASS|
|pagination|21|100.00|179.1|230.8|235.8|5000|PASS|

HTTP aggregate p50/p95/p99 ms: 57.9/101.1/115.1.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.230|0.166|0.6|211.3|
|postgres|0.081|0.106|0.3|1023.0|
|opensearch|0.086|0.000|0.0|1863.0|
|kafka|0.289|31.218|26.1|590.3|
|phase1-driver|0.034|0.447|4.4|75.3|

Host CPU busy 45.5%; CPU PSI some 10.240s; swap deltas {'pswpin': 1, 'pswpout': 0, 'pgmajfault': 6}; disk {'utilization_fraction': 0.026337728106067895, 'average_read_write_await_ms': 0.6993577736151994, 'completed_read_write_ios': 7474}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 215}; sampled maximum application DB connections: 2. Startup identities and actual pool observations remain in analysis.json.

## scale-n5000-u5

5000 products/tenant; 5 users; 533/533 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|177|100.00|99.5|235.4|300.3|1000,5000,1|PASS|
|pilot-focused-20261015-khaneh|177|100.00|103.2|231.7|266.2|5000,1000,1|PASS|
|pilot-focused-20261015-pars|179|100.00|99.6|207.6|308.2|1,5000,1000|PASS|
|broad|108|100.00|97.3|155.1|266.2|5000|PASS|
|facets|106|100.00|112.0|176.2|252.4|5000|PASS|
|identifier|112|100.00|59.0|94.4|112.6|1|PASS|
|moderate|108|100.00|95.6|134.6|200.2|1000|PASS|
|pagination|99|100.00|190.2|287.8|472.6|5000|PASS|

HTTP aggregate p50/p95/p99 ms: 59.4/114.2/167.1.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.456|1.115|3.1|213.6|
|postgres|0.124|0.029|0.1|1022.6|
|opensearch|0.154|0.000|0.0|1867.7|
|kafka|0.332|33.735|30.6|582.0|
|phase1-driver|0.058|1.257|3.2|78.8|

Host CPU busy 49.1%; CPU PSI some 11.643s; swap deltas {'pswpin': 11, 'pswpout': 0, 'pgmajfault': 11}; disk {'utilization_fraction': 0.04551776328150551, 'average_read_write_await_ms': 0.706210675867668, 'completed_read_write_ios': 9854}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'8': 725, '9': 328}; sampled maximum application DB connections: 5. Startup identities and actual pool observations remain in analysis.json.

## scale-n50000-u1-ineligible

50000 products/tenant; 1 users; 108/108 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-20261009-pilot-aria|36|100.00|96.6|242.6|242.7|10000,50000,1|PASS|
|pilot-20261009-pilot-khaneh|36|100.00|96.9|210.5|216.7|50000,1,10000|PASS|
|pilot-20261009-pilot-pars|36|100.00|98.1|244.6|247.2|1,50000,10000|PASS|
|broad|22|100.00|89.0|139.1|172.4|50000|PASS|
|facets|21|100.00|127.1|161.0|165.3|50000|PASS|
|identifier|22|100.00|60.0|72.4|157.7|1|PASS|
|moderate|22|100.00|91.4|119.0|137.2|10000|PASS|
|pagination|21|100.00|210.5|244.6|247.2|50000|PASS|

HTTP aggregate p50/p95/p99 ms: 58.5/126.1/145.2.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.229|0.176|0.3|208.4|
|postgres|0.078|0.016|0.1|971.2|
|opensearch|0.091|0.000|0.0|1863.3|
|kafka|0.284|30.764|25.0|583.3|
|phase1-driver|0.033|0.374|2.8|204.4|

Host CPU busy 42.7%; CPU PSI some 10.499s; swap deltas {'pswpin': 0, 'pswpout': 14375, 'pgmajfault': 6}; disk {'utilization_fraction': 0.0259127045874532, 'average_read_write_await_ms': 2.759879476184958, 'completed_read_write_ios': 8629}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 215}; sampled maximum application DB connections: 2. Startup identities and actual pool observations remain in analysis.json.

## scale-n50000-u15-ineligible

50000 products/tenant; 15 users; 1357/1357 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-20261009-pilot-aria|452|100.00|185.7|935.5|1308.6|50000,1,10000|FAIL|
|pilot-20261009-pilot-khaneh|452|100.00|198.1|823.8|1315.3|1,50000,10000|FAIL|
|pilot-20261009-pilot-pars|453|100.00|181.0|810.6|1361.7|1,50000,10000|FAIL|
|broad|282|100.00|140.4|640.1|1233.7|50000|FAIL|
|facets|269|100.00|210.0|760.4|1350.8|50000|FAIL|
|identifier|300|100.00|82.6|511.6|1031.2|1|FAIL|
|moderate|271|100.00|188.1|820.3|1361.7|10000|FAIL|
|pagination|235|100.00|364.2|1140.6|1736.7|50000|FAIL|

HTTP aggregate p50/p95/p99 ms: 92.5/443.5/938.7.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.988|20.389|24.7|222.2|
|postgres|0.216|0.157|0.4|986.3|
|opensearch|0.478|0.087|0.3|1865.5|
|kafka|0.350|34.185|32.1|589.0|
|phase1-driver|0.108|1.795|4.1|212.9|

Host CPU busy 63.2%; CPU PSI some 15.490s; swap deltas {'pswpin': 37, 'pswpout': 0, 'pgmajfault': 9}; disk {'utilization_fraction': 0.09253281355747546, 'average_read_write_await_ms': 0.8380883034354935, 'completed_read_write_ios': 15107}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 765, '9': 1884}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## scale-n50000-u5-ineligible

50000 products/tenant; 5 users; 519/519 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-20261009-pilot-aria|173|100.00|125.8|252.4|421.0|10000,50000,1|PASS|
|pilot-20261009-pilot-khaneh|173|100.00|131.2|325.6|465.4|50000,10000,1|PASS|
|pilot-20261009-pilot-pars|173|100.00|124.0|267.0|473.2|1,50000,10000|PASS|
|broad|105|100.00|120.1|209.6|288.5|50000|PASS|
|facets|103|100.00|138.5|255.3|343.4|50000|PASS|
|identifier|111|100.00|61.5|159.6|217.7|1|PASS|
|moderate|105|100.00|119.4|244.3|288.8|10000|PASS|
|pagination|95|100.00|231.3|421.0|574.0|50000|FAIL|

HTTP aggregate p50/p95/p99 ms: 67.4/152.0/242.5.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.464|2.718|4.8|215.4|
|postgres|0.131|0.135|0.4|977.4|
|opensearch|0.215|0.000|0.1|1869.7|
|kafka|0.339|39.623|31.1|585.0|
|phase1-driver|0.057|1.375|3.2|201.0|

Host CPU busy 54.0%; CPU PSI some 13.171s; swap deltas {'pswpin': 48, 'pswpout': 0, 'pgmajfault': 38}; disk {'utilization_fraction': 0.04410785029330676, 'average_read_write_await_ms': 0.7512114750920721, 'completed_read_write_ios': 10318}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 531, '9': 491}; sampled maximum application DB connections: 5. Startup identities and actual pool observations remain in analysis.json.

