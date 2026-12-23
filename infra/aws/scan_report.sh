#!/usr/bin/env bash
# What ECR's scanner found in the images a given commit pushed.
#
#   ./infra/aws/scan_report.sh                      counts for the HEAD commit
#   ./infra/aws/scan_report.sh <40-hex-sha>         counts for a pushed tag
#   ./infra/aws/scan_report.sh --detail sf2-api     every CRITICAL and HIGH in one image
#   ./infra/aws/scan_report.sh --dry-run            print every command, run none
#
# READ THE COUNTS BY BASE IMAGE, NOT BY IMAGE. The first real report came back
# as 23 critical and 86 high across 14 images, which sounds like fourteen
# problems and is not: the counts are IDENTICAL within each base-image family,
# because the findings are in the base layer and nothing else. Ten Python
# services at 2/5/6 are one `python:3.12-slim`, counted ten times. So --detail
# takes ONE repository per family; running it on all fourteen would print the
# same findings four times over.
#
# READ-ONLY BY CONSTRUCTION. The only AWS call it makes is
# `ecr describe-image-scan-findings`, which reads a scan result that already
# exists -- repositories are created with scanOnPush, so the scan ran when CI
# pushed. There is no start-image-scan here and no mutating call of any kind:
# this script answers a question and cannot change anything, which is what makes
# it safe to re-run after every deploy.
#
# WHY A SCRIPT AND NOT A ONE-LINER. Fourteen repositories and one tag means
# fourteen calls, and the useful output is a comparison across them -- which
# image is worst, and whether anything is CRITICAL. A loop that derives its own
# repository list from docker-compose.prod.yml also cannot drift from what is
# actually deployed, the same reason ecr.sh derives its list rather than
# carrying one.
#
# BASIC SCANNING DOES NOT REPORT A FIXED-IN VERSION. The repositories are
# configured with `scanOnPush=true`, which is BASIC scanning: its findings carry
# the CVE, the package and the installed version, and nothing about remediation.
# Only ENHANCED scanning (Amazon Inspector, a registry-level setting, and not
# free) returns `enhancedFindings[].packageVulnerabilityDetails
# .vulnerablePackages[].fixedInVersion`. So --detail parses both shapes and, on
# basic findings, prints `n/a (basic)` rather than "no fix" -- because "no fix"
# is a claim about upstream, and reporting it for every row when the scanner
# simply never said would be the most useful-looking lie this script could tell.
#
# WHAT A FINDING HERE MEANS. ECR basic scanning compares installed OS packages
# against the Clair CVE database for the base image's distribution. Nearly
# everything it reports is a Debian or Alpine package in a `python:3.12-slim` or
# `node:22-alpine` base, not project code, and the fix is a base image bump
# rather than an application change. It does NOT scan Python or npm
# dependencies: basic scanning is OS packages only. Treat a clean report as
# "the base images are current", not as "the application has no
# vulnerabilities" -- the second is not a claim this tool can make.
set -euo pipefail

REGION="us-east-1"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../.." && pwd)"
COMPOSE_PROD="${ROOT}/docker-compose.prod.yml"

DRY_RUN="no"
DETAIL=""
TAG=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN="yes" ;;
        --detail)
            shift
            DETAIL="${1:-}"
            [[ -n "${DETAIL}" ]] || { echo "--detail takes a repository name, e.g. sf2-api" >&2; exit 2; }
            ;;
        -h|--help) sed -n '2,52p' "${BASH_SOURCE[0]}"; exit 0 ;;
        -*) echo "unknown argument: $1 (try --dry-run)" >&2; exit 2 ;;
        *)  TAG="$1" ;;
    esac
    shift
done

if [[ -z "${TAG}" ]]; then
    TAG="$(git -C "${ROOT}" rev-parse HEAD)"
