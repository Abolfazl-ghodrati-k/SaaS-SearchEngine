# Phase 3.7 complete-operation cohorts and resources

Native rows are capture-off production entrypoint. WAL-detail is a separate diagnostic.

## native-n500-u1

|Scope|n|p50 ms|p95 ms|p99 ms|Success|Gate|
|---|---:|---:|---:|---:|---:|---|
|tenant/pilot-focused-20261015-v48-aria|18|101.1|233.4|233.4|1.000|PASS|
|tenant/pilot-focused-20261015-v48-khaneh|17|105.2|190.3|190.3|1.000|PASS|
|tenant/pilot-focused-20261015-v48-pars|18|106.5|338.7|338.7|1.000|PASS|
|query/broad|11|102.3|190.3|190.3|1.000|PASS|
|query/facets|10|115.6|140.1|140.1|1.000|PASS|
|query/identifier|11|66.0|338.7|338.7|1.000|PASS|
|query/moderate|11|101.0|164.2|164.2|1.000|PASS|
|query/pagination|10|161.5|261.2|261.2|1.000|PASS|
|pilot-focused-20261015-v48-aria/broad|4|83.3|107.8|107.8|1.000|PASS|
|pilot-focused-20261015-v48-aria/facets|3|131.3|139.7|139.7|1.000|PASS|
|pilot-focused-20261015-v48-aria/identifier|3|63.8|66.0|66.0|1.000|PASS|
|pilot-focused-20261015-v48-aria/moderate|4|83.1|164.2|164.2|1.000|PASS|
|pilot-focused-20261015-v48-aria/pagination|4|174.9|233.4|233.4|1.000|PASS|
|pilot-focused-20261015-v48-khaneh/broad|4|102.3|190.3|190.3|1.000|PASS|
|pilot-focused-20261015-v48-khaneh/facets|3|114.5|125.0|125.0|1.000|PASS|
|pilot-focused-20261015-v48-khaneh/identifier|4|68.4|79.1|79.1|1.000|PASS|
|pilot-focused-20261015-v48-khaneh/moderate|3|105.2|123.2|123.2|1.000|PASS|
|pilot-focused-20261015-v48-khaneh/pagination|3|154.6|158.4|158.4|1.000|PASS|
|pilot-focused-20261015-v48-pars/broad|3|121.1|142.6|142.6|1.000|PASS|
|pilot-focused-20261015-v48-pars/facets|4|96.9|140.1|140.1|1.000|PASS|
|pilot-focused-20261015-v48-pars/identifier|4|63.9|338.7|338.7|1.000|PASS|
|pilot-focused-20261015-v48-pars/moderate|4|98.4|135.6|135.6|1.000|PASS|
|pilot-focused-20261015-v48-pars/pagination|3|179.5|261.2|261.2|1.000|PASS|

|Service|CPU cores|Throttled s|Sampled peak MiB|
|---|---:|---:|---:|
|api|0.235|0.009|208.1|
|postgres|0.098|0.081|995.9|
|opensearch|0.090|0.000|2111.7|
|kafka|0.320|15.966|603.8|
|phase1-driver|0.041|0.795|53.5|

Host observations: `{"cpu_busy_fraction": 0.6114852455001837, "cpu_iowait_fraction": 0.001787682135423044, "cpu_pressure_full_seconds": 0.0, "cpu_pressure_some_seconds": 8.166141, "cpu_steal_fraction": 0.0, "io_pressure_full_seconds": 0.100694, "io_pressure_some_seconds": 0.178672, "memory_pressure_full_seconds": 0.0, "memory_pressure_some_seconds": 0.0, "sda": {"average_read_write_await_ms": 0.6539289558665231, "completed_read_write_ios": 3716, "utilization_fraction": 0.025857320192067212}, "seconds": 56.115637244, "vmstat_delta": {"pgmajfault": 4, "pswpin": 2, "pswpout": 0}}`

## native-n500-u15

