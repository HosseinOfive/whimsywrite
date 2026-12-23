#!/usr/bin/env python3
"""Deliver alerts from this host to SNS. One pass per run; the timer is the loop.

    alert-relay.py            one pass: check everything, email what changed
    alert-relay.py --test     send one test email and exit
    alert-relay.py --status   print the current state; send nothing
    alert-relay.py --dry-run  do every check, print what WOULD be sent

── WHY NOT ALERTMANAGER ────────────────────────────────────────────────────
Alertmanager is the obvious answer and it is the wrong one here, for a reason
that is structural rather than aesthetic. To email anything it would need AWS
credentials, and this host deliberately has none to give a container: the
instance role is reachable only from the host itself, because IMDS is launched
with HttpPutResponseHopLimit=1 and a container's packets spend that hop crossing
the Docker bridge. Running Alertmanager would mean either raising the hop limit
-- turning a web bug into an AWS-account bug -- or storing a long-lived access
key in a container, which is the thing the whole OIDC pipeline exists to avoid.

Prometheus still does the part it is good at: it evaluates the rules. This
script only reads /api/v1/alerts and delivers. It also sees four things no
container can: the disk, the memory, whether last night's backup actually
happened, and whether the containers Prometheus is not scraping are alive.

── THE INVARIANT THAT SHAPES EVERYTHING BELOW ──────────────────────────────
A CHECK THAT COULD NOT LOOK NEVER RESOLVES ITS ALERTS. If Prometheus is
unreachable, its firing alerts are not "gone" -- they are unknown, and the
difference is the whole value of the thing. Saying "resolved" when the truth is
"I cannot see" is worse than silence, because it is believed. So a failed check
FREEZES its alerts, and after five minutes raises an alert about itself.

── PYTHON 3.9, STANDARD LIBRARY ONLY ───────────────────────────────────────
Amazon Linux 2023's system Python is 3.9. No `X | Y` unions, no `match`, no
`dict | dict`, no `removeprefix` on anything that might be older. Nothing is
pip-installed on the host: a dependency here would be a thing to maintain on a
machine nobody logs into, and the first time it broke would be the first time
the alerting was needed.
"""
import argparse
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

SF2_ROOT = os.environ.get("SF2_ROOT", "/opt/sf2")
STATE_DIR = os.environ.get("SF2_ALERT_DIR", os.path.join(SF2_ROOT, "alerts"))
STATE_PATH = os.path.join(STATE_DIR, "state.json")
BACKUP_MARKER = os.path.join(SF2_ROOT, "backups", ".last-success")
CURRENT = os.path.join(SF2_ROOT, "current")
REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
TOPIC_NAME = os.environ.get("SF2_ALERT_TOPIC", "sf2-alarms")
# Pinned to "sf2" in production by docker-compose.prod.yml's `name:`, which is
# what makes `up` from a new release directory REPLACE the running stack rather
# than start a second one beside it. Overridable only so the relay can be
# exercised against a development stack, whose project is the directory name --
# the alternative was testing the delivery path with the one check that reads
# Docker stubbed out, which is the half most likely to be wrong.
COMPOSE_PROJECT = os.environ.get("SF2_COMPOSE_PROJECT", "sf2")
ONE_SHOT = "migrate"

# Thresholds. Each pairs a trigger with a HOLD: how long the condition must
# persist before anything is sent. Nothing here is urgent enough to beat a
# transient, and a deploy restarts fourteen containers.
HOLD_CONTAINERS = 300        # 5 min -- longer than any deploy's restart window
HOLD_HOST = 600              # 10 min -- disk and memory both wobble
HOLD_SITE = 180              # 3 min
HOLD_BLIND = 300             # 5 min before "I cannot see" is itself an alert

DISK_PCT_FIRE = 85
DISK_PCT_CLEAR = 80          # HYSTERESIS: see mark()
MEM_AVAIL_MB = 120
SWAP_PCT = 75
BACKUP_MAX_AGE = 26 * 3600   # the timer is nightly with 5 minutes of jitter
CERT_MIN_DAYS = 7

REMINDER_AFTER = 24 * 3600   # re-send a still-firing alert once a day
HEARTBEAT_EVERY = 240        # ~4 minutes, against a 5-minute CloudWatch period

SUBJECT_MAX = 100            # SNS's limit, and it is a hard one

