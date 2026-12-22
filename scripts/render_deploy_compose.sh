#!/usr/bin/env bash
# Render the single compose file the deploy bundle carries.
#
#   ./scripts/render_deploy_compose.sh        -> deploy/docker-compose.yml
#
# One file is the whole bundle: the EC2 instance holds this plus an env file,
# and `docker compose up -d` is the deploy. Nothing on the instance is built,
# and nothing on it is checked out -- which is why Prometheus', Grafana's and
# Caddy's configs are baked into images rather than bind-mounted from paths that
# would not exist there.
#
# --no-interpolate is MANDATORY, not a preference. Without it, rendering
# substitutes every ${VAR} from whatever is in the shell and the local .env --
# so the output would contain the real JWT_SECRET, the real OpenAI key and the
# real database password, in a file that then gets copied to a server. With it,
# the output keeps `${VAR}` references and the instance's own env file fills
# them in at `up` time, which is where the secrets belong. CI substitutes
# exactly two of them, ECR_REGISTRY and IMAGE_TAG, because images must be pinned
# rather than resolved on the host.
#
# deploy/ is gitignored for the same reason.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

OUT_DIR="${ROOT}/deploy"
OUT="${OUT_DIR}/docker-compose.yml"
mkdir -p "${OUT_DIR}"

# --no-interpolate does not evaluate the base file's `${APP_ENV:?...}` guard at
# all, so nothing needs to be set in this shell -- and prod.yml overrides
# APP_ENV with a literal regardless. Same for SITE_DOMAIN: it stays a reference
# in the output and the instance supplies it.
docker compose \
  -f docker-compose.yml \
  -f docker-compose.prod.yml \
  config --no-interpolate > "${OUT}"

echo "rendered ${OUT}"
echo

# A render that leaked a secret would be worse than no render at all, so the
# check is here as well as in check_deploy_compose.py: one guard in the tool
# that produces the file, one in the tool that inspects it.
if grep -nEi '(sk-[A-Za-z0-9_-]{20,}|pcsk_[A-Za-z0-9_-]{20,})' "${OUT}"; then
  echo "REFUSING: the rendered file contains what looks like a live API key." >&2
  rm -f "${OUT}"
  exit 1
fi
echo "no literal API key in the output."

exec python3 -I "${ROOT}/scripts/check_deploy_compose.py" "${OUT}"
