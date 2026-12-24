Measured on `postgres:16.11` (PostgreSQL 16.11 (Debian 16.11-1.pgdg13+1)), digest `postgres@sha256:468e1f126ca5af849799cda06ac9b03d8090aae9fa5163408b3e8da44fad0702`, in a Docker VM with 2 CPUs, 2053644288 bytes RAM, aarch64. Each case: 5 repetitions on a freshly built synthetic table, Postgres restarted and VM page cache dropped first (host cache not controlled); seconds are the lock-held time of the statement. One small VM: absolute seconds will differ elsewhere.

| case | rows | table bytes | measured median (min-max) s | model low/likely/high s | median vs model |
|---|---|---|---|---|---|
| set_not_null | 500000 | 55099392 | 0.0340 (0.0314-0.0400) | 0.014/0.037/1.152 | inside |
| add_check | 500000 | 55099392 | 0.0358 (0.0337-0.0376) | 0.014/0.037/1.152 | inside |
| validate_constraint | 500000 | 55099392 | 0.0320 (0.0310-0.0482) | 0.014/0.037/1.152 | inside |
| create_index | 500000 | 55099392 | 0.0938 (0.0890-0.1138) | 0.069/0.162/9.233 | inside |
| add_unique | 500000 | 55099392 | 0.0889 (0.0867-0.0924) | 0.069/0.162/9.233 | inside |
| add_column_volatile | 500000 | 55099392 | 0.3197 (0.3108-0.3393) | 0.258/0.447/7.811 | inside |
| alter_type_bigint | 500000 | 55099392 | 0.3001 (0.2949-0.3040) | 0.258/0.447/7.811 | inside |
| drop_column | 500000 | 55099392 | 0.0031 (0.0027-0.0068) | 0.000/0.005/0.050 | inside |
| set_not_null | 2000000 | 218718208 | 0.1862 (0.1707-0.3393) | 0.055/0.134/4.424 | inside |
| add_check | 2000000 | 218718208 | 0.2726 (0.2454-1.0166) | 0.055/0.134/4.424 | inside |
| validate_constraint | 2000000 | 218718208 | 0.2365 (0.1303-0.2708) | 0.055/0.134/4.424 | inside |
| create_index | 2000000 | 218718208 | 0.5484 (0.4876-0.7016) | 0.273/0.630/36.503 | inside |
| add_unique | 2000000 | 218718208 | 0.4594 (0.4036-0.5180) | 0.273/0.630/36.503 | inside |
| add_column_volatile | 2000000 | 218718208 | 2.2197 (1.7344-2.8643) | 1.025/1.763/30.912 | inside |
| alter_type_bigint | 2000000 | 218718208 | 2.0009 (1.8693-2.1814) | 1.025/1.763/30.912 | inside |
| drop_column | 2000000 | 218718208 | 0.0110 (0.0095-0.0336) | 0.000/0.005/0.050 | inside |
