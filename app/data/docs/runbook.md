# Checkout Service — Operations Runbook

## Service Overview
The checkout service handles payment processing and order completion.
It connects to the primary PostgreSQL database via a HikariCP connection pool.

**Owner:** commerce-platform-team
**On-call rotation:** PagerDuty — #checkout-oncall

## Architecture
- Runtime: Java 17 / Spring Boot
- Database: PostgreSQL 15 (RDS)
- Connection pool: HikariCP
- Downstream: payment-gateway, inventory-service

## Key Configuration Parameters
| Parameter | Default | Min Safe | Description |
|---|---|---|---|
| DB_MAX_POOL_SIZE | 20 | 15 | Maximum database connections |
| DB_CONNECTION_TIMEOUT | 30000 | 10000 | Connection wait timeout (ms) |
| DB_IDLE_TIMEOUT | 600000 | 300000 | Idle connection timeout (ms) |

**WARNING:** Never set DB_MAX_POOL_SIZE below 15 in production without load testing sign-off.

## Common Issues

### Database Connection Pool Exhaustion
**Symptoms:** High latency, DB_CONN_TIMEOUT errors, DB_POOL_EXHAUSTED errors
**Root Cause:** Connection pool too small for request volume
**Resolution:**
1. Check current pool size in service config
2. If pool was recently changed, rollback the configuration
3. Minimum safe pool size is 15 for current production load (~1500 req/5min)

### High Latency (p99 > 500ms)
**Symptoms:** Slow checkout responses, customer complaints
**Common Causes:**
1. Database connection issues (check pool metrics)
2. Downstream payment-gateway degradation
3. Resource exhaustion (CPU > 80%, memory > 90%)
**Investigation Steps:**
1. Check application logs for error codes
2. Review CloudWatch metrics dashboard
3. Check recent deployments for changes

## Deployment Procedures
- All config changes require a CHG ticket
- Pool size changes require load-testing sign-off from SRE
- Rollback: revert to previous config version in deployment pipeline
- Config rollback command: `deploy rollback --service checkout-service --to <previous-version>`

## Escalation
1. P1/P2: Page on-call SRE immediately
2. P3: Slack #checkout-oncall during business hours
3. If DB connection issues persist after rollback: escalate to DBA team
