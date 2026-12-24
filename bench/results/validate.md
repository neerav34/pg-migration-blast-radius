Measured on `postgres:16.11` (PostgreSQL 16.11 (Debian 16.11-1.pgdg13+1)), digest `postgres@sha256:468e1f126ca5af849799cda06ac9b03d8090aae9fa5163408b3e8da44fad0702`, in a Docker VM with 2 CPUs, 2053644288 bytes RAM, aarch64. Each case: 5 repetitions on a freshly built synthetic table; seconds are the lock-held time of the statement. One small VM: absolute seconds will differ elsewhere.

| case | rows | table bytes | measured median (min-max) s | model low/likely/high s | median vs model |
|---|---|---|---|---|---|
| set_not_null | 500000 | 55099392 | 0.017 (0.017-0.018) | 0.139/0.372/1.152 | below |
| add_check | 500000 | 55099392 | 0.018 (0.018-0.019) | 0.139/0.372/1.152 | below |
| validate_constraint | 500000 | 55099392 | 0.020 (0.018-0.058) | 0.139/0.372/1.152 | below |
| create_index | 500000 | 55099392 | 0.083 (0.077-0.104) | 0.919/2.209/9.233 | below |
| add_unique | 500000 | 55099392 | 0.077 (0.072-0.080) | 0.919/2.209/9.233 | below |
| add_column_volatile | 500000 | 55099392 | 0.350 (0.316-0.381) | 0.833/2.133/7.811 | below |
| alter_type_bigint | 500000 | 55099392 | 0.301 (0.298-0.322) | 0.833/2.133/7.811 | below |
| drop_column | 500000 | 55099392 | 0.000 (0.000-0.001) | 0.001/0.005/0.050 | below |
| set_not_null | 2000000 | 218718208 | 0.080 (0.073-0.162) | 0.548/1.463/4.424 | below |
| add_check | 2000000 | 218718208 | 0.084 (0.075-0.117) | 0.548/1.463/4.424 | below |
| validate_constraint | 2000000 | 218718208 | 0.080 (0.078-0.085) | 0.548/1.463/4.424 | below |
| create_index | 2000000 | 218718208 | 0.417 (0.400-0.509) | 3.646/8.754/36.503 | below |
| add_unique | 2000000 | 218718208 | 0.381 (0.351-0.444) | 3.646/8.754/36.503 | below |
| add_column_volatile | 2000000 | 218718208 | 1.506 (1.468-1.561) | 3.312/8.470/30.912 | below |
| alter_type_bigint | 2000000 | 218718208 | 1.553 (1.401-1.621) | 3.312/8.470/30.912 | below |
| drop_column | 2000000 | 218718208 | 0.000 (0.000-0.000) | 0.001/0.005/0.050 | below |
