#!/usr/bin/env bash
# First boot of the sf2 production host. Runs ONCE, as root, via cloud-init.
#
# CONTAINS NO SECRETS, and cannot: user data is readable by anything that can
# reach the metadata service, it is preserved in the instance's attributes for
# its whole life, and it is copied into any AMI taken from it. Every secret
# reaches this host from Parameter Store at deploy time instead, written to
# /opt/sf2/releases/<sha>/.env with mode 600. If a future edit here needs a
# credential, that edit is wrong.
#
# ── WHAT THIS DOES NOT DO, ON PURPOSE ───────────────────────────────────────
# It does not install the backup timer, even though the step-4 brief lists it
# here. User data runs exactly once, ever: a mistake in it is only fixable by
# replacing the instance, and a change to it does not reach a host that already
# booted. deploy.sh runs on every release, so anything that might need fixing
# or updating belongs there -- and commit 4 installs the backup script and its
# systemd units from deploy.sh, idempotently. The practical difference is that a
# broken timer is then fixed by redeploying rather than by rebuilding the host.
# What stays here is only what must exist BEFORE the first deploy can run.
set -euo pipefail

# cloud-init already captures stdout to /var/log/cloud-init-output.log. A second
# copy in a file of our own is worth it because that log is long, interleaved
# with every other cloud-init module, and the first question after a failed first
# deploy is always "did the host set itself up".
exec > >(tee -a /var/log/sf2-user-data.log) 2>&1
echo "=== sf2 user-data starting: $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="

DOCKER_PKG="docker"
COMPOSE_PKG="docker-compose-plugin"
SF2_ROOT="/opt/sf2"
SWAPFILE="/swapfile"
SWAP_SIZE_MB=2048

# ── 1. Docker ────────────────────────────────────────────────────────────────
echo
echo "--- installing ${DOCKER_PKG} ---"
dnf install -y "${DOCKER_PKG}"

# ── 2. the Compose plugin ────────────────────────────────────────────────────
# PACKAGE FIRST, AND NO SILENT FALLBACK. Published guidance disagrees about
# whether `docker-compose-plugin` is in Amazon Linux 2023's own repositories --
# several walkthroughs install it with a plain dnf command, and at least one
# recent one states it lives only in Docker's CE repo. That cannot be settled
# from a laptop, so this script TRIES the package and then VERIFIES, rather than
# assuming either way.
#
# If the package is unavailable, it REFUSES rather than downloading a binary
# from a GitHub release. Two alternatives were considered and both are a worse
# default for this host:
#
#   * the release binary + its published .sha256. The checksum comes from the
#     same release as the binary, so anyone able to replace one can replace the
#     other: it verifies transport integrity, not provenance. This project pins
#     every base image by digest and tags every image by commit SHA precisely so
#     that what runs is what was reviewed; curling an unsigned binary onto the
#     production host would be the one place that discipline lapsed.
#   * Docker's own CE repo, which IS gpg-signed and would be a legitimate
#     second source. It is not the default because adding it to AL2023 can
#     shadow Amazon's `docker` package, and choosing between two Docker
#     distributions on a host is a decision for a human, not a side effect of a
#     boot script.
#
# Refusing is safe because the failure is loud and the host is reachable: the
# marker file below names the problem, and SSM Session Manager works without
# Compose. A deploy would fail anyway with no Compose, so this fails earlier and
# says why.
echo
echo "--- installing ${COMPOSE_PKG} ---"
if dnf install -y "${COMPOSE_PKG}"; then
    echo "installed from the distribution repositories"
else
    echo "NOTE: ${COMPOSE_PKG} is not available from the configured repositories."
fi

# ── 3. swap ──────────────────────────────────────────────────────────────────
# 2 GB on a 2 GB-RAM t3.small. The stack peaked at 1.14 GiB during the step-1
# rehearsal, so this is margin rather than a working requirement -- but the
# margin is the point: the failure it prevents is the OOM killer choosing a
# container mid-turn, which looks like a random 502 and is miserable to
# diagnose. Swap trades that for slowness, which is visible and survivable.
#
# Created before Docker starts anything, so the margin exists for the first
# `compose up` rather than from the second boot onward.
echo
echo "--- swap (${SWAP_SIZE_MB} MB) ---"
if swapon --show=NAME --noheadings | grep -qx "${SWAPFILE}"; then
    echo "already active"