|Scope|n|p50 ms|p95 ms|p99 ms|Success|Gate|
|---|---:|---:|---:|---:|---:|---|
|tenant/pilot-focused-20261015-v48-aria|216|254.2|794.0|1036.1|1.000|FAIL|
|tenant/pilot-focused-20261015-v48-khaneh|216|269.4|767.8|1097.5|1.000|FAIL|
|tenant/pilot-focused-20261015-v48-pars|215|272.2|769.1|962.0|1.000|FAIL|
|query/broad|132|227.2|767.8|975.9|1.000|FAIL|
|query/facets|122|357.3|850.4|1036.1|1.000|FAIL|
|query/identifier|143|153.6|565.5|701.9|1.000|FAIL|
|query/moderate|133|213.2|676.5|741.7|1.000|FAIL|
|query/pagination|117|430.9|868.7|1120.8|1.000|FAIL|
|pilot-focused-20261015-v48-aria/broad|44|228.1|612.4|1089.7|1.000|FAIL|
|pilot-focused-20261015-v48-aria/facets|41|276.8|843.6|1036.1|1.000|FAIL|
|pilot-focused-20261015-v48-aria/identifier|48|127.0|610.7|726.8|1.000|FAIL|
|pilot-focused-20261015-v48-aria/moderate|44|204.8|632.0|741.7|1.000|FAIL|
|pilot-focused-20261015-v48-aria/pagination|39|501.5|819.0|1179.6|1.000|FAIL|
|pilot-focused-20261015-v48-khaneh/broad|44|217.9|767.8|975.9|1.000|FAIL|
|pilot-focused-20261015-v48-khaneh/facets|41|357.3|832.7|928.9|1.000|FAIL|
|pilot-focused-20261015-v48-khaneh/identifier|47|133.9|501.0|603.5|1.000|FAIL|
|pilot-focused-20261015-v48-khaneh/moderate|44|252.6|682.2|888.3|1.000|FAIL|
|pilot-focused-20261015-v48-khaneh/pagination|40|406.9|1097.5|1120.8|1.000|FAIL|
|pilot-focused-20261015-v48-pars/broad|44|225.7|765.9|793.5|1.000|FAIL|
|pilot-focused-20261015-v48-pars/facets|40|391.3|929.1|1277.8|1.000|FAIL|
|pilot-focused-20261015-v48-pars/identifier|48|179.2|565.5|701.9|1.000|FAIL|
|pilot-focused-20261015-v48-pars/moderate|45|206.7|657.5|732.5|1.000|FAIL|
|pilot-focused-20261015-v48-pars/pagination|38|411.6|861.3|962.0|1.000|FAIL|

|Service|CPU cores|Throttled s|Sampled peak MiB|
|---|---:|---:|---:|
|api|1.049|13.192|220.2|
|postgres|0.245|0.167|1017.2|
|opensearch|0.325|0.000|2107.4|
|kafka|0.410|19.278|598.4|
|phase1-driver|0.118|1.386|68.8|

Host observations: `{"cpu_busy_fraction": 0.7586976789832671, "cpu_iowait_fraction": 0.0038765395750527502, "cpu_pressure_full_seconds": 0.0, "cpu_pressure_some_seconds": 11.050875, "cpu_steal_fraction": 0.0, "io_pressure_full_seconds": 0.223913, "io_pressure_some_seconds": 0.51647, "memory_pressure_full_seconds": 5e-05, "memory_pressure_some_seconds": 5e-05, "sda": {"average_read_write_await_ms": 0.821998612074948, "completed_read_write_ios": 5764, "utilization_fraction": 0.07730909834131311}, "seconds": 55.051735065, "vmstat_delta": {"pgmajfault": 1, "pswpin": 4, "pswpout": 0}}`

## native-n500-u5

|Scope|n|p50 ms|p95 ms|p99 ms|Success|Gate|
|---|---:|---:|---:|---:|---:|---|
|tenant/pilot-focused-20261015-v48-aria|86|120.0|306.2|539.9|1.000|PASS|
|tenant/pilot-focused-20261015-v48-khaneh|85|124.8|289.8|471.0|1.000|PASS|
|tenant/pilot-focused-20261015-v48-pars|84|127.5|306.6|482.1|1.000|PASS|
|query/broad|52|120.0|232.2|359.6|1.000|PASS|
|query/facets|50|139.2|306.6|482.1|1.000|PASS|
|query/identifier|54|73.5|152.0|347.3|1.000|PASS|
|query/moderate|52|112.8|205.5|448.2|1.000|PASS|
|query/pagination|47|226.6|404.8|539.9|1.000|FAIL|
|pilot-focused-20261015-v48-aria/broad|17|115.9|232.2|232.2|1.000|PASS|
|pilot-focused-20261015-v48-aria/facets|17|138.3|260.5|260.5|1.000|PASS|
|pilot-focused-20261015-v48-aria/identifier|18|81.8|152.0|152.0|1.000|PASS|
|pilot-focused-20261015-v48-aria/moderate|18|112.6|448.2|448.2|1.000|FAIL|
|pilot-focused-20261015-v48-aria/pagination|16|196.6|539.9|539.9|1.000|FAIL|
|pilot-focused-20261015-v48-khaneh/broad|18|112.6|359.6|359.6|1.000|PASS|
|pilot-focused-20261015-v48-khaneh/facets|16|120.8|328.8|328.8|1.000|PASS|
|pilot-focused-20261015-v48-khaneh/identifier|18|70.0|205.6|205.6|1.000|PASS|
|pilot-focused-20261015-v48-khaneh/moderate|17|115.0|201.2|201.2|1.000|PASS|
|pilot-focused-20261015-v48-khaneh/pagination|16|230.8|471.0|471.0|1.000|FAIL|
|pilot-focused-20261015-v48-pars/broad|17|137.7|223.0|223.0|1.000|PASS|
|pilot-focused-20261015-v48-pars/facets|17|159.9|482.1|482.1|1.000|FAIL|
|pilot-focused-20261015-v48-pars/identifier|18|73.5|347.3|347.3|1.000|PASS|
|pilot-focused-20261015-v48-pars/moderate|17|107.9|205.5|205.5|1.000|PASS|
|pilot-focused-20261015-v48-pars/pagination|15|226.3|404.8|404.8|1.000|FAIL|

