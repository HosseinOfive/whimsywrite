"""Emit the CI build matrix, derived from the compose files.

    python3 -I scripts/build_matrix.py            human-readable table
    python3 -I scripts/build_matrix.py --json     one line, for GITHUB_OUTPUT

WHY DERIVED AND NOT TYPED. The workflow needs, for each image, a build context,
a Dockerfile and any build args. Writing those thirteen entries into
images.yml would make it a second place to forget a service -- and the symptom
of forgetting is a deploy that pulls an image tag that was never pushed, hours
after CI reported success. infra/aws/ecr.sh derives its repository list from
docker-compose.prod.yml for exactly this reason; this is the same argument one
step earlier in the pipeline.

The two sources have to agree, so this script checks that they do: the set of
services with a `build:` in docker-compose.yml must be exactly the set of
`sf2-<name>` images in docker-compose.prod.yml. One without the other is the
interesting failure -- a service that is built but never pulled, or pulled but
never built -- and neither shows up as an error anywhere else.

Run with -I so nothing on the host's PYTHONPATH can shadow an import. No
third-party dependency: the structure comes from `docker compose config`, and
--no-interpolate means it works with no environment at all.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "docker-compose.yml"
PROD = ROOT / "docker-compose.prod.yml"

# docker-compose.prod.yml names every image as ${ECR_REGISTRY}/<repo>:${IMAGE_TAG}.
IMAGE_RE = re.compile(r"\$\{ECR_REGISTRY\}/([a-z0-9-]+):")


def base_services() -> dict:
    out = subprocess.run(
        ["docker", "compose", "-f", str(BASE), "config",
         "--no-interpolate", "--format", "json"],
        capture_output=True, text=True, cwd=ROOT,
    )
    if out.returncode != 0:
        sys.exit(f"could not parse {BASE}:\n{out.stderr.strip()}")
    return json.loads(out.stdout).get("services") or {}


def main() -> int:
    as_json = "--json" in sys.argv[1:]

    services = base_services()
    entries = []
    for name, svc in sorted(services.items()):
        build = svc.get("build")
        if not build:
            continue

        # Compose resolves the context to an absolute path. The workflow runs in
        # a checkout at a different absolute path, so make it repo-relative.
        context = Path(build.get("context", "."))
        try:
            context = context.relative_to(ROOT)
        except ValueError:
            sys.exit(
                f"{name}: build context {context} is outside the repository; "
                f"CI checks out the repository and nothing else"
            )

        args = build.get("args") or {}
        if isinstance(args, list):
            args = dict(a.split("=", 1) for a in args if "=" in a)

        entries.append({
            "service": name,
            "repo": f"sf2-{name}",
            "context": str(context),
            "dockerfile": build.get("dockerfile", "Dockerfile"),
            # One string per line, which is the shape build-push-action's
            # `build-args` input wants. Empty when there are none.
            "build_args": "\n".join(f"{k}={v}" for k, v in sorted(args.items())),
        })

    if not entries:
        sys.exit(f"{BASE} declares no services with a build: key")

    # The two sources must agree. See the module docstring.
    built = {e["repo"] for e in entries}
    pulled = set(IMAGE_RE.findall(PROD.read_text()))
    if built != pulled:
        only_built = sorted(built - pulled)
        only_pulled = sorted(pulled - built)
        problems = []
        if only_built:
            problems.append(
                f"built but never pulled by production: {only_built} -- CI would "
                f"push an image the instance never runs"
            )
        if only_pulled:
            problems.append(
                f"pulled by production but never built: {only_pulled} -- the "
                f"instance would fail on `docker compose pull` after a green CI run"
            )
        sys.exit("docker-compose.yml and docker-compose.prod.yml disagree:\n  "
                 + "\n  ".join(problems))

    if as_json:
        print(json.dumps({"include": entries}, separators=(",", ":")))
        return 0

    print(f"  {len(entries)} images, derived from docker-compose.yml "
          f"and cross-checked against docker-compose.prod.yml\n")
    print(f"  {'REPOSITORY':<26} {'CONTEXT':<30} {'DOCKERFILE':<12} BUILD ARGS")
    print(f"  {'-' * 26} {'-' * 30} {'-' * 12} {'-' * 24}")
    for e in entries:
        print(f"  {e['repo']:<26} {e['context']:<30} {e['dockerfile']:<12} "
              f"{e['build_args'].replace(chr(10), ' ') or '-'}")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