fi
# The tag must be a full commit sha, because that is the only kind of tag this
# pipeline pushes. A short sha or a branch name would simply 404 fourteen times
# and read as "nothing was scanned".
if [[ ! "${TAG}" =~ ^[0-9a-f]{40}$ ]]; then
    echo "REFUSING: '${TAG}' is not a 40-character commit sha." >&2
    echo "          Images are tagged only by full commit sha; there is no 'latest'." >&2
    exit 2
fi

[[ -f "${COMPOSE_PROD}" ]] || { echo "REFUSING: ${COMPOSE_PROD} is missing." >&2; exit 1; }

# Same derivation as ecr.sh, for the same reason: a hand-written list is a
# second place to forget a service, and the symptom is an unscanned image
# nobody notices.
mapfile -t REPOS < <(
    grep -oE '\$\{ECR_REGISTRY\}/[a-z0-9-]+:' "${COMPOSE_PROD}" \
        | sed -E 's|^\$\{ECR_REGISTRY\}/||; s|:$||' \
        | sort -u
)
DECLARED="$(grep -cE '^[[:space:]]+image: \$\{ECR_REGISTRY\}/' "${COMPOSE_PROD}")"
if [[ "${#REPOS[@]}" -ne "${DECLARED}" ]]; then
    echo "REFUSING: ${COMPOSE_PROD} declares ${DECLARED} ECR images but ${#REPOS[@]} unique names." >&2
    exit 1
fi

