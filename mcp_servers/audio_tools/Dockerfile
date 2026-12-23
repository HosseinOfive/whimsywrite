# Pinned by DIGEST, with the tag in the comment. `python:3.12-slim` is a moving
# target -- it is Debian 13 (trixie) today and was bookworm a while ago -- so a
# bare tag means every build gets whatever it meant that morning and nothing
# records which. That is the opposite of the discipline one layer out, where our
# own images are tagged by immutable commit sha precisely so a deploy says what
# it runs. A digest makes a base bump a reviewable line in a diff instead of an
# invisible event; Dependabot proposes the bump (.github/dependabot.yml).
#
# python:3.12-slim
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

# Security updates for the OS packages, at build time.
#
# THE TRADE-OFF, stated because it is real: this makes the build less
# byte-reproducible. Two builds of the same commit on different days can install
# different package versions, so the image is no longer a pure function of the
# Dockerfile. What makes that acceptable here is the layer above -- the PUSHED
# image is immutable and tagged by commit sha, ECR tag mutability is IMMUTABLE,
# and the instance pulls by that tag. So a deploy is still exactly pinned to one
# set of bytes; it is the *rebuild* that may differ, not the artefact.
#
# Why this rather than only bumping the digest: ECR's scan found the findings in
# the base layer, and a digest bump only helps once the upstream image has
# rebuilt with the fixed packages, which lags the distribution by days or weeks.
# `apt-get upgrade` closes that window on the packages Debian has already fixed.
# It is NOT a blanket substitute -- the digest pin is what keeps the base
# current and reviewable, and this only patches what sits on top of it.
#
# One layer, and it invalidates exactly when the digest above changes, which is
# when it should re-run.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# spend_caps.py is the twin of gateway/services/spend_caps.py; see either file.
COPY main.py metrics.py fake.py spend_caps.py ./


ENV MCP_HOST=0.0.0.0 \
    MCP_PORT=9004
EXPOSE 9004

CMD ["python", "main.py"]