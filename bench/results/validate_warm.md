Measured on `postgres:16.11` (PostgreSQL 16.11 (Debian 16.11-1.pgdg13+1)), digest `postgres@sha256:468e1f126ca5af849799cda06ac9b03d8090aae9fa5163408b3e8da44fad0702`, in a Docker VM with 2 CPUs, 2053644288 bytes RAM, aarch64. Each case: 5 repetitions on a freshly built synthetic table, table in cache (just built and vacuumed); seconds are the lock-held time of the statement. One small VM: absolute seconds will differ elsewhere.

| case | rows | table bytes | measured median (min-max) s | model low/likely/high s | median vs model |
|---|---|---|---|---|---|
| set_not_null | 500000 | 55099392 | 0.0189 (0.0179-0.0193) | 0.014/0.037/1.152 | inside |
| add_check | 500000 | 55099392 | 0.0186 (0.0184-0.0198) | 0.014/0.037/1.152 | inside |
| validate_constraint | 500000 | 55099392 | 0.0184 (0.0180-0.0193) | 0.014/0.037/1.152 | inside |
| create_index | 500000 | 55099392 | 0.0757 (0.0705-0.0960) | 0.069/0.162/9.233 | inside |
| add_unique | 500000 | 55099392 | 0.0719 (0.0683-0.0872) | 0.069/0.162/9.233 | inside |
| add_column_volatile | 500000 | 55099392 | 0.3467 (0.3195-0.3925) | 0.258/0.447/7.811 | inside |
| alter_type_bigint | 500000 | 55099392 | 0.2813 (0.2695-0.2878) | 0.258/0.447/7.811 | inside |
| drop_column | 500000 | 55099392 | 0.0004 (0.0003-0.0004) | 0.000/0.005/0.050 | inside |
| set_not_null | 2000000 | 218718208 | 0.0744 (0.0721-0.0819) | 0.055/0.134/4.424 | inside |
| add_check | 2000000 | 218718208 | 0.0815 (0.0777-0.1061) | 0.055/0.134/4.424 | inside |
| validate_constraint | 2000000 | 218718208 | 0.0886 (0.0827-0.0983) | 0.055/0.134/4.424 | inside |
| create_index | 2000000 | 218718208 | 0.4273 (0.3893-1.5297) | 0.273/0.630/36.503 | inside |
| add_unique | 2000000 | 218718208 | 0.4082 (0.3794-999.7131) | 0.273/0.630/36.503 | inside |
| add_column_volatile | 2000000 | 218718208 | 2.2992 (1.6890-2.9135) | 1.025/1.763/30.912 | inside |
| alter_type_bigint | 2000000 | 218718208 | 1.8831 (1.7628-2.5202) | 1.025/1.763/30.912 | inside |
| drop_column | 2000000 | 218718208 | 0.0007 (0.0005-0.0011) | 0.000/0.005/0.050 | inside |
