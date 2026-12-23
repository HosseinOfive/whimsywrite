# Prometheus with its config baked in.
#
# An Elastic Beanstalk source bundle contains the compose file and nothing else:
# `./monitoring/prometheus.yml` would simply not exist on the instance, and a
# bind mount of a missing path yields an empty file or a directory, not an
# error you can see. Copying the config into an image makes it versioned with
# the image and deployable by tag.
#
# Dev uses this same image rather than a bind mount: provisioning and scrape
# config are read at startup either way, so a mount saves almost nothing, and a
# config path only production exercises is a path nobody tests.
# NO UPGRADE IS POSSIBLE IN THIS IMAGE, and that is a property of the base, not
# an omission. `prom/prometheus` is built on busybox: it has /bin/busybox and
# NO package manager at all -- no apk, no apt-get, not even an /etc/os-release
# -- and it runs as uid 65534. Verified by running a shell in it. So the
# busybox findings ECR reports cannot be patched from here; the only lever is a
# Prometheus release whose own base busybox is newer.
#
# v3.17.0 IS that newest release (2026-12-10). There is no 3.17.x patch, and
# the only newer tags are on the 3.13 maintenance line, which would be a
# DOWNGRADE of the feature release. So there is nothing to move to, and the
# busybox findings stay -- documented in SECURITY.md with the reachability
# argument (Prometheus is reachable only over the `monitoring` network, from
# api and grafana, and never from a browser), to be re-checked on the next
# scan.
#
# The alternative would be building Prometheus onto a base we control, which
# means owning the build of a component we currently get upstream. Not worth it
# for findings in a binary nothing invokes.
#
# prom/prometheus:v3.17.0  (busybox; no package manager)
FROM prom/prometheus:v3.17.0@sha256:a6f2ddb4d32d78318cb4b13444db5bc15121785be19b74599ae1067a9a20761c
COPY prometheus.yml /etc/prometheus/prometheus.yml
COPY alerts.yml /etc/prometheus/alerts.yml

# VALIDATED AT BUILD TIME, because the run-time failure is silence. Prometheus
# loads a rule file it cannot parse as zero rules and starts anyway: no error in
# the log that anyone reads, dashboards all working, and nothing ever fires --
# which looks exactly like a healthy system. `check config` follows rule_files,
# so this validates both documents and the reference between them.
#
# The base is busybox with no package manager, but it does ship /bin/sh and
# /bin/promtool, so this needs nothing installed. Verified on this digest.
RUN ["/bin/promtool", "check", "config", "/etc/prometheus/prometheus.yml"]
