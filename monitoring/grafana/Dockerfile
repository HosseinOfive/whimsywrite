# Grafana with its provisioning and dashboards baked in; see
# monitoring/prometheus/Dockerfile for why these are images, not bind mounts.
#
# Only the declarative config is copied. /var/lib/grafana (the sqlite DB) stays
# a named volume: it is state, not configuration.
# grafana/grafana:13.4.0  (Alpine 3.24.4)
FROM grafana/grafana:13.4.0@sha256:0dcf4655bb133fe9f477dadc16c89b28d3da234b4598221ea693c391ac0d68b2

# Security updates for the Alpine packages. Grafana is a static Go binary and
# does not use Alpine's openssl or zlib, so the findings against them are not
# reachable from a request here (see SECURITY.md); upgrading clears them from
# the report anyway.
#
# THE TRADE-OFF, stated because it is real: a build-time upgrade makes the build
# less byte-reproducible -- two builds of the same commit on different days can
# install different package versions. What makes that acceptable is the layer
# above: the PUSHED image is immutable and tagged by commit sha, ECR tag
# mutability is IMMUTABLE, and the instance pulls by that tag. A deploy stays
# exactly pinned to one set of bytes; it is the rebuild that may differ, not the
# artefact.
#
# USER root and back again. This base runs as uid 472 (the `grafana` user), and
# apk needs root -- without the switch the build fails with a permission error
# on /lib/apk/db/lock. Restoring 472 by NUMBER rather than by name, because the
# uid is what the /var/lib/grafana volume's files are owned by: a base image
# that renamed the user would otherwise silently produce a container that cannot
# read its own database.
USER root
RUN apk upgrade --no-cache
USER 472
COPY provisioning /etc/grafana/provisioning
COPY dashboards /etc/grafana/dashboards