# ── --detail: one repository, every CRITICAL and HIGH ────────────────────────
if [[ -n "${DETAIL}" ]]; then
    # Refuse a name the deployment does not contain. A typo would otherwise
    # come back as RepositoryNotFoundException and read as "nothing to report".
    found="no"
    for repo in "${REPOS[@]}"; do
        [[ "${repo}" == "${DETAIL}" ]] && found="yes"
    done
    if [[ "${found}" == "no" ]]; then
        echo "REFUSING: '${DETAIL}' is not one of the images this deployment runs." >&2
        printf '          known: %s\n' "${REPOS[*]}" >&2
        exit 2
    fi

    echo
    echo "  repository ${DETAIL}"
    echo "  tag        ${TAG}"
    echo "  region     ${REGION}"
    echo

    if [[ "${DRY_RUN}" == "yes" ]]; then
        printf '      aws ecr describe-image-scan-findings --region %s --repository-name %s --image-id imageTag=%s --max-results 1000\n' \
            "${REGION}" "${DETAIL}" "${TAG}"
        echo
        echo "  Nothing above was executed."
        exit 0
    fi

    rc=0
    body="$(aws ecr describe-image-scan-findings \
                --region "${REGION}" \
                --repository-name "${DETAIL}" \
                --image-id "imageTag=${TAG}" \
                --max-results 1000 \
                --output json 2>&1)" || rc=$?
    if [[ ${rc} -ne 0 ]]; then
        echo "  no readable scan for ${DETAIL}:${TAG}" >&2
        echo "${body}" | tail -2 >&2
        exit 1
    fi

    status="$(jq -r '.imageScanStatus.status // "UNKNOWN"' <<<"${body}")"
    if [[ "${status}" != "COMPLETE" ]]; then
        echo "  scan status ${status} -- no findings to list yet."
        exit 0
    fi

    # Two shapes, because two scanners. `findings[]` is basic (Clair), whose
    # attributes are a key/value list and which never carries a fix.
    # `enhancedFindings[]` is Inspector, which does. Whichever is present is
    # normalised to the same five columns.
    rows="$(jq -r '
        # Both live UNDER .imageScanFindings, beside findingSeverityCounts --
        # which the summary mode above already reads from there. The first
        # version of this filter looked at the top level and returned nothing,
        # printing "no CRITICAL or HIGH findings" for an image with five.
        .imageScanFindings as $r
        | def basic:
          ($r.findings // [])[]
          | select(.severity == "CRITICAL" or .severity == "HIGH")
          | ( (.attributes // []) | map({(.key): .value}) | add // {} ) as $a
          | [ .severity, .name,
              ($a.package_name    // "?"),
              ($a.package_version // "?"),
              "n/a (basic)" ];
        def enhanced:
          ($r.enhancedFindings // [])[]
          | select(.severity == "CRITICAL" or .severity == "HIGH")
          | . as $f
          | ($f.packageVulnerabilityDetails.vulnerablePackages // [{}])[]
          | [ $f.severity,
              ($f.packageVulnerabilityDetails.vulnerabilityId // $f.title // "?"),
              (.name           // "?"),
              (.version        // "?"),
              (.fixedInVersion // "no fix") ];
        [ basic ] + [ enhanced ]
        | sort_by(.[0] == "HIGH", .[2], .[1])
        | .[] | @tsv
    ' <<<"${body}")"

    if [[ -z "${rows}" ]]; then
        echo "  no CRITICAL or HIGH findings."
        exit 0
    fi

    printf '  %-9s %-20s %-26s %-22s %s\n' "SEVERITY" "CVE" "PACKAGE" "INSTALLED" "FIXED IN"
    printf '  %-9s %-20s %-26s %-22s %s\n' \
        "---------" "--------------------" "--------------------------" "----------------------" "--------"
    while IFS=$'\t' read -r sev cve pkg ver fix; do
        printf '  %-9s %-20s %-26s %-22s %s\n' "${sev}" "${cve}" "${pkg}" "${ver}" "${fix}"
    done <<<"${rows}"

    echo
    echo "  ------------------------------------------------------------------------"
    printf '  %s CRITICAL, %s HIGH, across %s distinct package(s).\n' \
        "$(grep -c '^CRITICAL' <<<"${rows}" || true)" \
        "$(grep -c '^HIGH' <<<"${rows}" || true)" \
        "$(cut -f3 <<<"${rows}" | sort -u | wc -l | tr -d ' ')"
    echo
    echo "  Packages, worst first:"
    cut -f1,3 <<<"${rows}" | sort | uniq -c | sort -rn \
        | sed -e 's/^/    /' -e 's/\t/  /'
    echo
    echo "  FIXED IN reads 'n/a (basic)' because scanOnPush is BASIC scanning,"
    echo "  which reports the CVE and the installed version but says nothing"
    echo "  about remediation. That is a gap in the scanner, NOT evidence that no"
    echo "  fix exists -- check the distribution tracker for each package, or"
    echo "  simply rebuild on a newer base tag and re-scan, which is the fix for"
    echo "  an OS-package finding either way."
    echo "  ------------------------------------------------------------------------"
    echo
    exit 0
fi

echo
echo "  tag        ${TAG}"
echo "  region     ${REGION}"
echo "  images     ${#REPOS[@]}, derived from docker-compose.prod.yml"
[[ "${DRY_RUN}" == "yes" ]] && echo "  MODE       dry run -- nothing below is executed"
echo

printf '  %-26s %-12s %9s %6s %8s %5s %5s\n' \
    "REPOSITORY" "STATUS" "CRITICAL" "HIGH" "MEDIUM" "LOW" "OTHER"
printf '  %-26s %-12s %9s %6s %8s %5s %5s\n' \
    "--------------------------" "------------" "--------" "----" "------" "---" "-----"

TOTAL_CRITICAL=0
TOTAL_HIGH=0
UNAVAILABLE=0

for repo in "${REPOS[@]}"; do
    if [[ "${DRY_RUN}" == "yes" ]]; then
        printf '      aws ecr describe-image-scan-findings --region %s --repository-name %s --image-id imageTag=%s\n' \
            "${REGION}" "${repo}" "${TAG}"
        continue
    fi

    # A repository whose scan has not completed, or an image that was never
    # pushed, is a NORMAL outcome here and must show as a row rather than abort
    # the loop.
    #
    # `body="$(aws ...)"; rc=$?` -- the project's usual shape -- is wrong under
    # `set -e`: a failing command substitution in an assignment exits the script
    # before the next line runs, so the whole error branch below was dead code
    # and the first unscanned repository would have ended the report. `|| rc=$?`
    # makes the assignment a tested command, which `set -e` leaves alone, and
    # still takes the status from aws itself rather than through a pipe.
    rc=0
    body="$(aws ecr describe-image-scan-findings \
                --region "${REGION}" \
                --repository-name "${repo}" \
                --image-id "imageTag=${TAG}" \
                --output json 2>&1)" || rc=$?

    if [[ ${rc} -ne 0 ]]; then
        status="unavailable"
        case "${body}" in
            *ScanNotFoundException*)       status="not scanned" ;;
            *ImageNotFoundException*)      status="no image" ;;
            *RepositoryNotFoundException*) status="no repo" ;;
            *AccessDenied*|*not\ authorized*) status="denied" ;;
        esac
        printf '  %-26s %-12s %9s %6s %8s %5s %5s\n' "${repo}" "${status}" "-" "-" "-" "-" "-"
        UNAVAILABLE=$((UNAVAILABLE + 1))
        continue
    fi

    read -r status crit high med low other <<<"$(
        jq -r '
          (.imageScanStatus.status // "UNKNOWN") as $s
          | (.imageScanFindings.findingSeverityCounts // {}) as $c
          | [ $s,
              ($c.CRITICAL      // 0),
              ($c.HIGH          // 0),
              ($c.MEDIUM        // 0),
              ($c.LOW           // 0),
              (($c.INFORMATIONAL // 0) + ($c.UNDEFINED // 0))
            ] | @tsv' <<<"${body}"
    )"

    # Only a COMPLETE scan has counts worth printing. An IN_PROGRESS or FAILED
    # one returns no findingSeverityCounts, which jq renders as zeros -- and a
    # row of zeros reads as "clean" when it means "we do not know yet". Dashes
    # and the unavailable tally keep those apart.
    if [[ "${status}" != "COMPLETE" ]]; then
        printf '  %-26s %-12s %9s %6s %8s %5s %5s\n' \
            "${repo}" "$(tr '[:upper:]' '[:lower:]' <<<"${status}")" \
            "-" "-" "-" "-" "-"
        UNAVAILABLE=$((UNAVAILABLE + 1))
        continue
    fi

    printf '  %-26s %-12s %9s %6s %8s %5s %5s\n' \
        "${repo}" "complete" "${crit}" "${high}" "${med}" "${low}" "${other}"

    TOTAL_CRITICAL=$((TOTAL_CRITICAL + crit))
    TOTAL_HIGH=$((TOTAL_HIGH + high))
done

if [[ "${DRY_RUN}" == "yes" ]]; then
    echo
    echo "  Nothing above was executed. Every command is read-only:"
    echo "  describe-image-scan-findings reads a scan that scanOnPush already ran."
    echo
    exit 0
fi

echo
echo "  ------------------------------------------------------------------------"
printf '  TOTAL across %d images: %d critical, %d high' \
    "${#REPOS[@]}" "${TOTAL_CRITICAL}" "${TOTAL_HIGH}"
[[ ${UNAVAILABLE} -gt 0 ]] && printf ' (%d image(s) had no COMPLETE scan to read)' "${UNAVAILABLE}"
echo
echo
echo "  ECR basic scanning covers OS PACKAGES ONLY -- the Debian or Alpine"
echo "  packages in each base image. It does not look at Python or npm"
echo "  dependencies, so a clean report means the base images are current,"
echo "  not that the application has no vulnerabilities."
echo "  ------------------------------------------------------------------------"
echo

# Exit 0 regardless of what was found. This is a REPORT: a finding in a base
# image is information for a human deciding whether to bump it, not a reason to
# fail a command. Wiring it into CI as a gate would be a different decision,
# with a different argument about which severities block a deploy -- and it
# would need a dependency scanner too, since basic scanning sees only half the
# picture.
