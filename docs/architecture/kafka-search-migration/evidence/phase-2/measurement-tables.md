# Generated Phase 2 results

## Complete logical operations

|Run|Users|Correct/attempted|Ops/s|p50 ms|p95 ms|p99 ms|Frozen gates|
|---|---:|---:|---:|---:|---:|---:|---|
|baseline-full-u15|15|266/266|8.49|507.6|1,161.0|1,302.0|FAIL|
|baseline-u1|1|24/24|0.79|167.6|648.0|661.1|FAIL|
|baseline-u15|15|249/249|3.87|2,184.3|5,754.8|8,314.6|FAIL|
|baseline-u5|5|95/95|3.05|318.0|1,683.2|2,500.6|FAIL|
|baseline2-u1|1|27/27|0.87|109.0|238.2|250.3|PASS|
|baseline2-u15|15|460/460|7.50|702.8|2,108.8|2,904.3|FAIL|
|baseline2-u15-r2|15|531/531|8.67|536.9|1,410.6|1,779.1|FAIL|
|baseline2-u5|5|125/125|4.02|138.2|309.2|393.0|PASS|
|control-u15|—|no load|—|—|—|—|failed|
|control-u15-r1|—|no load|—|—|—|—|failed|
|control-u15-r2|15|261/261|4.21|2,052.8|4,480.3|5,868.9|FAIL|
|optimized-capture-off-u15|15|599/599|9.80|380.6|998.8|1,296.8|FAIL|
|optimized-capture-off-u15-r2|15|625/625|10.24|305.2|838.7|1,030.4|FAIL|
|optimized-capture-off-u15-r3|15|558/558|9.17|482.8|1,205.1|1,634.9|FAIL|
|optimized-capture-on-u15|15|570/570|9.35|436.4|1,140.1|1,488.4|FAIL|
|optimized-capture-on-u15-r2|15|594/594|9.67|382.9|1,110.1|1,371.2|FAIL|
|optimized-capture-on-u15-r3|15|588/588|9.56|378.0|1,065.3|1,260.1|FAIL|
|optimized-full-u15|15|267/267|8.50|433.4|1,109.7|1,365.0|FAIL|
|optimized-u1|1|27/27|0.88|105.0|214.5|222.6|PASS|
|optimized-u15|15|629/629|10.33|269.9|809.7|1,112.4|FAIL|
|optimized-u15-r2|15|624/624|10.20|327.5|901.5|1,188.1|FAIL|
|optimized-u5|5|128/128|4.15|100.9|246.4|428.0|PASS|

## Search HTTP aggregate stages

Light waiting-checkout includes pre-ping/readiness; it is not pure queue time. Detailed runs are separate attribution samples.

|Run|SQL p50/p95|Hold p50/p95|Waiting checkout p50/p95|Adapter p50/p95|API CPU cores|API throttled s|API peak MiB|Host CPU PSI some s|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|baseline-full-u15|172.5/343.0|212.5/403.3|0.0/232.2|59.4/167.2|1.0|2.4|106.9|3.1|
|baseline-u1|43.8/125.3|81.0/162.0|0.0/0.0|32.0/116.1|0.3|0.0|96.3|7.8|
|baseline-u15|572.1/1,379.6|698.7/1,663.7|362.6/2,037.7|160.0/710.9|1.0|6.9|105.3|24.3|
|baseline-u5|91.9/581.7|149.5/824.5|0.0/0.0|59.2/233.5|0.8|1.6|99.3|9.2|
|baseline2-u1|25.8/40.7|50.4/75.8|0.0/0.0|24.0/44.4|0.2|0.0|97.8|2.1|
|baseline2-u15|226.8/540.1|277.7/650.1|54.7/581.3|76.5/280.7|1.0|4.6|106.6|11.7|
|baseline2-u15-r2|171.3/403.6|208.6/466.4|11.3/391.3|53.9/161.4|1.0|4.5|106.4|8.3|
|baseline2-u5|33.9/92.1|60.2/123.0|0.0/0.0|26.4/54.7|0.5|0.2|87.7|2.7|
|control-u15-r2|468.7/931.7|592.3/1,145.1|290.0/911.9|272.8/1,051.6|1.1|7.3|107.1|23.5|
|optimized-capture-off-u15|—|—|—|—|0.9|3.8|104.7|7.2|
|optimized-capture-off-u15-r2|—|—|—|—|0.9|3.0|102.1|7.1|
|optimized-capture-off-u15-r3|—|—|—|—|0.9|4.7|103.8|7.9|
|optimized-capture-on-u15|—|—|—|—|0.9|3.8|104.3|7.4|
|optimized-capture-on-u15-r2|—|—|—|—|0.9|4.1|101.4|7.4|
|optimized-capture-on-u15-r3|—|—|—|—|0.9|3.0|107.1|7.2|
|optimized-full-u15|88.1/229.5|128.7/292.3|0.0/188.9|67.0/237.1|0.9|1.1|104.9|3.2|
|optimized-u1|17.4/55.9|39.7/81.1|0.0/0.0|22.5/43.7|0.2|0.0|99.6|2.1|
|optimized-u15|52.7/175.9|81.4/228.3|0.0/64.3|48.1/181.5|0.9|3.0|107.2|5.6|
|optimized-u15-r2|70.3/192.6|102.4/247.2|0.0/103.1|53.0/180.4|0.9|3.2|103.8|7.0|
|optimized-u5|15.4/37.4|32.7/59.4|0.0/0.0|24.0/56.6|0.4|0.2|102.1|2.0|

