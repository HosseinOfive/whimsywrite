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
FROM prom/prometheus:v3.17.0
COPY prometheus.yml /etc/prometheus/prometheus.yml
