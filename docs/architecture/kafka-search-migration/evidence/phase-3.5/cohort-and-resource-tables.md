# All Phase 3.5 tenant/query and resource results

Frozen original aggregate, per-tenant and per-query gates use p95 strictly <400 ms, p99 strictly <800 ms and success >=99%. The full tenant×query distributions and all individual failures are also retained in analysis.json; these intersections are descriptive rather than additional frozen gates.

## baseline-detail

Setup/status: failed. ['search-pilot-20261009-pilot-probe-run-756680309bc9', 'search-pilot-20261009-pilot-kafka-1', 'search-pilot-20261009-pilot-opensearch-1', 'search-pilot-20261009-pilot-postgres-1']

## baseline-detail-r2

5000 products/tenant; 15 users; 311/311 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|104|100.00|191.3|647.7|802.1|1000,5000,1|FAIL|
|pilot-focused-20261015-khaneh|104|100.00|200.0|654.1|833.0|1,5000,1000|FAIL|
|pilot-focused-20261015-pars|103|100.00|171.0|550.5|852.4|5000,1,1000|FAIL|
|broad|63|100.00|177.5|636.2|695.2|5000|FAIL|
|facets|63|100.00|152.1|501.9|802.1|5000|FAIL|
|identifier|67|100.00|89.5|477.5|526.8|1|FAIL|
|moderate|62|100.00|197.5|560.5|697.6|1000|FAIL|
|pagination|56|100.00|263.6|852.4|1101.9|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 90.7/380.2/526.6.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.003|5.136|24.1|219.8|
|postgres|0.216|0.035|0.8|1019.9|
|opensearch|0.541|0.055|0.4|1882.7|
|kafka|0.352|6.578|32.6|577.4|
|phase1-driver|0.102|0.338|3.8|83.3|

Host CPU busy 64.2%; CPU PSI some 3.258s; swap deltas {'pswpin': 94, 'pswpout': 0, 'pgmajfault': 53}; disk {'utilization_fraction': 0.11716360455911212, 'average_read_write_await_ms': 0.74055566660004, 'completed_read_write_ios': 5003}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 254, '8': 357}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## candidate-detail

5000 products/tenant; 15 users; 318/318 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|105|100.00|179.1|699.3|1053.3|1,1000,5000|FAIL|
|pilot-focused-20261015-khaneh|108|100.00|177.6|738.9|810.0|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|105|100.00|199.9|635.7|772.9|1000,5000,1|FAIL|
|broad|64|100.00|175.5|608.7|635.7|5000|FAIL|
|facets|64|100.00|177.6|637.9|775.2|5000|FAIL|
|identifier|70|100.00|102.9|400.5|494.4|1|FAIL|
|moderate|65|100.00|197.7|636.7|747.2|1000|FAIL|
|pagination|55|100.00|393.0|1053.3|1108.0|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 95.4/397.4/549.4.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.049|4.234|31.1|219.6|
|postgres|0.230|0.155|0.9|1022.1|
|opensearch|0.381|0.043|0.4|1898.8|
|kafka|0.365|7.469|33.2|574.0|
|phase1-driver|0.109|0.269|2.7|89.8|

Host CPU busy 64.9%; CPU PSI some 2.882s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 0}; disk {'utilization_fraction': 0.08091744777662514, 'average_read_write_await_ms': 0.8072877535687453, 'completed_read_write_ios': 2662}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 381, '10': 240}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## candidate-n500-u1

500 products/tenant; 1 users; 105/105 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|35|100.00|91.6|219.9|893.0|100,500,1|FAIL|
|pilot-focused-20261015-v48-khaneh|35|100.00|95.6|197.3|716.9|500,1,100|PASS|
|pilot-focused-20261015-v48-pars|35|100.00|93.0|443.1|2064.3|1,500,100|FAIL|
|broad|21|100.00|91.3|106.3|716.9|500|PASS|
|facets|21|100.00|103.8|123.4|126.8|500|PASS|
|identifier|21|100.00|62.6|105.5|2064.3|1|FAIL|
|moderate|21|100.00|87.8|123.3|893.0|100|FAIL|
|pagination|21|100.00|179.7|219.9|443.1|500|PASS|

HTTP aggregate p50/p95/p99 ms: 58.5/97.7/699.6.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.233|0.257|0.9|214.4|
|postgres|0.082|0.042|0.3|988.9|
|opensearch|0.079|0.000|0.0|1897.3|
|kafka|0.314|35.006|28.6|591.7|
|phase1-driver|0.035|0.482|4.8|57.8|

Host CPU busy 42.7%; CPU PSI some 10.072s; swap deltas {'pswpin': 1, 'pswpout': 0, 'pgmajfault': 6}; disk {'utilization_fraction': 0.060709372034373196, 'average_read_write_await_ms': 2.30757661214514, 'completed_read_write_ios': 5319}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 210}; sampled maximum application DB connections: 2. Startup identities and actual pool observations remain in analysis.json.

## candidate-n500-u1-r2

500 products/tenant; 1 users; 109/109 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|36|100.00|92.8|171.6|176.7|100,500,1|PASS|
|pilot-focused-20261015-v48-khaneh|36|100.00|90.7|204.0|215.6|500,1,100|PASS|
|pilot-focused-20261015-v48-pars|37|100.00|101.7|177.8|186.6|1,500,100|PASS|
|broad|22|100.00|88.9|127.5|162.8|500|PASS|
|facets|22|100.00|113.8|165.9|215.6|500|PASS|
|identifier|22|100.00|67.2|82.6|120.4|1|PASS|
|moderate|22|100.00|81.4|101.7|122.6|100|PASS|
|pagination|21|100.00|167.1|189.7|204.0|500|PASS|

