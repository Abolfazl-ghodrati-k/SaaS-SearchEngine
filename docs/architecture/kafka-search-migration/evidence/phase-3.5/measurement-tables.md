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
|final-candidate-detail|5000|15|308/308|9.94|192.5|634.9|1064.5|FAIL|
|final-candidate-n500-u1|500|1|107/107|0.88|93.8|203.6|1168.0|FAIL|
|final-candidate-n500-u1-r2|500|1|107/107|0.89|95.2|187.1|280.1|FAIL|
|final-candidate-n500-u15|500|15|1435/1435|11.85|169.4|543.2|812.9|FAIL|
|final-candidate-n500-u5|500|5|529/529|4.38|109.0|222.6|334.7|PASS|
|final-candidate-n5000-u1|5000|1|107/107|0.89|97.5|244.2|649.6|FAIL|
|final-candidate-n5000-u5|5000|5|533/533|4.40|102.4|209.6|274.9|PASS|
|final-candidate-native-restart|5000|15|323/323|10.40|155.5|552.0|837.4|FAIL|
|final-candidate-r1|5000|15|1423/1423|11.75|167.4|644.2|932.5|FAIL|
|final-candidate-r2|5000|15|1427/1427|11.76|167.5|644.0|903.0|FAIL|
|final-control-r1|5000|15|1425/1425|11.72|171.0|604.4|987.8|FAIL|
|final-control-r2|5000|15|1321/1321|10.84|220.5|882.9|2007.8|FAIL|
|final-native-candidate-r1|5000|15|1468/1468|12.13|147.2|486.2|818.9|FAIL|
|final-native-candidate-r2|5000|15|1454/1454|11.99|153.6|532.7|827.6|FAIL|
|final-native-control-r1|5000|15|1439/1439|11.88|161.7|633.7|954.6|FAIL|
|final-native-control-r2|5000|15|1433/1433|11.85|163.8|540.0|882.0|FAIL|