PROM_TIMEOUT = 10
SITE_TIMEOUT = 10
AWS_TIMEOUT = 20


def now():
    return int(time.time())


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(cmd, timeout=15, check=False):
    """Run a command, returning (rc, stdout, stderr). Never raises on failure."""
    try:
        p = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, universal_newlines=True,
        )
        if check and p.returncode != 0:
            raise RuntimeError(p.stderr.strip() or "exit %d" % p.returncode)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timed out after %ds" % timeout
    except OSError as exc:
        return 127, "", str(exc)


# ───────────────────────── state ────────────────────────────────────────────
#
# {"alerts": {key: {"since": ts, "firing_since": ts|null, "notified_at": ts|null,
#                   "summary": str, "detail": str, "severity": str}},
#  "checks": {name: {"failing_since": ts|null}},
#  "last_heartbeat": ts, "last_pass": ts}
#
# WRITTEN ONLY AFTER A SUCCESSFUL PUBLISH, which is the point: if SNS is
# unreachable the state is left as it was, so the next pass computes the same
# change and tries again. State saved first would mean one failed API call
# silently swallowing an alert forever.

def load_state():
    try:
        with open(STATE_PATH) as fh:
            s = json.load(fh)
    except (IOError, OSError, ValueError):
        s = {}
    s.setdefault("alerts", {})
    s.setdefault("checks", {})
    s.setdefault("last_heartbeat", 0)
    s.setdefault("last_pass", 0)
    return s


