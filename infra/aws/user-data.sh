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
# The pinned fallback. The digest lives in infra/aws/compose.sha256, which
# ec2.sh substitutes it into the COMPOSE_SHA256 assignment below at launch.
# THAT ASSIGNMENT IS THE ONLY PLACE THE PLACEHOLDER MAY APPEAR, and ec2.sh
# refuses if this file mentions it anywhere else -- including in a comment
# like this one, which is why this sentence does not spell it out. A second
# mention gets substituted too, and the first boot of this host is what that
# costs: the guard below used to test for the literal token, substitution
# rewrote the test into one containing the digest, the digest matched it, and
# a correctly rendered script refused itself with "not substituted".
COMPOSE_VERSION="v5.8.1"
COMPOSE_ASSET="docker-compose-linux-x86_64"
COMPOSE_URL="https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/${COMPOSE_ASSET}"
COMPOSE_SHA256="__COMPOSE_SHA256__"
# /usr/local/lib, not /usr/lib: the distribution's package owns /usr/lib and a
# file we put there would be replaced or orphaned by a later dnf transaction.
# Docker's CLI searches both, and /usr/local is where locally installed software
# belongs under the FHS.
COMPOSE_PLUGIN_DIR="/usr/local/lib/docker/cli-plugins"
SF2_ROOT="/opt/sf2"
SWAPFILE="/swapfile"
SWAP_SIZE_MB=2048

# ── 1. Docker ────────────────────────────────────────────────────────────────
echo
echo "--- installing ${DOCKER_PKG} ---"
dnf install -y "${DOCKER_PKG}"

# ── 2. the Compose plugin ────────────────────────────────────────────────────
# TWO PATHS, BOTH DETERMINISTIC, AND THE HOST RECORDS WHICH IT TOOK.
#
# Published guidance disagrees about whether `docker-compose-plugin` is in
# Amazon Linux 2023's own repositories: several walkthroughs install it with a
# plain dnf command, and at least one recent source says it lives only in
# Docker's CE repo. That cannot be settled from a laptop, so this script tries
# the package and then VERIFIES, rather than assuming either way.
#
#   PATH A  the distribution package. Preferred, because it is signed by
#           Amazon's repository and keeps receiving updates through dnf.
#   PATH B  a PINNED release binary, checked against a SHA-256 committed in
#           this repository (infra/aws/compose.sha256).
#
# PATH B DOES NOT FETCH THE `.sha256` PUBLISHED BESIDE THE BINARY, and that is
# the whole point rather than a detail. That file sits in the same release,
# served by the same host: whoever can replace the binary can replace the
# checksum next to it, so comparing them verifies transport integrity and
# nothing about provenance. The committed digest was verified ONCE, by a human
# reading a diff, and every install since is compared against that review --
# exactly the discipline one layer out, where every `FROM` carries `@sha256:`
# and our own images are tagged by commit SHA. What runs is what was reviewed.
#
# A MISMATCH REFUSES. It is not retried, not re-downloaded, and not worked
# around: the two explanations are a corrupted transfer and a substituted
# binary, and this script cannot tell them apart. The second would be a
# container runtime plugin running as root on the host that holds the
# production database, so the only safe response is to stop and say so.
echo
echo "--- Compose plugin ---"
COMPOSE_PATH_TAKEN="none"

if dnf install -y "${COMPOSE_PKG}" && docker compose version > /dev/null 2>&1; then
    COMPOSE_PATH_TAKEN="package (${COMPOSE_PKG}, signed by the distribution repo)"
    echo "PATH A: installed from the distribution repositories"