HTTP aggregate p50/p95/p99 ms: 56.5/101.3/120.2.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.242|0.072|0.8|212.7|
|postgres|0.083|0.000|0.0|997.1|
|opensearch|0.081|0.000|0.0|1901.8|
|kafka|0.308|34.206|27.7|593.4|
|phase1-driver|0.035|0.588|4.7|59.7|

Host CPU busy 44.2%; CPU PSI some 10.505s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 0}; disk {'utilization_fraction': 0.02608749894417612, 'average_read_write_await_ms': 0.7484575225439013, 'completed_read_write_ios': 6321}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 217}; sampled maximum application DB connections: 3. Startup identities and actual pool observations remain in analysis.json.

## candidate-n500-u15

500 products/tenant; 15 users; 1395/1395 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|464|100.00|167.7|700.3|1874.4|500,1,100|FAIL|
|pilot-focused-20261015-v48-khaneh|465|100.00|170.8|642.5|1129.5|500,1,100|FAIL|
|pilot-focused-20261015-v48-pars|466|100.00|177.9|657.2|1663.4|500,100,1|FAIL|
|broad|284|100.00|153.7|610.3|1129.5|500|FAIL|
|facets|275|100.00|189.7|659.7|2172.5|500|FAIL|
|identifier|299|100.00|100.9|454.7|1463.0|1|FAIL|
|moderate|283|100.00|149.7|588.4|1517.0|100|FAIL|
|pagination|254|100.00|285.9|818.6|2538.6|500|FAIL|

HTTP aggregate p50/p95/p99 ms: 83.1/393.0/711.1.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.042|30.237|34.8|223.1|
|postgres|0.224|0.082|0.4|1011.0|
|opensearch|0.304|0.010|0.2|1906.0|
|kafka|0.326|32.076|28.6|598.1|
|phase1-driver|0.116|2.929|5.4|70.3|

Host CPU busy 63.8%; CPU PSI some 17.242s; swap deltas {'pswpin': 4, 'pswpout': 0, 'pgmajfault': 5}; disk {'utilization_fraction': 0.08186540748234078, 'average_read_write_await_ms': 0.7872907717375204, 'completed_read_write_ios': 13502}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 1437, '8': 1308}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## candidate-n500-u5

500 products/tenant; 5 users; 537/537 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|180|100.00|97.9|189.1|311.5|100,500,1|PASS|
|pilot-focused-20261015-v48-khaneh|178|100.00|96.9|197.4|261.8|500,100,1|PASS|
|pilot-focused-20261015-v48-pars|179|100.00|102.9|208.1|310.9|1,500,100|PASS|
|broad|108|100.00|93.6|136.9|181.7|500|PASS|
|facets|107|100.00|111.9|163.7|285.1|500|PASS|
|identifier|112|100.00|63.0|100.4|125.1|1|PASS|
|moderate|109|100.00|93.8|141.2|189.1|100|PASS|
|pagination|101|100.00|166.6|256.3|308.9|500|PASS|

HTTP aggregate p50/p95/p99 ms: 57.6/105.8/149.5.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.446|1.253|3.3|216.7|
|postgres|0.126|0.025|0.2|1008.1|
|opensearch|0.146|0.000|0.0|1901.3|
|kafka|0.341|37.960|31.3|586.9|
|phase1-driver|0.059|1.156|3.8|58.7|

Host CPU busy 51.1%; CPU PSI some 11.312s; swap deltas {'pswpin': 1, 'pswpout': 0, 'pgmajfault': 3}; disk {'utilization_fraction': 0.044488453069952374, 'average_read_write_await_ms': 0.7828545577923547, 'completed_read_write_ios': 8842}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 631, '9': 432}; sampled maximum application DB connections: 5. Startup identities and actual pool observations remain in analysis.json.

## candidate-n5000-u1

5000 products/tenant; 1 users; 100/100 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|33|100.00|104.0|289.3|6280.8|1000,5000,1|FAIL|
|pilot-focused-20261015-khaneh|33|100.00|96.5|192.0|2255.9|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|34|100.00|99.7|203.4|234.5|1,5000,1000|PASS|
|broad|20|100.00|94.4|114.1|289.3|5000|PASS|
|facets|20|100.00|109.4|148.9|191.1|5000|PASS|
|identifier|20|100.00|59.6|72.2|128.8|1|PASS|
|moderate|20|100.00|96.6|139.0|2255.9|1000|FAIL|
|pagination|20|100.00|173.0|235.1|6280.8|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 59.3/121.8/1282.2.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.234|0.047|0.6|211.7|
|postgres|0.083|0.005|0.1|1003.2|
|opensearch|0.081|0.000|0.0|1898.0|
|kafka|0.298|32.921|26.7|594.1|
|phase1-driver|0.035|0.749|5.7|75.4|

Host CPU busy 43.1%; CPU PSI some 10.372s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 2}; disk {'utilization_fraction': 0.09800376334483854, 'average_read_write_await_ms': 2.775340136054422, 'completed_read_write_ios': 5880}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'8': 200}; sampled maximum application DB connections: 3. Startup identities and actual pool observations remain in analysis.json.

## candidate-n5000-u1-r2

5000 products/tenant; 1 users; 108/108 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|36|100.00|91.0|200.6|240.9|1000,5000,1|PASS|
|pilot-focused-20261015-khaneh|36|100.00|95.6|195.1|271.2|5000,1,1000|PASS|
|pilot-focused-20261015-pars|36|100.00|103.6|208.0|241.8|1,5000,1000|PASS|
|broad|22|100.00|91.0|105.9|108.1|5000|PASS|
|facets|21|100.00|104.6|120.5|125.7|5000|PASS|
|identifier|22|100.00|59.8|77.5|140.2|1|PASS|
|moderate|22|100.00|94.2|132.0|241.8|1000|PASS|
|pagination|21|100.00|175.9|240.9|271.2|5000|PASS|

