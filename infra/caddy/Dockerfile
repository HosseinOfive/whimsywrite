# Caddy with its Caddyfile baked in; see monitoring/prometheus/Dockerfile for
# why the config is in an image rather than a bind mount.
#
# Pinned to a patch release, not `:2` or `:latest`. The instance pulls every
# other image by commit SHA so that what runs is what CI tested, and a floating
# base image here would quietly exempt the one container that terminates TLS
# from that rule.
FROM caddy:2.11.9-alpine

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