|Service|CPU cores|Throttled s|Sampled peak MiB|
|---|---:|---:|---:|
|api|0.501|1.207|212.8|
|postgres|0.148|0.141|1014.6|
|opensearch|0.163|0.000|2107.4|
|kafka|0.388|19.519|604.0|
|phase1-driver|0.066|0.790|58.2|

Host observations: `{"cpu_busy_fraction": 0.6573532328441094, "cpu_iowait_fraction": 0.002851051170170567, "cpu_pressure_full_seconds": 0.0, "cpu_pressure_some_seconds": 9.195442, "cpu_steal_fraction": 0.0, "io_pressure_full_seconds": 0.159198, "io_pressure_some_seconds": 0.297131, "memory_pressure_full_seconds": 0.0, "memory_pressure_some_seconds": 0.0, "sda": {"average_read_write_await_ms": 0.7868629054238212, "completed_read_write_ios": 3669, "utilization_fraction": 0.04418912785157934}, "seconds": 55.28509203, "vmstat_delta": {"pgmajfault": 7, "pswpin": 0, "pswpout": 0}}`

## native-n5000-u15

|Scope|n|p50 ms|p95 ms|p99 ms|Success|Gate|
|---|---:|---:|---:|---:|---:|---|
|tenant/pilot-focused-20261015-aria|456|196.9|880.6|1265.3|1.000|FAIL|
|tenant/pilot-focused-20261015-khaneh|457|193.6|864.0|1316.5|1.000|FAIL|
|tenant/pilot-focused-20261015-pars|455|199.8|742.8|1325.5|1.000|FAIL|
|query/broad|280|164.4|683.8|1316.5|1.000|FAIL|
|query/facets|269|223.3|780.3|1311.1|1.000|FAIL|
|query/identifier|298|117.4|499.5|827.4|1.000|FAIL|
|query/moderate|279|174.4|843.6|1222.4|1.000|FAIL|
|query/pagination|242|348.6|1209.0|1574.9|1.000|FAIL|
|pilot-focused-20261015-aria/broad|93|135.4|880.6|1350.9|1.000|FAIL|
|pilot-focused-20261015-aria/facets|90|224.6|728.7|1311.1|1.000|FAIL|
|pilot-focused-20261015-aria/identifier|100|113.8|481.0|738.1|1.000|FAIL|
|pilot-focused-20261015-aria/moderate|92|176.3|940.7|1523.7|1.000|FAIL|
|pilot-focused-20261015-aria/pagination|81|357.6|1056.6|1265.3|1.000|FAIL|
|pilot-focused-20261015-khaneh/broad|94|178.9|714.8|1316.5|1.000|FAIL|
|pilot-focused-20261015-khaneh/facets|90|213.8|756.3|1093.8|1.000|FAIL|
|pilot-focused-20261015-khaneh/identifier|99|120.7|533.7|1244.9|1.000|FAIL|
|pilot-focused-20261015-khaneh/moderate|93|154.3|864.0|1176.0|1.000|FAIL|
|pilot-focused-20261015-khaneh/pagination|81|317.1|1255.1|1868.7|1.000|FAIL|
|pilot-focused-20261015-pars/broad|93|170.2|588.3|1325.5|1.000|FAIL|
|pilot-focused-20261015-pars/facets|89|220.1|842.2|1370.1|1.000|FAIL|
|pilot-focused-20261015-pars/identifier|99|114.5|447.0|923.0|1.000|FAIL|
|pilot-focused-20261015-pars/moderate|94|190.5|645.4|862.9|1.000|FAIL|
|pilot-focused-20261015-pars/pagination|80|348.6|1209.0|1592.7|1.000|FAIL|