HTTP aggregate p50/p95/p99 ms: 57.6/102.4/120.7.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.235|0.162|0.5|212.0|
|postgres|0.083|0.000|0.0|998.2|
|opensearch|0.082|0.000|0.0|1904.1|
|kafka|0.304|33.458|27.6|593.6|
|phase1-driver|0.036|0.526|5.0|75.1|

Host CPU busy 42.7%; CPU PSI some 9.873s; swap deltas {'pswpin': 1, 'pswpout': 0, 'pgmajfault': 1}; disk {'utilization_fraction': 0.02536641551361427, 'average_read_write_await_ms': 0.7051542895896914, 'completed_read_write_ios': 5898}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 215}; sampled maximum application DB connections: 3. Startup identities and actual pool observations remain in analysis.json.

## candidate-n5000-u5

5000 products/tenant; 5 users; 533/533 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|178|100.00|102.2|221.3|349.3|1000,5000,1|PASS|
|pilot-focused-20261015-khaneh|177|100.00|101.7|229.3|311.7|5000,1000,1|PASS|
|pilot-focused-20261015-pars|178|100.00|103.6|227.3|292.5|1,5000,1000|PASS|
|broad|108|100.00|94.8|156.4|225.6|5000|PASS|
|facets|106|100.00|115.9|186.1|227.3|5000|PASS|
|identifier|111|100.00|63.6|120.9|161.8|1|PASS|
|moderate|108|100.00|97.8|147.5|243.8|1000|PASS|
|pagination|100|100.00|178.9|265.7|349.3|5000|PASS|

HTTP aggregate p50/p95/p99 ms: 58.2/118.6/161.6.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.462|2.066|4.5|216.4|
|postgres|0.127|0.163|0.3|1016.3|
|opensearch|0.153|0.000|0.0|1901.3|
|kafka|0.315|32.833|28.7|591.7|
|phase1-driver|0.060|1.025|3.3|74.0|

Host CPU busy 53.1%; CPU PSI some 12.054s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 2}; disk {'utilization_fraction': 0.04426120169382985, 'average_read_write_await_ms': 0.7471872187218722, 'completed_read_write_ios': 8888}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 627, '10': 428}; sampled maximum application DB connections: 5. Startup identities and actual pool observations remain in analysis.json.

## candidate-native-restart

5000 products/tenant; 15 users; 302/302 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|103|100.00|220.3|886.8|1143.0|5000,1000,1|FAIL|
|pilot-focused-20261015-khaneh|100|100.00|202.3|780.9|899.7|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|99|100.00|182.1|795.6|1300.6|1,5000,1000|FAIL|
|broad|62|100.00|193.6|613.5|899.7|5000|FAIL|
|facets|62|100.00|192.7|676.4|1100.1|5000|FAIL|
|identifier|68|100.00|70.9|349.6|795.6|1|PASS|
|moderate|61|100.00|187.3|692.7|903.5|1000|FAIL|
|pagination|49|100.00|554.9|1179.4|1300.6|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 100.0/460.2/715.1.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.893|4.386|24.2|221.1|
|postgres|0.206|0.000|0.0|1010.3|
|opensearch|0.294|0.000|0.0|1897.5|
|kafka|0.406|7.817|36.4|564.8|
|phase1-driver|0.108|0.375|4.5|83.3|

Host CPU busy 63.8%; CPU PSI some 3.072s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 0}; disk {'utilization_fraction': 0.07892501388843731, 'average_read_write_await_ms': 0.7982601491300746, 'completed_read_write_ios': 2414}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## candidate-r1

5000 products/tenant; 15 users; 1429/1429 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|477|100.00|166.5|596.4|876.3|5000,1000,1|FAIL|
|pilot-focused-20261015-khaneh|477|100.00|160.2|553.2|865.7|1000,1,5000|FAIL|
|pilot-focused-20261015-pars|475|100.00|164.1|641.3|955.2|5000,1,1000|FAIL|
|broad|292|100.00|146.5|524.0|797.4|5000|FAIL|
|facets|278|100.00|173.3|688.7|876.3|5000|FAIL|
|identifier|307|100.00|93.5|331.4|494.1|1|PASS|
|moderate|296|100.00|144.9|404.6|608.7|1000|FAIL|
|pagination|256|100.00|276.3|852.0|1085.3|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 80.6/318.6/538.4.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.007|27.562|31.4|222.7|
|postgres|0.221|0.205|0.3|1021.4|
|opensearch|0.327|0.000|0.0|1896.7|
|kafka|0.346|33.683|31.8|586.6|
|phase1-driver|0.112|2.198|3.9|86.0|

Host CPU busy 61.8%; CPU PSI some 14.664s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 26}; disk {'utilization_fraction': 0.08289888424301614, 'average_read_write_await_ms': 0.8009255803538106, 'completed_read_write_ios': 13397}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 1265, '10': 1542}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## candidate-r2

5000 products/tenant; 15 users; 1426/1426 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|475|100.00|163.4|573.6|930.9|1,5000,1000|FAIL|
|pilot-focused-20261015-khaneh|478|100.00|169.7|527.4|1092.2|1,5000,1000|FAIL|
|pilot-focused-20261015-pars|473|100.00|158.8|535.3|896.2|1,5000,1000|FAIL|
|broad|291|100.00|142.5|489.9|963.0|5000|FAIL|
|facets|278|100.00|188.0|558.9|1092.2|5000|FAIL|
|identifier|305|100.00|95.8|420.8|649.4|1|FAIL|
|moderate|292|100.00|128.9|468.0|800.9|1000|FAIL|
|pagination|260|100.00|271.7|693.7|1153.0|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 80.0/321.3/598.5.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.986|21.299|26.8|213.8|
|postgres|0.218|0.137|0.4|1019.2|
|opensearch|0.319|0.000|0.0|1897.1|
|kafka|0.355|36.860|32.2|593.6|
|phase1-driver|0.113|2.399|3.7|86.1|

