# Operations runbook

## Architecture

```mermaid
flowchart LR
    C[Configuration TOML] --> P[OpsPulse concurrent probes]
    P --> H[HTTP services]
    P --> T[TCP services]
    P --> S[Latest snapshot and counters]
    S --> R[Readiness / status]
    S --> M[Prometheus scrape]
    M --> G[Grafana dashboard]
    M --> A[Prometheus alert rules]
```

## Diagnosis

| Signal | Likely issue | Next action |
| --- | --- | --- |
| /healthz fails | Listener or process unavailable | Inspect container status and logs |
| /healthz succeeds, /readyz fails, fresh=1 | One or more targets failed | Inspect /status; verify DNS, service and expected status |
| /readyz fails, fresh=0 | No recent completed cycle | Check worker logs, retry settings and DNS/network timeouts |
| Prometheus up=0 | Scrape unavailable | Check scrape address and network |
| Grafana shows no data | Datasource or scrape issue | Check Prometheus targets and datasource configuration |

Run `opspulse validate checks.toml` before deployment. Use `opspulse check checks.toml --format json` to investigate individual checks. Never put secrets in target URLs or share sensitive status output.

## Example PromQL

- Latest unhealthy checks: `opspulse_check_up == 0`
- Snapshot freshness: `opspulse_snapshot_fresh`
- Failed results over 30 minutes: `increase(opspulse_check_results_total{outcome="failure"}[30m])`
- Observed success ratio over 30 minutes:
  `sum by (check, kind) (increase(opspulse_check_results_total{outcome="success"}[30m])) / sum by (check, kind) (increase(opspulse_check_results_total[30m]))`

The success ratio describes completed probe results, not request-level SLA; an idle denominator yields no meaningful ratio. Check freshness separately. Alerts are evaluated by Prometheus; the example does not deliver notifications externally.

## Recovery

Restore the affected service or correct the configuration, then verify readiness, a fresh snapshot and healthy metrics. Use the incident exercise only with the dedicated demo stack. Restarting OpsPulse resets its in-memory counters; Prometheus can retain samples across scrape cycles.

## Security boundary

The exporter is a trusted-network teaching tool and can probe private network locations. Restrict configuration editing to trusted operators and bind published ports to localhost, or use a hardened authenticated reverse proxy. The exporter is not a public multi-tenant service.
