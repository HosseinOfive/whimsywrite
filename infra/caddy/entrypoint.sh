#!/bin/sh
# Refuse to start, BY NAME, when SITE_DOMAIN is missing.
#
# Caddy already refuses without this -- but only by accident. An empty
# {$SITE_DOMAIN} leaves the Caddyfile with a site block that has no address,
# which Caddy reads as a second global-options block and rejects with
# "server block without any key is global configuration". That message names
# nothing an operator can act on, and it depends on the global block happening
# to come first: reorder this file and the same mistake could instead render a
# catch-all site that starts happily and serves a certificate for whatever
# hostname arrives.
#
# So the guard is explicit, and it uses the same "refusing to start" wording as
# the Python import-time guards, so scripts/check_fake_guards.sh's discriminator
# covers this container too if a case is ever added for it.
#
# /bin/sh, not bash: caddy:alpine has no bash, and adding one to run four lines
# at PID 1 is a bigger surface than the script is worth. The project's "bash
# with arrays" rule is about scripts that are COMMITTED AND RUN BY A DEVELOPER;
# this one only ever runs as a container entrypoint.
set -eu

if [ -z "${SITE_DOMAIN:-}" ]; then
    echo "caddy: refusing to start: SITE_DOMAIN is not set." >&2
    echo "caddy: it is the hostname this instance serves and requests a" >&2
    echo "caddy: certificate for -- production: whimsywrite.hpnejatian.com," >&2
    echo "caddy: local rehearsal: localhost (Caddy's internal CA)." >&2
    exit 1
fi

# An empty "$@" would make `exec` a no-op: the shell would fall through, exit 0,
# and leave a container that looks like a clean shutdown with no logs at all.
# That is not hypothetical -- declaring ENTRYPOINT in the Dockerfile RESETS the
# base image's CMD, so the first version of this image did exactly that, and the
# only symptom was caddy missing from `docker compose ps`. The Dockerfile now
# restates CMD; this is the guard that would have said so.
if [ "$#" -eq 0 ]; then
    echo "caddy: refusing to start: no command given." >&2
    echo "caddy: the image must carry a CMD -- declaring ENTRYPOINT resets the" >&2
    echo "caddy: base image's, so infra/caddy/Dockerfile restates it." >&2
    exit 1
fi

# "$@" is the image's own CMD (caddy run --config ... --adapter caddyfile), so
# this wrapper adds a check and changes nothing else -- including the ability to
# override the command for `caddy fmt` or `caddy validate`.
exec "$@"