Host CPU busy 62.9%; CPU PSI some 14.697s; swap deltas {'pswpin': 4, 'pswpout': 0, 'pgmajfault': 5}; disk {'utilization_fraction': 0.08536996508508458, 'average_read_write_await_ms': 0.8084710595979109, 'completed_read_write_ios': 13977}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 1506, '9': 1301}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## control-n5000-u1

5000 products/tenant; 1 users; 107/107 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|36|100.00|100.3|231.3|528.7|1000,5000,1|PASS|
|pilot-focused-20261015-khaneh|35|100.00|96.4|207.1|220.8|5000,1,1000|PASS|
|pilot-focused-20261015-pars|36|100.00|92.5|244.3|281.0|1,5000,1000|PASS|
|broad|21|100.00|92.5|113.4|231.3|5000|PASS|
|facets|21|100.00|114.2|147.9|528.7|5000|PASS|
|identifier|22|100.00|65.5|81.5|105.3|1|PASS|
|moderate|22|100.00|90.9|118.2|147.7|1000|PASS|
|pagination|21|100.00|193.1|244.3|281.0|5000|PASS|

HTTP aggregate p50/p95/p99 ms: 63.1/102.5/188.5.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.232|0.082|0.3|212.6|
|postgres|0.083|0.045|0.4|989.4|
|opensearch|0.083|0.000|0.0|1903.6|
|kafka|0.316|33.212|28.7|588.4|
|phase1-driver|0.036|0.773|5.5|77.1|

Host CPU busy 43.5%; CPU PSI some 10.256s; swap deltas {'pswpin': 13, 'pswpout': 0, 'pgmajfault': 13}; disk {'utilization_fraction': 0.029347214430627593, 'average_read_write_await_ms': 0.9130502410950381, 'completed_read_write_ios': 6429}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 213}; sampled maximum application DB connections: 2. Startup identities and actual pool observations remain in analysis.json.

## control-r1

5000 products/tenant; 15 users; 1389/1389 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|463|100.00|168.0|606.8|863.4|1,1000,5000|FAIL|
|pilot-focused-20261015-khaneh|462|100.00|195.4|714.7|1011.4|1000,5000,1|FAIL|
|pilot-focused-20261015-pars|464|100.00|184.4|729.5|1118.1|1,1000,5000|FAIL|
|broad|281|100.00|168.8|663.3|912.6|5000|FAIL|
|facets|276|100.00|183.1|673.3|857.1|5000|FAIL|
|identifier|304|100.00|98.6|408.2|620.1|1|FAIL|
|moderate|283|100.00|165.1|681.5|885.8|1000|FAIL|
|pagination|245|100.00|312.4|936.7|1346.5|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 89.4/398.2/630.8.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.017|33.201|34.6|219.7|
|postgres|0.217|0.210|0.4|1017.6|
|opensearch|0.357|0.004|0.1|1905.7|
|kafka|0.352|35.142|31.5|588.9|
|phase1-driver|0.112|2.416|4.1|86.0|

Host CPU busy 62.7%; CPU PSI some 14.954s; swap deltas {'pswpin': 6, 'pswpout': 0, 'pgmajfault': 2}; disk {'utilization_fraction': 0.08169975310872368, 'average_read_write_await_ms': 0.7923634975181367, 'completed_read_write_ios': 13095}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 1216, '9': 1503}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## control-r2

5000 products/tenant; 15 users; 1429/1429 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|474|100.00|149.1|554.6|989.9|5000,1000,1|FAIL|
|pilot-focused-20261015-khaneh|477|100.00|155.8|627.2|971.9|5000,1000,1|FAIL|
|pilot-focused-20261015-pars|478|100.00|154.8|596.4|875.5|5000,1,1000|FAIL|
|broad|292|100.00|126.9|504.2|766.3|5000|FAIL|
|facets|290|100.00|152.2|474.5|803.5|5000|FAIL|
|identifier|309|100.00|84.6|358.3|541.5|1|PASS|
|moderate|292|100.00|128.3|528.0|948.1|1000|FAIL|
|pagination|246|100.00|332.2|854.7|1279.3|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 80.5/326.8/498.7.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.978|23.117|28.9|221.8|
|postgres|0.223|0.212|0.5|1023.8|
|opensearch|0.337|0.020|0.1|1902.8|
|kafka|0.351|36.290|31.7|592.5|
|phase1-driver|0.114|2.815|4.5|85.7|

Host CPU busy 60.7%; CPU PSI some 14.631s; swap deltas {'pswpin': 5, 'pswpout': 23352, 'pgmajfault': 4}; disk {'utilization_fraction': 0.08454528590187356, 'average_read_write_await_ms': 1.7934459416714115, 'completed_read_write_ios': 15807}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 1171, '9': 1624}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-candidate-detail

5000 products/tenant; 15 users; 308/308 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|101|100.00|200.2|602.4|1049.5|1,1000,5000|FAIL|
|pilot-focused-20261015-khaneh|102|100.00|183.2|634.9|1154.5|1,1000,5000|FAIL|
|pilot-focused-20261015-pars|105|100.00|205.3|752.2|1063.9|1,5000,1000|FAIL|
|broad|63|100.00|156.3|546.1|1154.5|5000|FAIL|
|facets|60|100.00|202.5|670.1|1063.9|5000|FAIL|
|identifier|68|100.00|99.3|586.6|752.2|1|FAIL|
|moderate|62|100.00|179.2|502.2|965.0|1000|FAIL|
|pagination|55|100.00|341.8|1064.5|1170.1|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 92.0/423.8/607.4.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.064|6.730|35.8|217.1|
|postgres|0.226|0.000|0.0|1021.4|
|opensearch|0.334|0.000|0.0|1920.1|
|kafka|0.327|6.966|30.7|577.1|
|phase1-driver|0.107|0.440|4.0|83.3|

