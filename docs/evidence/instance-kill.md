# Instance kill run, 2026-12-05 01:47:46 UTC

`python tools/chaos/kill_instance.py` · victim `api1` · dataset `advanced/scenario-L` · result **PASS**

```text
[  0.00s] start · balancer http://localhost:8080 · victim api1 (cha-bagan-ops-ai-api1-1)
[  0.05s] PASS both instances answer through the balancer: ['api1', 'api2']
[  0.16s] PASS HAProxy: {'api1': 'UP', 'api2': 'UP'}
[  0.70s] PASS signed in as sre1
[  2.53s] PASS investigation started on advanced/scenario-L: HTTP 202, incident fa81825a-8433-4a6f-a45e-92c313604a5d
[  3.06s] PASS docker kill cha-bagan-ops-ai-api1-1
[ 10.02s] HAProxy marked api1 DOWN after 6.95s
[ 15.22s] PASS the balancer took api1 out of rotation after 6.95s (checks every 2 s, down after 2 failures)
[ 15.22s] PASS 27 requests during the outage, 0 failed, answered by ['api2']
[ 15.22s] PASS no answer came from api1 after the kill
[ 15.50s] PASS incident list still readable (HTTP 200) and shows fa81825a-8433-4a6f-a45e-92c313604a5d
[ 15.74s] PASS replayed start with the same key: HTTP 200, replayed=True, same incident=True
[ 15.91s] PASS the command took effect once: 1 investigation_queued event(s)
[ 16.80s] PASS docker start cha-bagan-ops-ai-api1-1
[ 22.95s] PASS api1 back in rotation after 6.2s
[ 22.95s] result: PASS
```
