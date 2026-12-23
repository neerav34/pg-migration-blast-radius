Measured on `postgres:16.11` (PostgreSQL 16.11 (Debian 16.11-1.pgdg13+1)), digest `postgres@sha256:468e1f126ca5af849799cda06ac9b03d8090aae9fa5163408b3e8da44fad0702`, in a Docker VM with 2 CPUs, 2053644288 bytes RAM, aarch64. Each case: 1 repetitions on a freshly built synthetic table; seconds are the lock-held time of the statement. One small VM: absolute seconds will differ elsewhere.

| case | rows | table bytes | measured median (min-max) s | model low/likely/high s | median vs model |
|---|---|---|---|---|---|
| set_not_null | 20000 | 2228224 | 0.001 (0.001-0.001) | 0.007/0.020/0.095 | below |
| add_check | 20000 | 2228224 | 0.001 (0.001-0.001) | 0.007/0.020/0.095 | below |
| validate_constraint | 20000 | 2228224 | 0.001 (0.001-0.001) | 0.007/0.020/0.095 | below |
| create_index | 20000 | 2228224 | 0.004 (0.004-0.004) | 0.038/0.094/0.421 | below |
| add_unique | 20000 | 2228224 | 0.004 (0.004-0.004) | 0.038/0.094/0.421 | below |
| add_column_volatile | 20000 | 2228224 | 0.012 (0.012-0.012) | 0.035/0.092/0.366 | below |
| alter_type_bigint | 20000 | 2228224 | 0.011 (0.011-0.011) | 0.035/0.092/0.366 | below |
| drop_column | 20000 | 2228224 | 0.000 (0.000-0.000) | 0.001/0.005/0.050 | below |