else
    if [[ ! -f "${SWAPFILE}" ]]; then
        # fallocate is instant on xfs, which is AL2023's root filesystem. dd
        # would write 2 GB of zeroes and add a minute to every first boot.
        fallocate -l "${SWAP_SIZE_MB}M" "${SWAPFILE}"
    fi
    # 600 BEFORE mkswap: swap holds whatever was in memory, including decrypted
    # secrets, so a world-readable swap file is a copy of the process memory of
    # every container. mkswap warns about insecure permissions and proceeds,
    # which is exactly the kind of warning nobody reads in a boot log.
    chmod 600 "${SWAPFILE}"
    mkswap "${SWAPFILE}"
    swapon "${SWAPFILE}"
    echo "created and enabled"
fi

# Persist across reboots. Idempotent: the alarm's `recover` action reboots this
# instance on new hardware, and swap that only exists until the first reboot is
# swap that is absent exactly when the host has just been disrupted.
if ! grep -qs "^${SWAPFILE}" /etc/fstab; then
    printf '%s none swap sw 0 0\n' "${SWAPFILE}" >> /etc/fstab
    echo "added to /etc/fstab"
fi

# vm.swappiness defaults to 60, which swaps out idle anonymous pages eagerly.
# On a host whose whole job is a handful of long-lived Python processes, that
# means paging out an agent that is simply between turns and then paging it back
# in on the next request. 10 keeps swap as the emergency it is meant to be.
echo 'vm.swappiness=10' > /etc/sysctl.d/99-sf2-swappiness.conf
sysctl -p /etc/sysctl.d/99-sf2-swappiness.conf

# ── 4. the release layout ────────────────────────────────────────────────────
# releases/<sha>/ holds one release's compose file and .env; current is a
# symlink to the live one; backups/ is scratch space for the nightly dump before
# it is uploaded; bin/ is where deploy.sh installs the backup script.
#
# NAMED VOLUMES LIVE OUTSIDE ALL OF THIS, which is the point of the layout:
# Docker keeps them under /var/lib/docker/volumes, so the database survives a
# release directory being replaced or deleted. Nothing stateful may ever be
# written inside releases/.
echo
echo "--- ${SF2_ROOT} ---"
mkdir -p "${SF2_ROOT}"/{releases,backups,bin}
chmod 700 "${SF2_ROOT}"
echo "created (mode 700: .env files with mode 600 live under here)"

# ── 5. Docker, enabled and running ───────────────────────────────────────────
# `enable --now` rather than `start`, because the recover action and any
# maintenance reboot must bring the stack back without a human. Compose's
# `restart: unless-stopped` policies then restart the containers.
echo
echo "--- enabling docker ---"
systemctl enable --now docker
systemctl is-active --quiet docker && echo "docker is active"

# ── 6. verify, and refuse loudly if the host is not deployable ───────────────
# A user-data script that half-worked is worse than one that failed, because the
# first deploy then fails somewhere further in with an unrelated-looking error.
# This block is what makes the boot's outcome a single, checkable fact.
echo
echo "--- verification ---"
FAILED=()

docker --version || FAILED+=("docker is not installed or not on PATH")
docker compose version || FAILED+=("the Compose plugin is missing: '${COMPOSE_PKG}' did not install, so no deploy can run")
[[ -d "${SF2_ROOT}/releases" ]] || FAILED+=("${SF2_ROOT}/releases was not created")
swapon --show=NAME --noheadings | grep -qx "${SWAPFILE}" || FAILED+=("swap is not active")
systemctl is-active --quiet docker || FAILED+=("the docker service is not active")

if [[ "${#FAILED[@]}" -gt 0 ]]; then
    {
        echo "FAILED $(date -u +%Y-%m-%dT%H:%M:%SZ)"
        printf '%s\n' "${FAILED[@]}"
    } > "${SF2_ROOT}/.user-data-status"
    echo
    echo "=== sf2 user-data FAILED ==="
    printf '  - %s\n' "${FAILED[@]}"
    echo
    echo "  The host is still reachable through SSM Session Manager, which does"
    echo "  not need Docker. To see this again:"
    echo "      cat ${SF2_ROOT}/.user-data-status"
    echo "      cat /var/log/sf2-user-data.log"
    echo
    echo "  If the Compose plugin is the problem, check what the repositories"
    echo "  actually offer before reaching for a binary:"
    echo "      dnf search docker-compose"
    echo "      dnf info ${COMPOSE_PKG}"
    exit 1
fi

{
    echo "OK $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    docker --version
    docker compose version
} > "${SF2_ROOT}/.user-data-status"

echo
echo "=== sf2 user-data complete ==="
cat "${SF2_ROOT}/.user-data-status"
