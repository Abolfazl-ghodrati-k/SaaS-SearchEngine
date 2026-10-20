# Phase 3.5 measured workloads

Complete operation includes public cursor release; frozen aggregate, tenant and case gates retained.

|Run|Catalog/tenant|Users|Correct/attempts|Ops/s|p50|p95|p99 ms|All gates|
|---|---:|---:|---:|---:|---:|---:|---:|---|
|native-n500-u1|500|1|53/53|0.88|106.5|233.4|338.7|PASS|
|native-n500-u15|500|15|647/647|10.57|266.6|769.1|1036.1|FAIL|
|native-n500-u5|500|5|255/255|4.18|124.8|306.2|471.0|FAIL|
|native-n5000-u15|5000|15|1368/1368|11.30|197.7|842.2|1312.7|FAIL|
|wal-detail-n5000-u1|5000|1|26/26|0.86|110.0|241.4|303.2|PASS|
