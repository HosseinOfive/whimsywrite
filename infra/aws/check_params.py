"""Keep infra/aws/params.sh, .env.example and the rendered bundle in agreement.

    python3 -I infra/aws/check_params.py deploy/docker-compose.yml

Run with -I so nothing on the host's PYTHONPATH can shadow an import.

WHY THIS FILE EXISTS. Three places describe what production needs, and they are
edited at different times by different kinds of change:

  * `infra/aws/params.sh`  -- what put-secrets.sh writes into Parameter Store
  * `.env.example`         -- what a human reads to understand the deployment
  * the rendered bundle    -- what docker compose will actually interpolate

A disagreement between any two of them is silent until a deploy. If the bundle
references a ${VAR} that params.sh does not store, compose substitutes EMPTY --
not unset -- and the container starts with a blank value; for JWT_EXPIRY_HOURS
that is an import-time ValueError, and for PINECONE_HOST it is a service that
starts cleanly and fails on first use. If params.sh stores a name the bundle
never reads, a secret exists in Parameter Store for no reason, which is a small
cost that compounds when someone later rotates it and wonders why nothing
changed.

THE THREE SETS ARE NOT IDENTICAL, AND SHOULD NOT BE. Two kinds of justified
difference are encoded below as explicit exemptions, each with the reason, so
that a NEW difference is an error rather than being lost among the expected
ones:

  * IMAGE_TAG is in the bundle and not in params.sh, because deploy.sh sets it
    from its <sha> argument.
  * APP_ENV and COOKIE_SECURE are required-in-prod in .env.example and in
    neither of the other two, because docker-compose.prod.yml replaces them with
    literals and the instance runs the already-merged bundle.

Anything else that differs is a finding.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
PARAMS_SH = ROOT / "infra" / "aws" / "params.sh"
ENV_EXAMPLE = ROOT / ".env.example"

# Supplied by deploy.sh from the release it is deploying, never stored.
SET_BY_DEPLOY = {"IMAGE_TAG"}

# Replaced by docker-compose.prod.yml with a literal, so the merged bundle holds
# the value and the env file is not consulted. See params.sh for the full note,
# including why .env.example's warning about APP_ENV is about the two-file case.
LITERAL_IN_PROD = {"APP_ENV", "COOKIE_SECURE"}

# In the bundle and in params.sh, but marked "[dev default ok]" in .env.example.
# JWT_EXPIRY_HOURS is referenced bare by the bundle and the gateway does
# int(os.getenv(...)), so an absent value becomes "" and raises at import. It is
# mandatory on the instance despite the marking; the marking is about
# development, where it really is optional.
OPTIONAL_BUT_REQUIRED_ON_THE_INSTANCE = {"JWT_EXPIRY_HOURS"}


def params_from_sh() -> tuple[set[str], dict[str, str]]:
    """PARAM_NAMES and PARAM_TYPE, read without sourcing the file.

    Parsed rather than sourced on purpose: this checker runs in CI, and
    `source`ing a shell file to learn what it contains means executing it.
    """
    text = PARAMS_SH.read_text()

    block = re.search(r"^PARAM_NAMES=\((.*?)^\)", text, re.S | re.M)
    if not block:
        raise SystemExit(f"{PARAMS_SH}: no PARAM_NAMES=( ... ) block")
    names = set(block.group(1).split())

    types: dict[str, str] = {}
    tblock = re.search(r"^declare -A PARAM_TYPE=\((.*?)^\)", text, re.S | re.M)
    if not tblock:
        raise SystemExit(f"{PARAMS_SH}: no PARAM_TYPE block")
    for key, value in re.findall(r"\[([A-Z_][A-Z0-9_]*)\]=(\S+)", tblock.group(1)):
        types[key] = value
    return names, types


def required_in_env_example() -> set[str]:
    """Names whose comment block is marked required in production.

    The marker is case-insensitive because .env.example uses both
    "[required in prod]" and "[REQUIRED IN PROD since step 3]" -- the second
    shouts because those two became real credentials when production stopped
    using RDS, and a checker that missed it would miss the two passwords that
    matter most.
    """
    required: set[str] = set()
    marked = False
    for line in ENV_EXAMPLE.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            if re.search(r"\[required in prod", stripped, re.I):
                marked = True
            continue
        assignment = re.match(r"([A-Z_][A-Z0-9_]*)=", stripped)
        if assignment:
            if marked:
                required.add(assignment.group(1))
            marked = False
        elif not stripped:
            # A blank line ends a comment block, so a marker cannot leak onto
            # whatever variable happens to be declared next.
            marked = False
    # Commented-out declarations carry their marker too: ECR_REGISTRY, IMAGE_TAG
    # and COOKIE_SECURE are documented as `# NAME=value` because there is no
    # sensible development value to ship.
    marked = False
    for line in ENV_EXAMPLE.read_text().splitlines():
        stripped = line.strip()
        if re.search(r"\[required in prod", stripped, re.I):
            marked = True
            continue
        commented = re.match(r"#\s*([A-Z_][A-Z0-9_]*)=", stripped)
        if commented and marked:
            required.add(commented.group(1))
        if not stripped:
            marked = False
    return required


def vars_in_bundle(path: Path) -> set[str]:
    return set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)", path.read_text()))



DEPLOY_SH = ROOT / "infra" / "deploy" / "deploy.sh"


def params_from_deploy_sh() -> set[str]:
    """The names deploy.sh refuses to run without, read from its own array.

    deploy.sh keeps its own copy because the INSTANCE has no copy of params.sh:
    it is a library in this repository, not part of the release bundle, and a
    host must be able to refuse a half-populated Parameter Store without it.
    Two lists mean two places to forget a name, which is exactly the drift this
    file exists to catch -- so the copy is allowed and the agreement is checked.
    """
    text = DEPLOY_SH.read_text()
    m = re.search(r"^REQUIRED_PARAMS=\((.*?)^\)", text, re.M | re.S)
    if not m:
        return set()
    return set(re.findall(r"\b[A-Z][A-Z0-9_]+\b", m.group(1)))


def check(bundle: Path) -> list[str]:
    fails: list[str] = []

    stored, types = params_from_sh()
    documented = required_in_env_example()
    referenced = vars_in_bundle(bundle)

    # 1. Every type is one of the two SSM types that make sense here.
    for name in sorted(stored):
        kind = types.get(name)
        if kind not in {"String", "SecureString"}:
            fails.append(
                f"{name}: PARAM_TYPE is {kind!r}; expected String or SecureString "
                f"(StringList would be read back comma-joined)"
            )

    # 2. Everything the bundle interpolates is either stored or explicitly
    #    supplied by the deploy. This is the one that prevents a blank value
    #    reaching a container.
    for name in sorted(referenced - stored - SET_BY_DEPLOY):
        fails.append(
            f"{name} is interpolated by {bundle.name} but is not in PARAM_NAMES "
            f"and is not set by deploy.sh; compose substitutes EMPTY for an "
            f"absent variable, so the container would start with a blank value"
        )

    # 3. Nothing is stored that the bundle never reads.
    for name in sorted(stored - referenced):
        fails.append(
            f"{name} is in PARAM_NAMES but {bundle.name} never interpolates it; "
            f"a stored value nothing reads is a secret to rotate for no effect"
        )

    # 4. Every stored name is documented as required in production -- except the
    #    ones .env.example marks optional for development reasons.
    for name in sorted(stored - documented - OPTIONAL_BUT_REQUIRED_ON_THE_INSTANCE):
        fails.append(
            f"{name} is stored for production but .env.example does not mark it "
            f"[required in prod]; the file a human reads would understate what "
            f"the deployment needs"
        )

    # 5. Every required-in-prod name is accounted for: stored, set by the
    #    deploy, or a literal in the production override.
    for name in sorted(documented - stored - SET_BY_DEPLOY - LITERAL_IN_PROD):
        fails.append(
            f"{name} is marked [required in prod] in .env.example but is neither "
            f"stored, set by deploy.sh, nor a literal in docker-compose.prod.yml"
        )

    # 6. The exemptions must stay true of the artefact, or they are stale
    #    paperwork. A literal that quietly became a ${VAR} again is exactly the
    #    regression this catches.
    for name in sorted(LITERAL_IN_PROD):
        if name in referenced:
            fails.append(
                f"{name} is exempted as a literal in the production override, but "
                f"{bundle.name} interpolates it after all -- so the instance DOES "
                f"need it in its env file and it must be stored"
            )
    for name in sorted(SET_BY_DEPLOY):
        if name not in referenced:
            fails.append(
                f"{name} is exempted as set-by-deploy.sh, but {bundle.name} does "
                f"not interpolate it; the exemption is stale"
            )

    # 7. A derived DSN must not also be generated or prompted independently --
    #    that would reintroduce the two-copies problem deriving them removed.
    text = PARAMS_SH.read_text()
    derived = set(re.findall(r"^\s*\[([A-Z_]+)\]=[A-Z_]+$", text, re.M))
    dblock = re.search(r"^declare -A PARAM_DERIVED_FROM=\((.*?)^\)", text, re.S | re.M)
    derived = set(re.findall(r"\[([A-Z_]+)\]=", dblock.group(1))) if dblock else set()
    gblock = re.search(r"^declare -A PARAM_GENERATOR=\((.*?)^\)", text, re.S | re.M)
    generated = set(re.findall(r"\[([A-Z_]+)\]=", gblock.group(1))) if gblock else set()
    for name in sorted(derived & generated):
        fails.append(
            f"{name} is both derived and generated; one of the two would win "
            f"silently and the DSN could stop matching its password"
        )
    for name in sorted(derived):
        source = re.search(rf"\[{name}\]=([A-Z_]+)", dblock.group(1))
        if source and source.group(1) not in stored:
            fails.append(
                f"{name} is derived from {source.group(1)}, which is not stored"
            )


    # 8. deploy.sh's REQUIRED_PARAMS and params.sh agree.
    #
    #    They are two lists of the same thing, in two files, because the
    #    instance never sees params.sh. A name in params.sh but not in deploy.sh
    #    is stored and never checked for -- the deploy proceeds with a variable
    #    missing from .env and a container refuses to start minutes later. A name
    #    in deploy.sh but not in params.sh is worse: nothing ever puts it in
    #    Parameter Store, so EVERY deploy refuses, including the rollback, and
    #    the message blames the store rather than the list.
    if not DEPLOY_SH.is_file():
        fails.append(f"{DEPLOY_SH} is missing; deploy.sh is what reads these")
    else:
        wanted = params_from_deploy_sh()
        if not wanted:
            fails.append(
                "deploy.sh has no REQUIRED_PARAMS array this script can read; "
                "it must stay a literal `REQUIRED_PARAMS=( ... )` block"
            )
        else:
            expected = stored - LITERAL_IN_PROD
            for name in sorted(expected - wanted):
                fails.append(
                    f"{name} is stored in Parameter Store but deploy.sh does not "
                    f"require it, so a deploy would write a .env without it and "
                    f"the failure would surface as a container refusing to start"
                )
            for name in sorted(wanted - expected):
                fails.append(
                    f"deploy.sh requires {name} but params.sh does not store it, "
                    f"so every deploy -- including a rollback -- would refuse"
                )
    return fails


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    bundle = Path(sys.argv[1])
    if not bundle.is_file():
        sys.exit(f"no such file: {bundle} (run ./scripts/render_deploy_compose.sh)")
    for f in (PARAMS_SH, ENV_EXAMPLE):
        if not f.is_file():
            sys.exit(f"no such file: {f}")

    fails = check(bundle)
    if fails:
        print(f"\n  {len(fails)} problem(s)\n")
        for f in fails:
            print(f"  FAIL  {f}")
        print()
        return 1

    stored, types = params_from_sh()
    secure = sum(1 for n in stored if types[n] == "SecureString")
    print(
        f"  params.sh, .env.example and {bundle.name} agree: "
        f"{len(stored)} parameters ({secure} SecureString, "
        f"{len(stored) - secure} String)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
