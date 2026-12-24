Pile-up experiment on `postgres:16.11`: a transaction holds ACCESS SHARE for 5 s; an ALTER TABLE ADD COLUMN is issued at t=1 s; a SELECT is issued every 0.25 s. An uncontended SELECT process took 0.100 s end to end.

| probes issued | n | median latency s | max latency s |
|---|---|---|---|
| queued_behind_B | 19 | 1.907 | 4.153 |
| after_A_ends | 13 | 0.077 | 0.208 |
