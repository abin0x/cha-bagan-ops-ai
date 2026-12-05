# Alert drill, 2026-12-05 01:47:06 UTC

`python tools/chaos/alert_drill.py` · alert `ChaBaganWorkerStalled` · result **PASS**

```text
[   0.0s] PASS Prometheus has loaded the platform rules: ['ChaBaganCommanderUnavailable', 'ChaBaganControllerDrift', 'ChaBaganPairedSloBurn', 'ChaBaganWorkerBacklog', 'ChaBaganWorkerStalled']
[   0.0s] PASS ChaBaganWorkerStalled is inactive before the drill
[   1.8s] PASS docker stop cha-bagan-ops-ai-worker-1
[  18.0s] PASS ChaBaganWorkerStalled firing 16.2s after the worker stopped (stale after 10 s, held 4 s)
[  18.1s] PASS firing notification reached the receiver: ('firing', '2026-12-05T01:46:53.711Z', '0001-01-01T00:00:00Z')
[  18.2s] PASS API still ready through the balancer, worker reported degraded: ready on api2, degraded=['worker']
[  18.8s] PASS docker start cha-bagan-ops-ai-worker-1
[  25.8s] PASS ChaBaganWorkerStalled cleared 7.0s after the worker started
[  28.1s] PASS resolved notification reached the receiver: ('resolved', '2026-12-05T01:46:53.711Z', '2026-12-05T01:47:01.711Z')
[  28.1s] result: PASS
```