## Host resource validity

|Run|CPU busy %|CPU PSI some s|Memory PSI full s|I/O PSI full s|Swap-in/out pages|
|---|---:|---:|---:|---:|---:|
|baseline-full-u15|62.5|3.1|0.0|0.1|0/0|
|baseline-u1|69.5|7.8|0.0|0.0|217/1083|
|baseline-u15|85.4|24.3|1.0|0.2|4764/11455|
|baseline-u5|81.2|9.2|0.0|0.1|44/0|
|baseline2-u1|41.2|2.1|0.0|0.1|48/0|
|baseline2-u15|70.5|11.7|0.2|0.3|498/24178|
|baseline2-u15-r2|65.2|8.3|0.0|0.2|9/0|
|baseline2-u5|49.5|2.7|0.0|0.1|4/0|
|control-u15-r2|86.9|23.5|0.0|0.1|59/0|
|optimized-capture-off-u15|62.1|7.2|0.0|0.3|7/0|
|optimized-capture-off-u15-r2|65.1|7.1|0.0|0.3|0/0|
|optimized-capture-off-u15-r3|60.8|7.9|0.0|0.2|1/0|
|optimized-capture-on-u15|61.9|7.4|0.0|0.3|2/0|
|optimized-capture-on-u15-r2|61.5|7.4|0.0|0.3|2/0|
|optimized-capture-on-u15-r3|59.2|7.2|0.0|0.3|4/0|
|optimized-full-u15|67.5|3.2|0.0|0.1|0/0|
|optimized-u1|42.3|2.1|0.0|0.1|126/0|
|optimized-u15|57.4|5.6|0.1|0.3|568/32947|
|optimized-u15-r2|59.0|7.0|0.0|0.3|5/0|
|optimized-u5|45.9|2.0|0.0|0.1|12/0|

## Fifteen-user primary per-query comparison

|Query|Baseline n|Baseline p95/p99 ms|Optimized n|Optimized p95/p99 ms|
|---|---:|---:|---:|---:|
|identifier|110|1,384.6/1,789.6|140|474.3/741.6|
|moderate|94|2,011.9/2,881.6|128|722.8/1,044.2|
|broad|93|1,957.8/2,969.9|130|764.7/1,034.3|
|facets|93|2,235.9/2,521.8|124|774.2/825.1|
|pagination|70|2,904.3/3,528.8|107|1,112.4/1,341.5|

## Fifteen-user primary per-tenant comparison

|Tenant|Baseline n|Baseline p95/p99 ms|Optimized n|Optimized p95/p99 ms|
|---|---:|---:|---:|---:|
|pilot-focused-20261015-pars|154|1,933.7/2,521.8|211|842.2/1,066.5|
|pilot-focused-20261015-aria|153|2,359.4/2,949.8|210|775.0/1,112.4|
|pilot-focused-20261015-khaneh|153|2,160.6/2,793.6|208|825.1/1,052.8|

## Fifteen-user repeat per-query comparison

|Query|Baseline n|Baseline p95/p99 ms|Optimized n|Optimized p95/p99 ms|
|---|---:|---:|---:|---:|
|identifier|122|920.8/1,299.3|140|516.5/994.6|
|moderate|107|1,275.3/1,499.7|127|684.7/943.8|
|broad|110|1,353.6/1,518.4|129|698.2/948.4|
|facets|105|1,439.8/1,576.1|124|882.0/925.2|
|pagination|87|2,117.5/2,313.0|104|1,203.0/1,259.5|

## Fifteen-user repeat per-tenant comparison

|Tenant|Baseline n|Baseline p95/p99 ms|Optimized n|Optimized p95/p99 ms|
|---|---:|---:|---:|---:|
|pilot-focused-20261015-pars|176|1,335.5/2,117.5|207|901.5/1,136.5|
|pilot-focused-20261015-aria|177|1,374.0/1,518.4|209|913.0/1,204.6|
|pilot-focused-20261015-khaneh|178|1,576.1/2,242.2|208|871.4/1,180.0|
