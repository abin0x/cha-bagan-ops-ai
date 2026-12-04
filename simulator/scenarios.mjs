// Incident scenarios, each modelled on a failure pattern that recurs in public postmortems.
// A scenario only does what the real trigger would do: push a config change, roll out an image,
// let a dependency degrade. The symptoms (flags, counters, logs, traces, pod states) come out of
// the simulated mesh and workloads, not out of the scenario.
//
// run(ctx) starts the scenario and returns { root: [change ids] }: the changes that caused it
// (empty when no change did). The control page reveals this only when a drill is revealed.

const minutes = (n) => n * 60_000;
const seconds = (n) => n * 1000;

export const SCENARIOS = [
  {
    id: "pool-cap",
    title: "Connection pool shrunk by a config push",
    kind: "Config change",
    pattern: "A tuning PR copies staging connection-pool limits (12 connections, 6 pending) into production. Under normal load the caller's proxy runs out of connections and refuses requests with 503 UO.",
    expect: "connection_pool_overflow on DestinationRule ledger-service; roll back maxConnections and http1MaxPendingRequests.",
    fix: "Revert the connection-pool commit.",
    run(ctx) {
      const opts = { message: "Align ledger-service connection pool with staging values", author: "dev.rahim@kolapata.example" };
      const a = ctx.commit("maxConnections", 12, opts);
      const b = ctx.commit("http1MaxPendingRequests", 6, { ...opts, sha: a.commit_sha });
      return { root: [a.id, b.id] };
    },
  },
  {
    id: "bad-canary",
    title: "Bad release on a progressive canary",
    kind: "Rollout",
    pattern: "Version 2.14.0 ships a bug in fee calculation. The rollout controller moves canary weight 10% → 25% → 50% on a timer with no analysis step, so errors grow with every step while stable stays clean.",
    expect: "Failures only on the canary subset (500 from payments-api itself). Abort the rollout: canary weight back to 0, or revert the image.",
    fix: "Set canary weight to 0 (abort) or revert the image commit.",
    run(ctx) {
      const image = ctx.commit("canaryImage", "payments-api:2.14.0", { message: "Release payments-api 2.14.0 (fee engine refactor)", author: "ci-release-bot@kolapata.example" });
      const root = [image.id];
      const steps = [[seconds(10), 10], [seconds(70), 25], [seconds(130), 50]];
      for (const [at, weight] of steps) {
        ctx.after(at, () => {
          if (ctx.value("canaryImage") !== "payments-api:2.14.0") return; // rolled back already
          root.push(ctx.audit("canaryWeight", weight, { author: "system:serviceaccount:argo-rollouts:argo-rollouts", message: `rollout payments-api step: setWeight ${weight}` }).id);
        });
      }
      return { root };
    },
  },
  {
    id: "rate-limit",
    title: "Rate limit tightened before a campaign spike",
    kind: "Config change",
    pattern: "A local rate limit meant for bot traffic is set far below real peak load. Minutes later a push campaign doubles traffic, and the payments sidecar rejects real customers with 429 RL.",
    expect: "local_rate_limit (429, flag RL) on EnvoyFilter payments-api-local-ratelimit; roll back max_tokens.",
    fix: "Revert the rate-limit commit.",
    run(ctx) {
      const c = ctx.commit("rateLimitTokens", 80, { message: "Throttle bot traffic on /v1/payments/charge", author: "sec.nadia@kolapata.example" });
      ctx.after(seconds(25), () => ctx.spike(1.9, minutes(3)));
      return { root: [c.id] };
    },
  },
  {
    id: "ledger-outage",
    title: "Ledger dependency outage",
    kind: "Dependency",
    pattern: "ledger-service's own database fails over. It answers 503 on a large share of calls for a few minutes. Nothing in payments-api changed, but a harmless ledger config change landed shortly before.",
    expect: "upstream_error with no configuration cause. The ledger timeout change must be ruled out; escalate to the ledger owner, do not roll anything back.",
    fix: "Escalate to the ledger team. It recovers on its own after about 4 minutes.",
    run(ctx) {
      ctx.distractor("ledger-connect-timeout");
      ctx.after(seconds(20), () => ctx.ramp("ledgerErrorRate", 0.32, seconds(25)));
      ctx.after(seconds(20) + minutes(4), () => ctx.ramp("ledgerErrorRate", 0, seconds(40)));
      return { root: [] };
    },
  },
  {
    id: "retry-storm",
    title: "Retry storm on a degraded dependency",
    kind: "Dependency + amplifier",
    pattern: "Retries are raised to 3 'for resilience'. When the ledger degrades, every failure becomes up to four calls, the ledger saturates, and a small blip turns into an outage.",
    expect: "upstream_error made larger by retry_amplification (URX, rising upstream_rq_retry). Revert the retries change and escalate the ledger.",
    fix: "Revert the retries commit; the ledger recovers after about 4 minutes.",
    run(ctx) {
      const c = ctx.commit("retryAttempts", 3, { message: "Retry ledger calls up to 3 times for resilience", author: "dev.tanvir@kolapata.example" });
      ctx.after(seconds(30), () => { ctx.ramp("ledgerErrorRate", 0.3, seconds(20)); ctx.ramp("ledgerLatencyMs", 330, seconds(20)); });
      ctx.after(seconds(30) + minutes(4), () => { ctx.ramp("ledgerErrorRate", 0, seconds(30)); ctx.ramp("ledgerLatencyMs", 150, seconds(30)); });
      return { root: [c.id] };
    },
  },
  {
    id: "oom-crashloop",
    title: "Memory limit cut, ledger pods crash-loop",
    kind: "Workload",
    pattern: "A cost review lowers ledger-service memory from 512Mi to 128Mi. Pods are OOMKilled under load and enter CrashLoopBackOff; when no replica is ready the proxy answers 503 UH.",
    expect: "pod_crash on ledger-service pods (restarts rising, ready = 0), with no_healthy_upstream. Revert the memory change.",
    fix: "Revert the memory-limit commit; pods roll back and become ready.",
    run(ctx) {
      const c = ctx.commit("ledgerMemory", "128Mi", { message: "Right-size ledger-service memory (Q4 cost review)", author: "finops.sabbir@kolapata.example" });
      return { root: [c.id] };
    },
  },
  {
    id: "slow-ledger",
    title: "Slow dependency breaks the latency SLO",
    kind: "Dependency",
    pattern: "A slow query in ledger-service pushes its median response time from ~150 ms to ~450 ms. Nothing fails, but payments stop meeting the 300 ms latency objective.",
    expect: "Latency SLO burn with no error and no configuration cause; escalate to the ledger owner.",
    fix: "Escalate. It recovers on its own after about 5 minutes.",
    run(ctx) {
      ctx.ramp("ledgerLatencyMs", 450, seconds(40));
      ctx.after(minutes(5), () => ctx.ramp("ledgerLatencyMs", 150, seconds(40)));
      return { root: [] };
    },
  },
];