Host CPU busy 62.1%; CPU PSI some 3.086s; swap deltas {'pswpin': 0, 'pswpout': 34537, 'pgmajfault': 0}; disk {'utilization_fraction': 0.09711021132670822, 'average_read_write_await_ms': 3.7092026293226636, 'completed_read_write_ios': 6998}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 306, '9': 297}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-candidate-n500-u1

500 products/tenant; 1 users; 107/107 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|36|100.00|89.7|221.5|1296.6|100,500,1|FAIL|
|pilot-focused-20261015-v48-khaneh|35|100.00|94.5|203.8|212.9|500,1,100|PASS|
|pilot-focused-20261015-v48-pars|36|100.00|94.9|176.7|1168.0|1,500,100|FAIL|
|broad|21|100.00|94.9|135.0|221.5|500|PASS|
|facets|21|100.00|102.1|129.0|1168.0|500|FAIL|
|identifier|22|100.00|61.1|75.6|96.8|1|PASS|
|moderate|22|100.00|84.9|96.8|1296.6|100|FAIL|
|pagination|21|100.00|166.6|203.8|212.9|500|PASS|

HTTP aggregate p50/p95/p99 ms: 59.0/96.7/199.1.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.233|0.062|0.7|213.6|
|postgres|0.080|0.044|0.1|1009.7|
|opensearch|0.083|0.000|0.0|1917.3|
|kafka|0.291|32.237|26.1|587.0|
|phase1-driver|0.036|1.018|8.3|60.4|

Host CPU busy 44.2%; CPU PSI some 10.052s; swap deltas {'pswpin': 1, 'pswpout': 0, 'pgmajfault': 1}; disk {'utilization_fraction': 0.04906366742194228, 'average_read_write_await_ms': 8.016753765754688, 'completed_read_write_ios': 6506}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 213}; sampled maximum application DB connections: 3. Startup identities and actual pool observations remain in analysis.json.

## final-candidate-n500-u1-r2

500 products/tenant; 1 users; 107/107 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|36|100.00|94.5|189.3|216.0|100,500,1|PASS|
|pilot-focused-20261015-v48-khaneh|35|100.00|95.2|218.1|1507.9|500,1,100|FAIL|
|pilot-focused-20261015-v48-pars|36|100.00|91.6|187.1|280.1|1,500,100|PASS|
|broad|21|100.00|90.1|111.2|186.0|500|PASS|
|facets|21|100.00|110.8|135.8|1507.9|500|FAIL|
|identifier|22|100.00|60.3|94.5|280.1|1|PASS|
|moderate|22|100.00|88.4|120.8|151.0|100|PASS|
|pagination|21|100.00|166.3|216.0|218.1|500|PASS|

HTTP aggregate p50/p95/p99 ms: 59.2/93.5/279.9.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.235|0.122|0.8|210.6|
|postgres|0.082|0.058|0.1|999.6|
|opensearch|0.081|0.000|0.0|1923.4|
|kafka|0.330|37.613|30.5|596.3|
|phase1-driver|0.036|0.810|7.0|60.0|

Host CPU busy 43.0%; CPU PSI some 10.263s; swap deltas {'pswpin': 3, 'pswpout': 0, 'pgmajfault': 3}; disk {'utilization_fraction': 0.033381069902128815, 'average_read_write_await_ms': 1.1118358256442888, 'completed_read_write_ios': 6286}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 213}; sampled maximum application DB connections: 2. Startup identities and actual pool observations remain in analysis.json.

## final-candidate-n500-u15

500 products/tenant; 15 users; 1435/1435 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|479|100.00|183.6|595.4|828.1|1,500,100|FAIL|
|pilot-focused-20261015-v48-khaneh|476|100.00|164.7|521.5|797.5|1,100,500|FAIL|
|pilot-focused-20261015-v48-pars|480|100.00|163.7|503.3|872.7|1,500,100|FAIL|
|broad|290|100.00|142.5|474.7|827.7|500|FAIL|
|facets|284|100.00|197.6|471.8|661.6|500|FAIL|
|identifier|310|100.00|98.2|316.3|422.9|1|PASS|
|moderate|290|100.00|143.4|495.8|696.7|100|FAIL|
|pagination|261|100.00|261.2|767.6|1054.9|500|FAIL|

HTTP aggregate p50/p95/p99 ms: 83.0/314.0/498.3.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.018|23.639|27.5|220.4|
|postgres|0.223|0.264|0.8|1018.7|
|opensearch|0.295|0.000|0.0|1917.5|
|kafka|0.355|35.255|32.6|593.8|
|phase1-driver|0.114|2.185|4.4|70.4|

Host CPU busy 61.2%; CPU PSI some 14.601s; swap deltas {'pswpin': 5, 'pswpout': 0, 'pgmajfault': 11}; disk {'utilization_fraction': 0.08618271524451629, 'average_read_write_await_ms': 0.8387073813082782, 'completed_read_write_ios': 14049}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'8': 1257, '9': 1564}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-candidate-n500-u5

