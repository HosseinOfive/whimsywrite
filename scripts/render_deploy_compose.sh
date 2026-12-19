#!/usr/bin/env bash
# Render the single compose file an Elastic Beanstalk source bundle carries.
#
#   ./scripts/render_deploy_compose.sh        -> deploy/docker-compose.yml
#
# --no-interpolate is MANDATORY, not a preference. Without it, rendering
# substitutes every ${VAR} from whatever is in the shell and the local .env --
# so the output would contain the real JWT_SECRET, the real OpenAI key and the
# real database password, in a file that then gets zipped and uploaded. With
# it, the output keeps `${VAR}` references, and EB fills them in from its own
# environment properties at deploy time, which is where the secrets belong.
#
# deploy/ is gitignored for the same reason.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

OUT_DIR="${ROOT}/deploy"
OUT="${OUT_DIR}/docker-compose.yml"
mkdir -p "${OUT_DIR}"

# APP_ENV is required by the base file's :? guard even though --no-interpolate
# would not evaluate it; setting it here keeps the renderer honest about which
# environment it is describing, and prod.yml overrides it with a literal anyway.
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
