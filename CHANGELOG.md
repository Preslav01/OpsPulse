# Changelog

## 0.3.0

- Added Prometheus alert rules for service downtime and exporter failure.
- Added rule unit tests and verified firing and recovery in the monitoring lab.
- Added wheel build and clean-environment installation to CI.
- Added structured user feedback and bug reporting templates.

## 0.2.0

- Added a provisioned Grafana dashboard for live service health and latency.
- Added a reproducible incident exercise that verifies outage detection and recovery.
- Extended GitHub Actions to test the complete Docker Compose monitoring lab.
- Require a user-chosen Grafana administrator password and limit published ports to localhost.

## 0.1.0

- Initial HTTP and TCP monitoring CLI and Prometheus exporter.
- Docker Compose example, Jenkins pipeline, GitHub Actions and unit/integration tests.
