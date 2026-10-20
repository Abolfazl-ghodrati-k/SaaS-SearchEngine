# Phase 3.5 measured workloads

Complete operation includes public cursor release; frozen aggregate, tenant and case gates retained.

|Run|Catalog/tenant|Users|Correct/attempts|Ops/s|p50|p95|p99 ms|All gates|
|---|---:|---:|---:|---:|---:|---:|---:|---|
|baseline-detail-r2|5000|15|311/311|9.93|188.2|647.7|833.0|FAIL|
|candidate-detail|5000|15|318/318|10.25|185.7|700.3|876.7|FAIL|
|candidate-n500-u1|500|1|105/105|0.87|94.1|202.0|893.0|FAIL|
|candidate-n500-u1-r2|500|1|109/109|0.90|96.4|177.8|204.0|PASS|
|candidate-n500-u15|500|15|1395/1395|11.53|171.7|669.5|1463.0|FAIL|
|candidate-n500-u5|500|5|537/537|4.43|99.4|196.9|308.9|PASS|
|candidate-n5000-u1|5000|1|100/100|0.83|99.2|204.9|2255.9|FAIL|
|candidate-n5000-u1-r2|5000|1|108/108|0.90|95.9|195.1|241.8|PASS|
|candidate-n5000-u5|5000|5|533/533|4.41|102.6|222.0|292.5|PASS|
|candidate-native-restart|5000|15|302/302|9.67|200.5|835.4|1155.9|FAIL|
|candidate-r1|5000|15|1429/1429|11.79|162.9|596.4|876.3|FAIL|
|candidate-r2|5000|15|1426/1426|11.79|164.2|541.5|930.9|FAIL|
|control-n5000-u1|5000|1|107/107|0.89|97.6|217.6|281.0|PASS|
|control-r1|5000|15|1389/1389|11.47|183.4|705.1|1011.4|FAIL|
|control-r2|5000|15|1429/1429|11.80|153.0|589.5|971.9|FAIL|