|Service|CPU cores|Throttled s|Sampled peak MiB|
|---|---:|---:|---:|
|api|1.011|31.042|220.5|
|postgres|0.240|0.356|1018.4|
|opensearch|0.348|0.076|2107.7|
|kafka|0.381|36.751|599.1|
|phase1-driver|0.119|2.791|89.6|

Host observations: `{"cpu_busy_fraction": 0.7509209674571883, "cpu_iowait_fraction": 0.004060495498146296, "cpu_pressure_full_seconds": 0.0, "cpu_pressure_some_seconds": 22.935463, "cpu_steal_fraction": 0.0, "io_pressure_full_seconds": 0.48863, "io_pressure_some_seconds": 1.138167, "memory_pressure_full_seconds": 1e-06, "memory_pressure_some_seconds": 0.0, "sda": {"average_read_write_await_ms": 0.7580302542645639, "completed_read_write_ios": 15535, "utilization_fraction": 0.08198831050980471}, "seconds": 114.443143683, "vmstat_delta": {"pgmajfault": 6, "pswpin": 4, "pswpout": 0}}`

## wal-detail-n5000-u1

|Scope|n|p50 ms|p95 ms|p99 ms|Success|Gate|
|---|---:|---:|---:|---:|---:|---|
|tenant/pilot-focused-20261015-aria|9|100.2|223.4|223.4|1.000|PASS|
|tenant/pilot-focused-20261015-khaneh|8|96.9|303.2|303.2|1.000|PASS|
|tenant/pilot-focused-20261015-pars|9|149.6|241.4|241.4|1.000|PASS|
|query/broad|5|96.9|110.0|110.0|1.000|PASS|
|query/facets|5|161.9|221.8|221.8|1.000|PASS|
|query/identifier|6|78.4|185.7|185.7|1.000|PASS|
|query/moderate|5|119.6|149.6|149.6|1.000|PASS|
|query/pagination|5|223.4|303.2|303.2|1.000|PASS|
|pilot-focused-20261015-aria/broad|2|93.7|99.9|99.9|1.000|PASS|
|pilot-focused-20261015-aria/facets|1|129.2|129.2|129.2|1.000|PASS|
|pilot-focused-20261015-aria/identifier|2|78.4|100.2|100.2|1.000|PASS|
|pilot-focused-20261015-aria/moderate|2|77.0|133.9|133.9|1.000|PASS|
|pilot-focused-20261015-aria/pagination|2|180.8|223.4|223.4|1.000|PASS|
|pilot-focused-20261015-khaneh/broad|2|96.9|110.0|110.0|1.000|PASS|
|pilot-focused-20261015-khaneh/facets|2|200.2|221.8|221.8|1.000|PASS|
|pilot-focused-20261015-khaneh/identifier|2|69.8|75.2|75.2|1.000|PASS|
|pilot-focused-20261015-khaneh/moderate|1|76.0|76.0|76.0|1.000|PASS|
|pilot-focused-20261015-khaneh/pagination|1|303.2|303.2|303.2|1.000|PASS|
|pilot-focused-20261015-pars/broad|1|96.2|96.2|96.2|1.000|PASS|
|pilot-focused-20261015-pars/facets|2|94.1|161.9|161.9|1.000|PASS|
|pilot-focused-20261015-pars/identifier|2|88.8|185.7|185.7|1.000|PASS|
|pilot-focused-20261015-pars/moderate|2|119.6|149.6|149.6|1.000|PASS|
|pilot-focused-20261015-pars/pagination|2|172.0|241.4|241.4|1.000|PASS|

|Service|CPU cores|Throttled s|Sampled peak MiB|
|---|---:|---:|---:|
|api|0.301|0.028|204.8|
|postgres|0.101|0.000|988.0|
|opensearch|0.095|0.000|2107.6|
|kafka|0.309|8.005|595.0|
|phase1-driver|0.040|0.280|68.6|

Host observations: `{"cpu_busy_fraction": 0.6183455373045715, "cpu_iowait_fraction": 0.0018305956857312487, "cpu_pressure_full_seconds": 0.0, "cpu_pressure_some_seconds": 4.28442, "cpu_steal_fraction": 0.0, "io_pressure_full_seconds": 0.049601, "io_pressure_some_seconds": 0.085554, "memory_pressure_full_seconds": 0.0, "memory_pressure_some_seconds": 0.0, "sda": {"average_read_write_await_ms": 0.7697320782041999, "completed_read_write_ios": 1381, "utilization_fraction": 0.024828850495966663}, "seconds": 27.911078691, "vmstat_delta": {"pgmajfault": 0, "pswpin": 0, "pswpout": 0}}`

