# Caddy with its Caddyfile baked in; see monitoring/prometheus/Dockerfile for
# why the config is in an image rather than a bind mount.
#
# Pinned to a patch release, not `:2` or `:latest`. The instance pulls every
# other image by commit SHA so that what runs is what CI tested, and a floating
# base image here would quietly exempt the one container that terminates TLS
# from that rule.
# Pinned by DIGEST, tag in the comment. The Caddy version was already pinned to
# a patch; the ALPINE underneath it was not, and that is where ECR's findings
# are -- Alpine 3.24.4 here, the same release grafana/grafana:13.4.0 carries,
# which is why those two images report identical counts.
#
# caddy:2.11.9-alpine  (Alpine 3.24.4)
FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0

# Security updates for the Alpine packages. Caddy itself is a static Go binary
# and does not link Alpine's openssl or zlib -- the findings against those are
# not reachable from a request here (see SECURITY.md) -- but upgrading is cheap
# and removes them from the report, which keeps the report worth reading.
#
# THE TRADE-OFF, stated because it is real: a build-time upgrade makes the build
# less byte-reproducible -- two builds of the same commit on different days can
# install different package versions. What makes that acceptable is the layer
# above: the PUSHED image is immutable and tagged by commit sha, ECR tag
# mutability is IMMUTABLE, and the instance pulls by that tag. A deploy stays
# exactly pinned to one set of bytes; it is the rebuild that may differ, not the
# artefact.
#
# This image runs as root, so no USER dance is needed; grafana's does.
RUN apk upgrade --no-cache

COPY Caddyfile /etc/caddy/Caddyfile
COPY entrypoint.sh /usr/local/bin/entrypoint.sh

# Fail on a Caddyfile that does not parse HERE, at build time, rather than at
# 03:00 on the instance with the site down. `validate` loads the config exactly
# as the server would, so it needs the same placeholder to be resolvable;
# SITE_DOMAIN is not set during a build, and a stand-in keeps this a check of
# the SYNTAX rather than of any deployment's values.
RUN SITE_DOMAIN=example.invalid caddy validate --config /etc/caddy/Caddyfile

# The guard, not a replacement command: entrypoint.sh ends in `exec "$@"`, so
# the CMD below still decides what runs. Declared as ENTRYPOINT rather than
# folded into CMD because `docker run <image> caddy fmt ...` must still go
# through the check -- and still work.
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]

# CMD is RESTATED, not inherited, and that is the point: declaring ENTRYPOINT
# resets the base image's CMD to empty. The first build of this image did not
# restate it, so the entrypoint ran `exec` with no arguments, fell through, and
# exited 0 -- a container that reported a clean shutdown, wrote no logs, and
# simply was not in `docker compose ps`. Copied verbatim from caddy:2.11.9-alpine.
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
