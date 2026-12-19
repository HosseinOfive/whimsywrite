# Grafana with its provisioning and dashboards baked in; see
# monitoring/prometheus/Dockerfile for why these are images, not bind mounts.
#
# Only the declarative config is copied. /var/lib/grafana (the sqlite DB) stays
# a named volume: it is state, not configuration.
FROM grafana/grafana:13.4.0
COPY provisioning /etc/grafana/provisioning
COPY dashboards /etc/grafana/dashboards
