# Fixed-profile baseline

The namespace benchmark uses the first eight-logical-CPU catalog item. Each width has one batch per phase. Ready times exclude sequential preparation. Steady measurements are per-job medians from a separate six-second target launch. The I/O interval includes open, write of 4 MiB, fsync, immediate reread, verification and close. It is a warm-cache workload. Peak scope memory includes cache. CPU rates count 120 million integer iterations per unit and graphics rates count verified EGL frames. Percentages divide namespace by native throughput. Variation across these short runs limits conclusions.

|Mode|Jobs|Cold ms|Warm ms|Peak MiB|I/O ms|Native rate|AppSBX rate|Relative|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|headless|1|133.65|124.46|37.70|77.09|3.14|3.11|99.3%|
|headless|2|70.60|201.98|37.70|78.80|3.10|3.13|101.1%|
|headless|4|106.58|145.33|37.71|87.68|3.15|3.08|97.7%|
|headless|8|219.30|198.19|37.72|62.45|2.76|2.88|104.2%|
|graphics|1|60.60|51.91|38.02|74.27|1304.92|1303.71|99.9%|
|graphics|2|71.74|192.23|38.08|135.91|3216.83|3001.45|93.3%|
|graphics|4|166.17|119.35|38.07|62.11|2170.68|2158.13|99.4%|
|graphics|8|246.91|276.16|38.04|58.05|1068.16|1056.99|99.0%|