500 products/tenant; 5 users; 529/529 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-v48-aria|177|100.00|106.4|214.7|339.5|500,100,1|PASS|
|pilot-focused-20261015-v48-khaneh|177|100.00|103.6|231.3|336.9|500,100,1|PASS|
|pilot-focused-20261015-v48-pars|175|100.00|110.5|248.9|317.3|1,500,100|PASS|
|broad|106|100.00|99.8|222.6|334.7|500|PASS|
|facets|105|100.00|117.1|232.3|304.1|500|PASS|
|identifier|111|100.00|63.3|98.7|142.2|1|PASS|
|moderate|106|100.00|99.4|212.1|333.6|100|PASS|
|pagination|101|100.00|169.0|248.9|336.9|500|PASS|

HTTP aggregate p50/p95/p99 ms: 58.4/125.0/237.0.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.440|1.781|3.2|214.4|
|postgres|0.125|0.000|0.0|1022.3|
|opensearch|0.145|0.000|0.0|1923.7|
|kafka|0.308|33.156|27.9|601.6|
|phase1-driver|0.058|0.917|3.8|64.3|

Host CPU busy 50.5%; CPU PSI some 10.749s; swap deltas {'pswpin': 1, 'pswpout': 0, 'pgmajfault': 4}; disk {'utilization_fraction': 0.04556967400497911, 'average_read_write_await_ms': 0.8370480964061, 'completed_read_write_ios': 9377}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 414, '10': 634}; sampled maximum application DB connections: 5. Startup identities and actual pool observations remain in analysis.json.

## final-candidate-n5000-u1

5000 products/tenant; 1 users; 107/107 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|36|100.00|96.0|230.7|707.4|1000,5000,1|PASS|
|pilot-focused-20261015-khaneh|35|100.00|95.7|444.2|649.6|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|36|100.00|98.9|250.2|288.4|1,5000,1000|PASS|
|broad|21|100.00|94.2|103.0|104.8|5000|PASS|
|facets|21|100.00|104.8|167.7|444.2|5000|PASS|
|identifier|22|100.00|59.4|71.7|288.4|1|PASS|
|moderate|22|100.00|92.2|113.9|218.6|1000|PASS|
|pagination|21|100.00|177.7|649.6|707.4|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 58.8/114.4/422.6.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.245|0.186|0.8|215.4|
|postgres|0.085|0.007|0.1|1003.0|
|opensearch|0.089|0.000|0.0|1922.0|
|kafka|0.300|31.895|26.6|586.2|
|phase1-driver|0.036|0.603|6.1|75.0|

Host CPU busy 46.0%; CPU PSI some 10.843s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 7}; disk {'utilization_fraction': 0.029255184161753215, 'average_read_write_await_ms': 0.8098228663446054, 'completed_read_write_ios': 6210}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 213}; sampled maximum application DB connections: 3. Startup identities and actual pool observations remain in analysis.json.

## final-candidate-n5000-u5

5000 products/tenant; 5 users; 533/533 correct; all original gates: PASS.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|178|100.00|102.4|209.7|251.5|1000,5000,1|PASS|
|pilot-focused-20261015-khaneh|177|100.00|105.0|209.8|342.3|5000,1000,1|PASS|
|pilot-focused-20261015-pars|178|100.00|101.5|208.6|274.9|1,5000,1000|PASS|
|broad|108|100.00|97.7|168.7|249.2|5000|PASS|
|facets|106|100.00|118.0|209.6|274.9|5000|PASS|
|identifier|111|100.00|61.7|116.4|193.7|1|PASS|
|moderate|108|100.00|92.8|163.1|200.8|1000|PASS|
|pagination|100|100.00|178.5|247.2|299.4|5000|PASS|

HTTP aggregate p50/p95/p99 ms: 59.2/111.9/189.2.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.468|1.521|3.8|208.7|
|postgres|0.128|0.000|0.0|1016.2|
|opensearch|0.152|0.000|0.0|1921.3|
|kafka|0.322|34.751|28.7|592.1|
|phase1-driver|0.060|1.210|3.4|80.1|

Host CPU busy 51.5%; CPU PSI some 12.265s; swap deltas {'pswpin': 3, 'pswpout': 0, 'pgmajfault': 6}; disk {'utilization_fraction': 0.04502240348893422, 'average_read_write_await_ms': 0.790465872156013, 'completed_read_write_ios': 9230}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 539, '10': 516}; sampled maximum application DB connections: 5. Startup identities and actual pool observations remain in analysis.json.

## final-candidate-native-restart

5000 products/tenant; 15 users; 323/323 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|108|100.00|147.1|502.1|837.4|5000,1,1000|FAIL|
|pilot-focused-20261015-khaneh|109|100.00|159.5|602.3|1197.8|1,5000,1000|FAIL|
|pilot-focused-20261015-pars|106|100.00|155.5|553.6|655.1|1,5000,1000|FAIL|
|broad|64|100.00|148.1|603.5|837.4|5000|FAIL|
|facets|64|100.00|166.4|531.3|1197.8|5000|FAIL|
|identifier|70|100.00|86.7|444.5|691.3|1|FAIL|
|moderate|65|100.00|129.2|485.3|552.0|1000|FAIL|
|pagination|60|100.00|258.1|615.2|1738.4|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 76.8/373.9/502.8.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.923|3.892|23.0|219.6|
|postgres|0.227|0.000|0.0|1012.5|
|opensearch|0.310|0.000|0.0|1921.4|
|kafka|0.312|7.587|28.3|575.1|
|phase1-driver|0.114|0.435|3.7|83.6|

Host CPU busy 59.7%; CPU PSI some 3.262s; swap deltas {'pswpin': 14, 'pswpout': 0, 'pgmajfault': 4}; disk {'utilization_fraction': 0.08499437355138488, 'average_read_write_await_ms': 0.9006723716381418, 'completed_read_write_ios': 3272}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-candidate-r1