def save_state(state):
    """Atomic: write a temp file in the same directory, then rename over."""
    try:
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    except OSError:
        pass
    tmp = STATE_PATH + ".tmp"
    old = os.umask(0o077)
    try:
        with open(tmp, "w") as fh:
            json.dump(state, fh, indent=1, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.rename(tmp, STATE_PATH)
    finally:
        os.umask(old)


# ───────────────────────── one pass's findings ───────────────────────────────

class Pass(object):
    """What this pass saw. Keys are stable strings; one key is one alert."""

    def __init__(self, state):
        self.state = state
        self.found = {}       # key -> (severity, summary, detail)
        self.failed = {}      # check name -> why it could not look
        self.ok_checks = []   # checks that ran

    def mark(self, key, severity, summary, detail):
        self.found[key] = (severity, summary, detail)

    def check_failed(self, name, why):
        self.failed[name] = why

    def check_ok(self, name):
        self.ok_checks.append(name)


# ───────────────────────── 1. Prometheus ─────────────────────────────────────

def prometheus_url():
    """Prometheus publishes NO port -- Phase 9 removed it, and the gateway proxy
    is the only way in from outside. So find the container's address on the
    docker network. `docker inspect` is the one tool that can answer this, and
    it is also how we learn the container is gone."""
    rc, out, err = run(["docker", "inspect", "-f",
                        "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}",
                        "%s-prometheus-1" % COMPOSE_PROJECT])
    if rc != 0:
        raise RuntimeError("docker inspect prometheus: %s" % (err.strip() or rc))
    ips = [x for x in out.split() if x]
    if not ips:
        raise RuntimeError("the prometheus container has no IP address "
                           "(is it running?)")
    return "http://%s:9090" % ips[0]


def get_json(url, timeout):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def check_prometheus(p):
    name = "prometheus"
    try:
        base = prometheus_url()
        alerts = get_json(base + "/api/v1/alerts", PROM_TIMEOUT)
        rules = get_json(base + "/api/v1/rules", PROM_TIMEOUT)
    except Exception as exc:                      # noqa: BLE001 -- see below
        # Deliberately broad. Every failure here means the same thing to this
        # script -- "I could not look" -- and enumerating urllib's, json's and
        # subprocess's exception types would add a way to crash the relay
        # without adding a way to act differently.
        p.check_failed(name, "%s: %s" % (type(exc).__name__, exc))
        return

    loaded = 0
    for group in (rules.get("data", {}) or {}).get("groups", []) or []:
        for rule in group.get("rules", []) or []:
            if rule.get("type") == "alerting":
                loaded += 1
    if loaded == 0:
        # ZERO RULES IS A FAULT, not quiet. Prometheus loads a rule file it
        # cannot parse as zero rules and starts cleanly, so "nothing is firing"
        # and "nothing can fire" look identical from here. This is the only
        # place that difference is visible.
        p.mark("prometheus:no_rules", "critical",
               "Prometheus has loaded no alerting rules",
               "The API reports 0 alerting rules, so no application alert can "
               "ever fire. The rules are baked into the image and checked by "
               "promtool at build time, so this most likely means an older "
               "image is running. Check: docker compose ps prometheus")
        p.check_ok(name)
        return

    firing = 0
    for a in (alerts.get("data", {}) or {}).get("alerts", []) or []:
        if a.get("state") != "firing":
            continue
        firing += 1
        labels = a.get("labels", {}) or {}
        ann = a.get("annotations", {}) or {}
        alertname = labels.get("alertname", "unknown")
        # The key must include the alert's own labels, or two instances of
        # EssentialDependencyFailing for different dependencies would collapse
        # into one and the second would never be reported.
        extra = ",".join("%s=%s" % (k, v) for k, v in sorted(labels.items())
                         if k not in ("alertname", "severity"))
        key = "prom:%s%s" % (alertname, ("[" + extra + "]") if extra else "")
        p.mark(key, labels.get("severity", "warning"),
               ann.get("summary") or alertname,
               ann.get("description") or "No description on this rule.")
    p.check_ok(name)
    return firing, loaded


# ───────────────────────── 2. containers ─────────────────────────────────────

def expected_services():
    """The services the LIVE RELEASE declares, read from its own compose file.

    Not a list written here: a hard-coded list goes stale the moment a service
    is added, and -- worse -- cannot notice one being REMOVED, which is the
    failure this check exists for. `docker compose config --services` is asked
    rather than parsed, so the answer comes from the same merge Compose used."""
    target = os.path.realpath(CURRENT)
    compose = os.path.join(target, "docker-compose.yml")
    if not os.path.isfile(compose):
        raise RuntimeError("no compose file at %s" % compose)
    rc, out, err = run(["docker", "compose", "-f", compose, "config",
                        "--services"], timeout=30)
    if rc != 0:
        raise RuntimeError("docker compose config: %s" % (err.strip() or rc))
    names = sorted(x.strip() for x in out.splitlines() if x.strip())
    if not names:
        raise RuntimeError("the compose file declares no services")
    return [n for n in names if n != ONE_SHOT]


def container_states():
    """service -> (status, health) for the running project."""
    rc, out, err = run(["docker", "ps", "-a", "--filter",
                        "label=com.docker.compose.project=%s" % COMPOSE_PROJECT,
                        "--format", "{{.Label \"com.docker.compose.service\"}}\t"
                                    "{{.State}}\t{{.Status}}"], timeout=30)
    if rc != 0:
        raise RuntimeError("docker ps: %s" % (err.strip() or rc))
    states = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3 or not parts[0]:
            continue
        svc, state, status = parts[0], parts[1], parts[2]
        health = ""
        m = re.search(r"\((healthy|unhealthy|health: starting)\)", status)
        if m:
            health = m.group(1)
        states[svc] = (state, health)
    return states


def check_containers(p):
    name = "containers"
    try:
        expected = expected_services()
        states = container_states()
    except Exception as exc:                      # noqa: BLE001
        p.check_failed(name, "%s: %s" % (type(exc).__name__, exc))
        return

    for svc in expected:
        if svc not in states:
            p.mark("container:%s" % svc, "critical",
                   "Container %s does not exist" % svc,
                   "The live release declares %s but no container for it is "
                   "present, so it was never started or has been removed. "
                   "Check: docker compose -f %s/docker-compose.yml --env-file "
                   "%s/.env ps -a" % (svc, CURRENT, CURRENT))
            continue
        state, health = states[svc]
        if state != "running":
            p.mark("container:%s" % svc, "critical",
                   "Container %s is %s" % (svc, state),
                   "%s is not running. Check: docker compose -f "
                   "%s/docker-compose.yml --env-file %s/.env logs --tail 100 %s"
                   % (svc, CURRENT, CURRENT, svc))
        elif health == "unhealthy":
            p.mark("container:%s" % svc, "critical",
                   "Container %s is running but unhealthy" % svc,
                   "%s answers Docker's healthcheck with a failure. It is up, "
                   "so the symptom a reader sees may be slowness rather than an "
                   "error. Check: docker compose -f %s/docker-compose.yml "
                   "--env-file %s/.env logs --tail 100 %s"
                   % (svc, CURRENT, CURRENT, svc))
    p.check_ok(name)


# ───────────────────────── 3. the host ───────────────────────────────────────

def check_host(p):
    name = "host"
    try:
        st = os.statvfs("/")
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used_pct = int(round(100.0 * (total - free) / total)) if total else 0

        mem = {}
        with open("/proc/meminfo") as fh:
            for line in fh:
                k, _, rest = line.partition(":")
                mem[k] = int(rest.split()[0])      # kB
    except Exception as exc:                      # noqa: BLE001
        p.check_failed(name, "%s: %s" % (type(exc).__name__, exc))
        return

    # HYSTERESIS, and it is the reason there are two numbers. A single
    # threshold on a disk sitting at 85% produces an alert and a resolution
    # every time a log rotates. Fire at 85, clear only below 80: once this
    # alert exists it keeps existing until something is actually deleted.
    prior = p.state["alerts"].get("disk:root")
    firing_now = used_pct >= DISK_PCT_FIRE
    if prior is not None and used_pct >= DISK_PCT_CLEAR:
        firing_now = True
    if firing_now:
        p.mark("disk:root", "critical",
               "Root filesystem is %d%% full" % used_pct,
               "Postgres' volume, every Docker image and the narration cache "
               "all live here, and Postgres stops accepting writes when it "
               "fills. %.1f GB free of %.1f GB. Check: du -shx /var/lib/docker "
               "/opt/sf2 2>/dev/null | sort -h"
               % (free / 1e9, total / 1e9))

    avail_mb = mem.get("MemAvailable", 0) // 1024
    swap_total = mem.get("SwapTotal", 0)
    swap_free = mem.get("SwapFree", 0)
    swap_pct = int(round(100.0 * (swap_total - swap_free) / swap_total)) \
        if swap_total else 0
    # MemAvailable, not MemFree: on a host running sixteen containers MemFree is
    # near zero at all times because the kernel uses the rest as page cache.
    # Alerting on MemFree would fire on a perfectly healthy t3.small forever.
    if avail_mb < MEM_AVAIL_MB or (swap_total and swap_pct > SWAP_PCT):
        p.mark("mem:pressure", "warning",
               "Memory pressure: %d MB available, swap %d%% used"
               % (avail_mb, swap_pct),
               "A t3.small has 2 GB for sixteen containers, so the first "
               "symptom of running out is the OOM killer taking one -- "
               "usually Postgres, because it is the largest. Check: "
               "docker stats --no-stream")
    p.check_ok(name)


# ───────────────────────── 4. the backup ─────────────────────────────────────

def check_backup(p):
    name = "backup"
    rc, out, err = run(["systemctl", "show", "sf2-backup.service",
                        "--property=Result", "--property=ExecMainStatus"],
                       timeout=15)
    if rc != 0:
        p.check_failed(name, "systemctl show: %s" % (err.strip() or rc))
        return
    props = {}
    for line in out.splitlines():
        k, _, v = line.partition("=")
        props[k] = v
    result = props.get("Result", "")
    if result and result != "success":
        p.mark("backup:unit", "critical",
               "The nightly backup unit last finished with result=%s" % result,
               "No new backup reached S3, and the only copy of the database is "
               "on this one instance's disk. Check: journalctl -u "
               "sf2-backup.service -n 50")

    # THE MARKER IS WRITTEN AFTER S3 CONFIRMS THE UPLOAD SIZE, so its mtime is
    # the last time a backup was PROVEN, not the last time one was attempted.
    # A unit that exits 0 having uploaded a valid, empty gzip would satisfy
    # `Result=success` and not this.
    if not os.path.exists(BACKUP_MARKER):
        # Not an alert on a fresh host: deploy.sh starts one backup when the
        # marker is missing, and until it finishes there is nothing to say.
        p.check_ok(name)
        return
    age = now() - int(os.path.getmtime(BACKUP_MARKER))
    if age > BACKUP_MAX_AGE:
        p.mark("backup:stale", "critical",
               "No proven backup for %d hours" % (age // 3600),
               "The last verified upload was %s. The timer is nightly, so more "
               "than 26 hours means a run was missed or failed silently. This "
               "is the only alert here whose failure is both invisible and "
               "unrecoverable. Check: systemctl list-timers sf2-backup.timer "
               "and journalctl -u sf2-backup.service -n 50"
               % iso(int(os.path.getmtime(BACKUP_MARKER))))
    p.check_ok(name)


# ───────────────────────── 5. the site ───────────────────────────────────────

def check_site(p):
    name = "site"
    domain = os.environ.get("SITE_DOMAIN", "")
    if not domain:
        # Read it out of the live release's .env rather than requiring it in
        # the unit, so one file owns it.
        try:
            with open(os.path.join(os.path.realpath(CURRENT), ".env")) as fh:
                for line in fh:
                    if line.startswith("SITE_DOMAIN="):
                        domain = line.split("=", 1)[1].strip().strip('"')
                        break
        except (IOError, OSError) as exc:
            p.check_failed(name, "cannot read SITE_DOMAIN: %s" % exc)
            return
    if not domain:
        p.check_failed(name, "SITE_DOMAIN is not set anywhere I can read")
        return

    # END TO END, THROUGH CADDY AND THE PUBLIC NAME. Every other check here
    # looks at a part; this one asks the question a reader asks. It goes to
    # /api/db-test because that one request traverses Caddy, Next's rewrite, the
    # gateway and Postgres -- four of the five things that can be broken.
    url = "https://%s/api/db-test" % domain
    try:
        with urllib.request.urlopen(url, timeout=SITE_TIMEOUT) as resp:
            body = resp.read(4096).decode("utf-8", "replace")
        if "connected" not in body:
            p.mark("site:db", "critical",
                   "The site is up but not reporting a database connection",
                   "GET %s returned HTTP %d without 'connected' in the body, so "
                   "readers can load pages but nothing can be saved or read. "
                   "Check: docker compose -f %s/docker-compose.yml --env-file "
                   "%s/.env logs --tail 100 api db"
                   % (url, resp.getcode(), CURRENT, CURRENT))
    except Exception as exc:                      # noqa: BLE001
        # A SITE THAT DOES NOT ANSWER IS AN ALERT, NOT A FAILED CHECK, and the
        # distinction is the one judgement call in this file. Everywhere else
        # "I could not look" means the relay is blind. Here, not being able to
        # reach the site IS the finding -- it is exactly what a reader would
        # experience. Freezing instead would mean the total outage is the one
        # thing never reported.
        p.mark("site:down", "critical",
               "The site did not answer: %s" % type(exc).__name__,
               "GET %s failed with %s. If Caddy is up this is the application; "
               "if not, it is TLS or the edge. Check: docker compose -f "
               "%s/docker-compose.yml --env-file %s/.env ps -a"
               % (url, exc, CURRENT, CURRENT))
        p.check_ok(name)
        return

    # The certificate. Caddy renews at 2/3 of the lifetime, so under 7 days
    # means renewal has been failing for weeks -- and the failure is invisible
    # until the morning every browser refuses the site outright.
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((domain, 443), timeout=SITE_TIMEOUT) as sock:
            with ctx.wrap_socket(sock, server_hostname=domain) as tls:
                not_after = tls.getpeercert()["notAfter"]
        expires = time.mktime(time.strptime(not_after, "%b %d %H:%M:%S %Y %Z"))
        days = int((expires - time.time()) // 86400)
        if days < CERT_MIN_DAYS:
            p.mark("site:cert", "critical",
                   "The TLS certificate expires in %d days" % days,
                   "Caddy renews automatically at two thirds of the lifetime, "
                   "so fewer than %d days left means renewal has been failing "
                   "for weeks. When it expires every browser refuses the site. "
                   "Check: docker compose -f %s/docker-compose.yml --env-file "
                   "%s/.env logs --tail 200 caddy"
                   % (CERT_MIN_DAYS, CURRENT, CURRENT))
    except Exception as exc:                      # noqa: BLE001
        p.check_failed("site_cert", "%s: %s" % (type(exc).__name__, exc))
    p.check_ok(name)


# ───────────────────────── SNS and CloudWatch ────────────────────────────────

def topic_arn():
    rc, out, err = run(["aws", "sts", "get-caller-identity",
                        "--query", "Account", "--output", "text"],
                       timeout=AWS_TIMEOUT)
    if rc != 0:
        raise RuntimeError("sts get-caller-identity: %s" % (err.strip() or rc))
    account = out.strip()
    if not re.match(r"^\d{12}$", account):
        raise RuntimeError("account id looks wrong: %r" % account)
    return "arn:aws:sns:%s:%s:%s" % (REGION, account, TOPIC_NAME)


def clean_subject(text):
    """SNS subjects: at most 100 characters, printable ASCII, no newlines.

    A rejected Publish is a dropped alert, and the thing most likely to carry a
    newline or a non-ASCII character is an exception message quoted from a
    dependency -- which is to say, exactly the text in the alerts that matter
    most. So this is not cosmetic. Truncation keeps the first 97 characters and
    marks the cut, because the summary's useful half is the front.
    """
    text = re.sub(r"\s+", " ", text).strip()
    text = "".join(c if 32 <= ord(c) < 127 else "?" for c in text)
    if not text:
        text = "sf2 alert"
    if len(text) > SUBJECT_MAX:
        text = text[:SUBJECT_MAX - 3] + "..."
    return text


def publish(arn, subject, body, dry_run=False):
    if dry_run:
        print("--- WOULD PUBLISH to %s" % arn)
        print("--- Subject: %s" % subject)
        print(body)
        return
    # The body goes on STDIN, not on the command line: a message quoting an
    # exception could be long, and an argument list is visible in `ps` to every
    # process on the host.
    p = subprocess.run(
        ["aws", "sns", "publish", "--topic-arn", arn,
         "--subject", subject, "--message", "file:///dev/stdin",
         "--region", REGION, "--output", "text"],
        input=body, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=AWS_TIMEOUT, universal_newlines=True,
    )
    if p.returncode != 0:
        raise RuntimeError("sns publish: %s" % (p.stderr.strip() or p.returncode))


def heartbeat(dry_run=False):
    """One data point, so a CloudWatch alarm can notice the relay itself dying.

    EVERY OTHER ALERT HERE DEPENDS ON THIS SCRIPT RUNNING. If the timer is
    masked, the unit fails to start, or the host is wedged, the result is
    perfect silence -- which is also what a healthy site looks like. The only
    way out of that is a signal whose ABSENCE is the alarm, and CloudWatch's
    `--treat-missing-data breaching` is exactly that.
    """
    if dry_run:
        print("--- WOULD put sf2/AlertRelayHeartbeat = 1")
        return
    rc, _, err = run(["aws", "cloudwatch", "put-metric-data",
                      "--namespace", "sf2",
                      "--metric-name", "AlertRelayHeartbeat",
                      "--value", "1", "--unit", "Count",
                      "--region", REGION], timeout=AWS_TIMEOUT)
    if rc != 0:
        raise RuntimeError("put-metric-data: %s" % (err.strip() or rc))


# ───────────────────────── the pass ──────────────────────────────────────────

def reconcile(p, state, t):
    """Fold this pass into the state and return (new, resolved, reminders).

    Three rules, and the second is the one that makes this script worth
    trusting:

      1  A finding must HOLD before it is reported. Everything transient --
         a deploy, a log rotation, one slow scrape -- dies in the hold.
      2  An alert belonging to a check THAT COULD NOT LOOK is frozen: not
         reported as resolved, not reminded about, left exactly as it was.
      3  A check that has been blind for HOLD_BLIND raises an alert of its own,
         so "the relay cannot see Prometheus" is itself reportable.
    """
    blind = {}
    for name, why in sorted(p.failed.items()):
        rec = state["checks"].setdefault(name, {"failing_since": None})
        if rec.get("failing_since") is None:
            rec["failing_since"] = t
        if t - rec["failing_since"] >= HOLD_BLIND:
            blind[name] = why
    for name in p.ok_checks:
        state["checks"].setdefault(name, {})["failing_since"] = None

    for name, why in sorted(blind.items()):
        p.mark("blind:%s" % name, "critical",
               "The alert relay cannot check '%s'" % name,
               "This check has been failing for over %d minutes, so any alert "
               "it would raise is unknown rather than absent, and its existing "
               "alerts are FROZEN rather than resolved. Last error: %s. Check: "
               "journalctl -u sf2-alerts.service -n 50"
               % (HOLD_BLIND // 60, why))

    # Which alert keys are owned by a check that could not look this pass.
    frozen_prefixes = []
    if "prometheus" in p.failed:
        frozen_prefixes.append("prom:")
    if "containers" in p.failed:
        frozen_prefixes.append("container:")
    if "host" in p.failed:
        frozen_prefixes.extend(["disk:", "mem:"])
    if "backup" in p.failed:
        frozen_prefixes.append("backup:")
    if "site" in p.failed:
        frozen_prefixes.append("site:")

    def is_frozen(key):
        for prefix in frozen_prefixes:
            if key.startswith(prefix):
                return True
        return False

    hold_for = {"container:": HOLD_CONTAINERS, "disk:": HOLD_HOST,
                "mem:": HOLD_HOST, "site:": HOLD_SITE}

    def hold(key):
        for prefix, secs in hold_for.items():
            if key.startswith(prefix):
                return secs
        # Prometheus rules carry their own `for:` and keep_firing_for, and the
        # backup check reads a timestamp rather than an instant: holding either
        # again here would double the delay for no gain.
        return 0

    new, reminders = [], []
    for key in sorted(p.found):
        severity, summary, detail = p.found[key]
        rec = state["alerts"].get(key)
        if rec is None:
            rec = {"since": t, "firing_since": None, "notified_at": None}
            state["alerts"][key] = rec
        rec["severity"], rec["summary"], rec["detail"] = severity, summary, detail
        if t - rec["since"] < hold(key):
            continue
        if rec["firing_since"] is None:
            rec["firing_since"] = t
        if rec["notified_at"] is None:
            new.append(key)
        elif t - rec["notified_at"] >= REMINDER_AFTER:
            reminders.append(key)

    resolved = []
    for key in sorted(list(state["alerts"])):
        if key in p.found or is_frozen(key):
            continue
        rec = state["alerts"][key]
        if rec.get("notified_at"):
            resolved.append(key)
        else:
            # Never reported, so there is nothing to resolve: it held for a
            # while and went away, which is what the hold is for.
            del state["alerts"][key]
    return new, resolved, reminders


def compose_email(state, new, resolved, reminders, t):
    """ONE EMAIL PER PASS, however many things changed.

    Five containers dying together is one event to a human and five alerts to a
    rule engine. Sending five emails at 3am for one power failure is how an
    inbox filter gets written, and after that the sixth email -- the one about
    something else -- is never read either.
    """
    worst = "info"
    order = {"critical": 3, "warning": 2, "info": 1}
    for key in new + reminders:
        sev = state["alerts"][key].get("severity", "warning")
        if order.get(sev, 0) > order.get(worst, 0):
            worst = sev

    bits = []
    if new:
        bits.append("%d new" % len(new))
    if resolved:
        bits.append("%d resolved" % len(resolved))
    if reminders:
        bits.append("%d still firing" % len(reminders))
    headline = ", ".join(bits)

    if len(new) == 1 and not resolved and not reminders:
        subject = "sf2 %s: %s" % (worst.upper(),
                                 state["alerts"][new[0]]["summary"])
    elif not new and len(resolved) == 1 and not reminders:
        subject = "sf2 RESOLVED: %s" % resolved[0]
    else:
        subject = "sf2 %s: %s" % (worst.upper(), headline)

    lines = ["WhimsyWrite production alert relay",
             "host %s, %s" % (socket.gethostname(), iso(t)), ""]
    for label, keys in (("NEW", new), ("STILL FIRING", reminders)):
        if not keys:
            continue
        lines.append("=== %s ===" % label)
        for key in keys:
            rec = state["alerts"][key]
            since = rec.get("firing_since") or rec.get("since") or t
            lines.append("")
            lines.append("[%s] %s" % (rec.get("severity", "?").upper(),
                                      rec.get("summary", key)))
            lines.append("  key:   %s" % key)
            lines.append("  since: %s" % iso(since))
            lines.append("  %s" % rec.get("detail", ""))
        lines.append("")
    if resolved:
        lines.append("=== RESOLVED ===")
        for key in resolved:
            rec = state["alerts"][key]
            lines.append("  %s  (%s)" % (key, rec.get("summary", "")))
        lines.append("")
    lines.append("Open a shell:")
    lines.append("  aws ssm start-session --target <instance-id> --region %s"
                 % REGION)
    lines.append("  sudo -i; cd %s" % CURRENT)
    lines.append("")
    lines.append("Relay state: %s --status" % os.path.abspath(sys.argv[0]))
    lines.append("")
    return clean_subject(subject), "\n".join(lines)


def one_pass(dry_run=False):
    state = load_state()
    t = now()
    p = Pass(state)
    check_prometheus(p)
    check_containers(p)
    check_host(p)
    check_backup(p)
    check_site(p)

    new, resolved, reminders = reconcile(p, state, t)

    if not (new or resolved or reminders):
        # Nothing to say. The heartbeat still goes, because "quiet" must be
        # distinguishable from "dead" -- that is its entire purpose.
        if t - state.get("last_heartbeat", 0) >= HEARTBEAT_EVERY:
            try:
                heartbeat(dry_run)
                state["last_heartbeat"] = t
            except Exception as exc:              # noqa: BLE001
                print("heartbeat failed: %s" % exc, file=sys.stderr)
                return 1
        state["last_pass"] = t
        if not dry_run:
            save_state(state)
        print("no change (%d alerts firing, %d checks blind)"
              % (len([k for k, v in state["alerts"].items()
                      if v.get("notified_at")]), len(p.failed)))
        return 0

    subject, body = compose_email(state, new, resolved, reminders, t)
    try:
        arn = topic_arn()
        publish(arn, subject, body, dry_run)
    except Exception as exc:                      # noqa: BLE001
        # STATE IS NOT SAVED, so the next pass computes the same change and
        # tries again, and NO HEARTBEAT IS SENT, so a relay that can reach
        # nothing eventually trips the CloudWatch alarm instead of looking
        # healthy while swallowing every alert.
        print("PUBLISH FAILED, state not saved, will retry: %s" % exc,
              file=sys.stderr)
        return 1

    for key in new + reminders:
        state["alerts"][key]["notified_at"] = t
    for key in resolved:
        state["alerts"].pop(key, None)

    if t - state.get("last_heartbeat", 0) >= HEARTBEAT_EVERY:
        try:
            heartbeat(dry_run)
            state["last_heartbeat"] = t
        except Exception as exc:                  # noqa: BLE001
            print("heartbeat failed: %s" % exc, file=sys.stderr)
    state["last_pass"] = t
    if not dry_run:
        save_state(state)
    print("sent: %s" % subject)
    return 0


def send_test(dry_run=False):
    t = now()
    subject = clean_subject("sf2 TEST: the alert relay can reach SNS")
    body = "\n".join([
        "This is a test message from the WhimsyWrite alert relay.",
        "",
        "host %s, %s" % (socket.gethostname(), iso(t)),
        "",
        "If you are reading this, the instance role can publish to the topic "
        "and the subscription is confirmed. Nothing is wrong.",
        "",
        "Current state: %s --status" % os.path.abspath(sys.argv[0]),
    ])
    arn = topic_arn()
    publish(arn, subject, body, dry_run)
    print("sent: %s" % subject)
    return 0


def show_status():
    state = load_state()
    print("state:      %s" % STATE_PATH)
    print("last pass:  %s" % (iso(state["last_pass"]) if state["last_pass"]
                              else "never"))
    print("heartbeat:  %s" % (iso(state["last_heartbeat"])
                              if state["last_heartbeat"] else "never"))
    alerts = state["alerts"]
    if not alerts:
        print("alerts:     none")
    else:
        print("alerts:     %d" % len(alerts))
        for key in sorted(alerts):
            rec = alerts[key]
            print("  %-44s %-8s %s" % (
                key, rec.get("severity", "?"),
                "notified " + iso(rec["notified_at"]) if rec.get("notified_at")
                else "held since " + iso(rec.get("since", 0))))
    blind = {k: v for k, v in state["checks"].items()
             if v.get("failing_since")}
    print("blind:      %s" % (", ".join(sorted(blind)) if blind else "none"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--test", action="store_true",
                    help="send one test email and exit")
    ap.add_argument("--status", action="store_true",
                    help="print the current state; send nothing")
    ap.add_argument("--dry-run", action="store_true",
                    help="run every check, print what would be sent")
    args = ap.parse_args(argv)

    if args.status:
        return show_status()
    if not shutil.which("aws") and not args.dry_run:
        print("alert-relay: no `aws` on PATH", file=sys.stderr)
        return 1
    if args.test:
        return send_test(args.dry_run)
    return one_pass(args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
