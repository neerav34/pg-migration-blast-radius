Measured on `postgres:16.11` (PostgreSQL 16.11 (Debian 16.11-1.pgdg13+1)), digest `postgres@sha256:468e1f126ca5af849799cda06ac9b03d8090aae9fa5163408b3e8da44fad0702`, in a Docker VM with 2 CPUs, 2053644288 bytes RAM, aarch64. Each case: 5 repetitions on a freshly built synthetic table, Postgres restarted and VM page cache dropped first (host cache not controlled); seconds are the lock-held time of the statement. One small VM: absolute seconds will differ elsewhere.

| case | rows | table bytes | measured median (min-max) s | model low/likely/high s | median vs model |
|---|---|---|---|---|---|
| set_not_null | 500000 | 55099392 | 0.0311 (0.0300-0.0427) | 0.139/0.372/1.152 | below |
| add_check | 500000 | 55099392 | 0.0330 (0.0314-0.0338) | 0.139/0.372/1.152 | below |
| validate_constraint | 500000 | 55099392 | 0.0329 (0.0306-0.0357) | 0.139/0.372/1.152 | below |
| create_index | 500000 | 55099392 | 0.0918 (0.0905-0.0988) | 0.919/2.209/9.233 | below |
| add_unique | 500000 | 55099392 | 0.0848 (0.0814-0.0869) | 0.919/2.209/9.233 | below |
| add_column_volatile | 500000 | 55099392 | 0.3144 (0.3076-0.3275) | 0.833/2.133/7.811 | below |
| alter_type_bigint | 500000 | 55099392 | 0.3084 (0.2913-0.3463) | 0.833/2.133/7.811 | below |
| drop_column | 500000 | 55099392 | 0.0023 (0.0021-0.0033) | 0.001/0.005/0.050 | inside |
| set_not_null | 2000000 | 218718208 | 0.1281 (0.1169-0.1573) | 0.548/1.463/4.424 | below |
| add_check | 2000000 | 218718208 | 0.1298 (0.1217-0.2347) | 0.548/1.463/4.424 | below |
| validate_constraint | 2000000 | 218718208 | 0.1849 (0.1584-0.2310) | 0.548/1.463/4.424 | below |
| create_index | 2000000 | 218718208 | 0.6115 (0.5249-0.7144) | 3.646/8.754/36.503 | below |
| add_unique | 2000000 | 218718208 | 0.5263 (0.4472-1.3039) | 3.646/8.754/36.503 | below |
| add_column_volatile | 2000000 | 218718208 | 1.6721 (1.4591-1.8544) | 3.312/8.470/30.912 | below |
| alter_type_bigint | 2000000 | 218718208 | 1.7176 (1.5197-1.8061) | 3.312/8.470/30.912 | below |
| drop_column | 2000000 | 218718208 | 0.0082 (0.0081-0.0092) | 0.001/0.005/0.050 | inside |