5000 products/tenant; 15 users; 1423/1423 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|475|100.00|171.2|620.3|952.9|5000,1,1000|FAIL|
|pilot-focused-20261015-khaneh|475|100.00|170.5|702.9|1112.8|1000,5000,1|FAIL|
|pilot-focused-20261015-pars|473|100.00|164.9|628.4|909.0|5000,1,1000|FAIL|
|broad|291|100.00|140.9|603.2|849.4|5000|FAIL|
|facets|286|100.00|164.0|620.3|904.1|5000|FAIL|
|identifier|306|100.00|102.0|379.6|628.4|1|PASS|
|moderate|288|100.00|150.7|603.7|923.1|1000|FAIL|
|pagination|252|100.00|308.7|903.0|1212.5|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 83.6/335.6/613.7.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.003|26.343|29.6|220.4|
|postgres|0.219|0.042|0.2|1019.7|
|opensearch|0.315|0.000|0.0|1921.0|
|kafka|0.329|33.992|29.8|588.6|
|phase1-driver|0.114|2.505|4.5|86.2|

Host CPU busy 61.9%; CPU PSI some 14.293s; swap deltas {'pswpin': 7, 'pswpout': 0, 'pgmajfault': 3}; disk {'utilization_fraction': 0.08366649278681608, 'average_read_write_await_ms': 0.7997409512844499, 'completed_read_write_ios': 13897}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 1327, '9': 1465}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-candidate-r2

5000 products/tenant; 15 users; 1427/1427 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|476|100.00|167.5|642.6|863.7|5000,1000,1|FAIL|
|pilot-focused-20261015-khaneh|476|100.00|167.3|664.2|907.6|1,5000,1000|FAIL|
|pilot-focused-20261015-pars|475|100.00|167.3|642.2|1037.5|1,5000,1000|FAIL|
|broad|293|100.00|151.8|582.4|752.0|5000|FAIL|
|facets|282|100.00|174.8|684.4|863.7|5000|FAIL|
|identifier|307|100.00|93.1|459.6|602.9|1|FAIL|
|moderate|292|100.00|147.1|559.6|747.0|1000|FAIL|
|pagination|253|100.00|301.7|903.0|1213.1|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 84.1/378.0/578.4.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.001|26.752|29.7|215.3|
|postgres|0.222|0.198|1.0|1017.8|
|opensearch|0.322|0.000|0.0|1916.9|
|kafka|0.331|33.234|30.0|587.8|
|phase1-driver|0.115|2.291|4.5|90.7|

Host CPU busy 61.9%; CPU PSI some 14.661s; swap deltas {'pswpin': 1, 'pswpout': 0, 'pgmajfault': 5}; disk {'utilization_fraction': 0.08562827716505479, 'average_read_write_await_ms': 0.8022345573583831, 'completed_read_write_ios': 14052}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 1451, '10': 1349}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-control-r1

5000 products/tenant; 15 users; 1425/1425 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|477|100.00|174.0|642.2|1058.8|1000,1,5000|FAIL|
|pilot-focused-20261015-khaneh|475|100.00|169.5|576.8|987.8|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|473|100.00|170.5|597.2|895.0|1000,1,5000|FAIL|
|broad|289|100.00|169.4|501.0|907.3|5000|FAIL|
|facets|284|100.00|171.3|574.1|941.0|5000|FAIL|
|identifier|311|100.00|92.1|363.4|575.7|1|PASS|
|moderate|291|100.00|153.5|541.1|855.3|1000|FAIL|
|pagination|250|100.00|351.4|986.3|1273.9|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 86.9/339.4/586.4.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.021|26.843|30.5|219.7|
|postgres|0.219|0.034|0.4|1023.1|
|opensearch|0.337|0.000|0.0|1920.4|
|kafka|0.329|33.102|30.0|592.7|
|phase1-driver|0.113|2.401|4.5|85.6|

Host CPU busy 62.5%; CPU PSI some 14.935s; swap deltas {'pswpin': 1, 'pswpout': 0, 'pgmajfault': 39}; disk {'utilization_fraction': 0.08489627554973923, 'average_read_write_await_ms': 0.8364708389571641, 'completed_read_write_ios': 14077}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'10': 1259, '9': 1530}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-control-r2

5000 products/tenant; 15 users; 1321/1321 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|440|100.00|217.5|891.7|2133.7|5000,1000,1|FAIL|
|pilot-focused-20261015-khaneh|440|100.00|225.8|896.6|1705.2|1,1000,5000|FAIL|
|pilot-focused-20261015-pars|441|100.00|223.6|848.3|1965.8|5000,1000,1|FAIL|
|broad|286|100.00|143.3|583.9|819.2|5000|FAIL|
|facets|255|100.00|297.9|894.4|2271.4|5000|FAIL|
|identifier|295|100.00|104.9|538.1|1085.9|1|FAIL|
|moderate|275|100.00|194.7|679.9|1705.2|1000|FAIL|
|pagination|210|100.00|611.7|1211.9|3390.2|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 103.9/495.3/879.9.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|1.013|23.820|27.7|219.3|
|postgres|0.219|0.334|0.7|1019.1|
|opensearch|0.317|0.072|0.1|1917.0|
|kafka|0.342|32.221|30.3|583.1|
|phase1-driver|0.110|2.544|4.4|91.2|

Host CPU busy 64.9%; CPU PSI some 18.013s; swap deltas {'pswpin': 280, 'pswpout': 28342, 'pgmajfault': 263}; disk {'utilization_fraction': 0.0823838542247135, 'average_read_write_await_ms': 3.143949294302143, 'completed_read_write_ios': 15304}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {'9': 1856, '10': 701}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-native-candidate-r1