else
    echo "PATH A unavailable: ${COMPOSE_PKG} did not install, or installed without"
    echo "        a working \`docker compose\`. Falling back to the pinned release."

    # THE DIGEST IS VALIDATED BY SHAPE, NOT BY COMPARISON WITH THE PLACEHOLDER.
    # Testing for the literal token is what broke the first boot: the token
    # appeared in the test itself, substitution rewrote the test to contain the
    # digest, the digest matched, and a correctly rendered script announced that
    # it had not been rendered. A shape test cannot fail that way, because the
    # expression holds nothing the substitution can rewrite.
    #
    # It is also strictly broader. An unsubstituted placeholder is caught (it has
    # underscores and capitals), and so are an empty value, a truncated digest,
    # uppercase hex and a digest with a stray character -- none of which the old
    # comparison would have noticed, and every one of which would have reached
    # `sha256sum -c` as a malformed checksum line, logging like a corrupted
    # download rather than a broken build step.
    # A regex, not an extended glob: +([0-9a-f]) would need `shopt -s extglob`,
    # and without it bash treats the pattern literally and the test always
    # fails -- a guard that refuses every boot is no better than one that
    # accepts every boot. =~ needs no shopt and carries the length in itself.
    if [[ ! "${COMPOSE_SHA256}" =~ ^[0-9a-f]{64}$ ]]; then
        echo "REFUSING: COMPOSE_SHA256 is not a 64-character lowercase hex digest."
        echo "          got: '${COMPOSE_SHA256}' (${#COMPOSE_SHA256} characters)"
        echo "          ec2.sh renders it from infra/aws/compose.sha256; a host"
        echo "          booted from an unrendered template cannot verify anything."
        COMPOSE_PATH_TAKEN="FAILED: COMPOSE_SHA256 is not a valid digest"
    else
            # Its own empty directory, and the download is never executed before
            # it is verified.
            COMPOSE_TMP="$(mktemp -d)"
            echo "PATH B: ${COMPOSE_VERSION} from ${COMPOSE_URL}"
            if ! curl -fsSL --retry 3 --retry-delay 2 --max-time 300 \
                    -o "${COMPOSE_TMP}/${COMPOSE_ASSET}" "${COMPOSE_URL}"; then
                echo "REFUSING: the download failed."
                COMPOSE_PATH_TAKEN="FAILED: download of ${COMPOSE_VERSION} failed"
            else
                printf '%s  %s\n' "${COMPOSE_SHA256}" "${COMPOSE_ASSET}" \
                    > "${COMPOSE_TMP}/expected.sha256"
                echo "  expected: ${COMPOSE_SHA256}"
                echo "  actual:   $(sha256sum "${COMPOSE_TMP}/${COMPOSE_ASSET}" | cut -d" " -f1)"
                if ( cd "${COMPOSE_TMP}" && sha256sum -c expected.sha256 ); then
                    install -d -m 0755 "${COMPOSE_PLUGIN_DIR}"
                    # install(1) rather than cp + chmod: it sets the mode as it
                    # writes, so there is no instant where a root-owned
                    # executable on the plugin path is group- or world-writable.
                    install -m 0755 "${COMPOSE_TMP}/${COMPOSE_ASSET}" \
                        "${COMPOSE_PLUGIN_DIR}/docker-compose"
                    COMPOSE_PATH_TAKEN="pinned binary ${COMPOSE_VERSION} (sha256 ${COMPOSE_SHA256:0:12}..., verified against infra/aws/compose.sha256)"
                    echo "  verified and installed to ${COMPOSE_PLUGIN_DIR}/docker-compose"
                else
                    echo "REFUSING: the downloaded Compose binary does not match the"
                    echo "          checksum committed in infra/aws/compose.sha256."
                    echo "          Not retried and not installed: the explanations are a"
                    echo "          corrupted transfer or a substituted binary, this host"
                    echo "          cannot tell them apart, and the second would be a root"
                    echo "          plugin on the machine holding the production database."
                    COMPOSE_PATH_TAKEN="FAILED: checksum mismatch for ${COMPOSE_VERSION}"
                fi
            fi
            rm -rf "${COMPOSE_TMP}"
    fi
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
# `<<<` rather than a pipe into `grep -q`: under `set -o pipefail` grep exits
# as soon as it matches, the producer takes a SIGPIPE, and the pipeline's status
# becomes 141 -- so the MATCHING case can report failure. See SC2337.
if grep -qx "${SWAPFILE}" <<< "$(swapon --show=NAME --noheadings)"; then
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
docker compose version || FAILED+=("the Compose plugin is missing (${COMPOSE_PATH_TAKEN}), so no deploy can run")
# An `if` rather than `[[ ... ]] && FAILED+=(...)`. The && form is SAFE here --
# under `set -e` the failing left side of an && list is exempt, which was
# checked rather than assumed -- but a reader has to know that rule to see it,
# and the whole value of this block is being obviously right.
if [[ "${COMPOSE_PATH_TAKEN}" == FAILED:* ]]; then
    FAILED+=("Compose install: ${COMPOSE_PATH_TAKEN}")
fi
[[ -d "${SF2_ROOT}/releases" ]] || FAILED+=("${SF2_ROOT}/releases was not created")
grep -qx "${SWAPFILE}" <<< "$(swapon --show=NAME --noheadings)" \
    || FAILED+=("swap is not active")
systemctl is-active --quiet docker || FAILED+=("the docker service is not active")

if [[ "${#FAILED[@]}" -gt 0 ]]; then
    {
        echo "FAILED $(date -u +%Y-%m-%dT%H:%M:%SZ)"
        echo "compose-install: ${COMPOSE_PATH_TAKEN}"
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

# WHICH PATH WAS TAKEN IS RECORDED, not just whether Compose works. Without it,
# "are we running the pinned binary or the distribution package" is a question
# nobody can answer after the fact -- and it is the question that decides whether
# this host is receiving Compose updates through dnf or is frozen at a digest
# that only a commit can move.
{
    echo "OK $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "compose-install: ${COMPOSE_PATH_TAKEN}"
    docker --version
    docker compose version
} > "${SF2_ROOT}/.user-data-status"

echo
echo "=== sf2 user-data complete ==="
cat "${SF2_ROOT}/.user-data-status"