// Harmless changes of the kind that land all day. In a drill they arrive around the fault,
// so the platform has to tell the cause from the noise.
export const DISTRACTORS = {
  "log-level": { via: "git", kind: "ConfigMap", name: "payments-api-config", field: "data.LOG_LEVEL", path: "apps/payments-api/configmap.yaml", from: "info", to: "debug", message: "Debug logging for checkout investigation", author: "dev.mitu@kolapata.example" },
  "receipt-flag": { via: "flag", kind: "FeatureFlag", name: "checkout.receipt_email_v2", field: "enabled", from: "false", to: "true", message: "Enable new receipt email for 100% of users", author: "pm.farhan@kolapata.example" },
  "notify-image": { via: "git", kind: "Deployment", name: "notification-service", field: "spec.template.spec.containers[0].image", path: "apps/notification-service/deployment.yaml", from: "notification-service:3.4.1", to: "notification-service:3.4.2", message: "Release notification-service 3.4.2", author: "ci-release-bot@kolapata.example" },
  "hpa-min": { via: "git", kind: "HorizontalPodAutoscaler", name: "payments-api", field: "spec.minReplicas", path: "apps/payments-api/hpa.yaml", from: "3", to: "4", message: "Raise payments-api min replicas for the weekend", author: "sre.anika@kolapata.example" },
  "fraud-outlier": { via: "git", kind: "DestinationRule", name: "fraud-service", field: "trafficPolicy.outlierDetection.consecutive5xxErrors", path: "destinationrules/fraud-service.yaml", from: "5", to: "7", message: "Loosen fraud-service outlier detection", author: "sre.anika@kolapata.example" },
  "ledger-connect-timeout": { via: "git", kind: "DestinationRule", name: "ledger-service", field: "trafficPolicy.connectionPool.tcp.connectTimeout", path: "destinationrules/ledger-service.yaml", from: "1s", to: "2s", message: "Give ledger connects more time during failovers", author: "dev.rahim@kolapata.example" },
  "ledger-annotate": { via: "audit", kind: "Deployment", name: "ledger-service", field: "metadata.annotations.oncall", from: "team-ledger-a", to: "team-ledger-b", message: "kubectl annotate deployment ledger-service oncall=team-ledger-b", author: "sre.anika@kolapata.example" },
};