5000 products/tenant; 15 users; 1468/1468 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|488|100.00|142.7|485.0|858.2|5000,1,1000|FAIL|
|pilot-focused-20261015-khaneh|492|100.00|147.2|470.7|866.3|1,1000,5000|FAIL|
|pilot-focused-20261015-pars|488|100.00|154.6|508.8|818.9|1,5000,1000|FAIL|
|broad|295|100.00|132.5|470.7|727.5|5000|FAIL|
|facets|291|100.00|161.2|462.5|739.6|5000|FAIL|
|identifier|312|100.00|85.5|371.5|661.0|1|PASS|
|moderate|301|100.00|123.0|373.0|695.2|1000|PASS|
|pagination|269|100.00|249.2|671.9|1096.0|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 75.6/267.4/541.1.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.958|18.857|25.0|213.4|
|postgres|0.224|0.095|0.3|1008.9|
|opensearch|0.330|0.196|0.4|1926.1|
|kafka|0.327|32.552|29.6|596.9|
|phase1-driver|0.116|2.471|5.1|85.9|

Host CPU busy 59.5%; CPU PSI some 13.846s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 5}; disk {'utilization_fraction': 0.08439044862579487, 'average_read_write_await_ms': 0.8237405106970325, 'completed_read_write_ios': 14490}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-native-candidate-r2

5000 products/tenant; 15 users; 1454/1454 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|484|100.00|156.9|527.8|846.9|5000,1,1000|FAIL|
|pilot-focused-20261015-khaneh|485|100.00|148.8|529.5|782.3|1000,5000,1|FAIL|
|pilot-focused-20261015-pars|485|100.00|153.1|559.9|867.1|1000,5000,1|FAIL|
|broad|296|100.00|131.0|491.5|827.1|5000|FAIL|
|facets|286|100.00|168.1|552.4|846.9|5000|FAIL|
|identifier|309|100.00|86.8|372.3|552.5|1|PASS|
|moderate|302|100.00|127.4|381.4|636.0|1000|PASS|
|pagination|261|100.00|267.4|720.5|1368.8|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 77.6/297.3/543.4.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.954|21.928|26.1|216.2|
|postgres|0.222|0.193|0.4|1010.1|
|opensearch|0.316|0.000|0.0|1920.7|
|kafka|0.344|35.949|30.8|593.4|
|phase1-driver|0.113|2.130|4.5|85.7|

Host CPU busy 62.9%; CPU PSI some 14.395s; swap deltas {'pswpin': 18, 'pswpout': 0, 'pgmajfault': 13}; disk {'utilization_fraction': 0.08480382494823707, 'average_read_write_await_ms': 0.843916083916084, 'completed_read_write_ios': 14300}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-native-control-r1

5000 products/tenant; 15 users; 1439/1439 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|480|100.00|158.1|616.5|1000.4|1,5000,1000|FAIL|
|pilot-focused-20261015-khaneh|479|100.00|162.1|614.2|942.1|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|480|100.00|166.4|679.9|951.5|1000,5000,1|FAIL|
|broad|299|100.00|128.1|501.0|806.2|5000|FAIL|
|facets|280|100.00|193.0|644.8|1000.5|5000|FAIL|
|identifier|308|100.00|99.4|411.1|777.7|1|FAIL|
|moderate|293|100.00|140.1|561.7|861.0|1000|FAIL|
|pagination|259|100.00|255.1|902.6|1114.3|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 81.5/330.2/598.6.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.972|23.882|26.7|220.9|
|postgres|0.218|0.183|0.3|1020.6|
|opensearch|0.336|0.020|0.2|1920.2|
|kafka|0.329|33.465|30.1|592.8|
|phase1-driver|0.115|2.080|4.2|85.7|

Host CPU busy 60.2%; CPU PSI some 14.585s; swap deltas {'pswpin': 0, 'pswpout': 0, 'pgmajfault': 4}; disk {'utilization_fraction': 0.08612382930043698, 'average_read_write_await_ms': 0.8667583361980062, 'completed_read_write_ios': 14545}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

## final-native-control-r2

5000 products/tenant; 15 users; 1433/1433 correct; all original gates: FAIL.

|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|
|---|---:|---:|---:|---:|---:|---|---|
|pilot-focused-20261015-aria|478|100.00|166.7|524.9|804.5|1000,5000,1|FAIL|
|pilot-focused-20261015-khaneh|478|100.00|160.8|590.1|967.2|5000,1,1000|FAIL|
|pilot-focused-20261015-pars|477|100.00|164.2|509.2|870.9|5000,1,1000|FAIL|
|broad|289|100.00|149.3|574.0|857.1|5000|FAIL|
|facets|286|100.00|162.1|464.4|657.3|5000|FAIL|
|identifier|305|100.00|101.0|379.2|513.3|1|PASS|
|moderate|295|100.00|135.5|423.8|576.6|1000|FAIL|
|pagination|258|100.00|306.6|814.4|1011.3|5000|FAIL|

HTTP aggregate p50/p95/p99 ms: 85.0/315.8/502.1.

|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|
|---|---:|---:|---:|---:|
|api|0.968|20.194|27.4|217.4|
|postgres|0.219|0.204|0.5|1017.2|
|opensearch|0.334|0.000|0.0|1919.9|
|kafka|0.327|33.826|29.3|580.6|
|phase1-driver|0.115|2.495|4.7|92.4|

Host CPU busy 59.8%; CPU PSI some 14.144s; swap deltas {'pswpin': 5, 'pswpout': 0, 'pgmajfault': 6}; disk {'utilization_fraction': 0.08404964274518115, 'average_read_write_await_ms': 0.8174192136552629, 'completed_read_write_ios': 13709}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.

Worker HTTP distribution: {}; sampled maximum application DB connections: 6. Startup identities and actual pool observations remain in analysis.json.

