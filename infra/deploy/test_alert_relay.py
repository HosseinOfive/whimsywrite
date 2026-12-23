#!/usr/bin/env python3
"""Tests for alert-relay.py. Standard library only; no network, no AWS, no root.

    python3 infra/deploy/test_alert_relay.py        # or -v for each assertion

── WHAT IS WORTH TESTING HERE ──────────────────────────────────────────────
Not "does it detect a full disk" -- that is one comparison. The behaviour worth
pinning is what the relay does ABOUT what it found, because every one of those
rules exists to stop a specific way an alerting system becomes useless:

  a hold before anything is sent        or a deploy emails fourteen times
  one email per pass                   or one power cut emails sixteen times
  a reminder after 24h, never sooner    or the inbox filter gets written
  a failed check FREEZES its alerts     or "I cannot see" is read as "resolved"
  a failed publish saves no state        or one lost API call eats an alert
  no heartbeat when publishing fails     or a blind relay looks healthy

The clock is injected, so a 24-hour reminder is tested in microseconds rather
than approximated with a shorter constant that no longer tests the constant.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
VERBOSE = "-v" in sys.argv

_spec = importlib.util.spec_from_file_location(
    "alert_relay", os.path.join(HERE, "alert-relay.py"))
relay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(relay)

PASSED = []
FAILED = []


def ok(label, condition, detail=""):
    if condition:
        PASSED.append(label)
        if VERBOSE:
            print("    ok    %s" % label)
    else:
        FAILED.append(label)
        print("    FAIL  %s%s" % (label, ("  (%s)" % detail) if detail else ""))


def eq(label, got, want):
    ok(label, got == want, "got %r, want %r" % (got, want))


class Harness(object):
    """A relay with an injected clock, a temp state file and a recording SNS."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="relay-test-")
        self.t = 1_700_000_000
        self.sent = []
        self.beats = []
        self.publish_fails = False
        self.findings = {}        # key -> (severity, summary, detail)
        self.failed_checks = {}   # check name -> why
        self.ok_checks = ["prometheus", "containers", "host", "backup", "site"]

        self._saved = {}
        for name in ("STATE_DIR", "STATE_PATH", "now", "topic_arn", "publish",
                     "heartbeat", "check_prometheus", "check_containers",
                     "check_host", "check_backup", "check_site"):
            self._saved[name] = getattr(relay, name)

        relay.STATE_DIR = self.dir
        relay.STATE_PATH = os.path.join(self.dir, "state.json")
        relay.now = lambda: self.t
        relay.topic_arn = lambda: "arn:aws:sns:us-east-1:123456789012:sf2-alarms"
        relay.publish = self._publish
        relay.heartbeat = self._heartbeat
        for name in ("check_prometheus", "check_containers", "check_host",
                     "check_backup", "check_site"):
            setattr(relay, name, self._make_check(name.replace("check_", "")))

    def _make_check(self, which):
        def check(p):
            if which in self.failed_checks:
                p.check_failed(which, self.failed_checks[which])
                return
            if which in self.ok_checks:
                p.check_ok(which)
            for key, (sev, summ, det) in self.findings.items():
                if key.split(":")[0] in _OWNER.get(which, ()):
                    p.mark(key, sev, summ, det)
        return check

    def _publish(self, arn, subject, body, dry_run=False):
        if self.publish_fails:
            raise RuntimeError("sns publish: AccessDenied (stubbed)")
        self.sent.append((subject, body))

    def _heartbeat(self, dry_run=False):
        self.beats.append(self.t)

    def tick(self, seconds):
        self.t += seconds

    def run(self):
        return relay.one_pass()

    def state(self):
        try:
            with open(relay.STATE_PATH) as fh:
                return json.load(fh)
        except (IOError, OSError, ValueError):
            return None

    def close(self):
        for name, value in self._saved.items():
            setattr(relay, name, value)
        shutil.rmtree(self.dir, ignore_errors=True)


class Sandbox(object):
    """A temp dir and a temp state path, and NOTHING stubbed.

    Deliberately not the Harness: that one replaces all five check functions,
    so a test using it to exercise a real check would silently be testing the
    stub -- which is how the first version of test_missing_container_caught
    passed nothing at all.
    """

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="relay-sandbox-")
        self._saved = {}
        for name in ("STATE_DIR", "STATE_PATH", "now", "run", "CURRENT",
                     "BACKUP_MARKER", "prometheus_url", "get_json"):
            self._saved[name] = getattr(relay, name)
        relay.STATE_DIR = self.dir
        relay.STATE_PATH = os.path.join(self.dir, "state.json")
        self.t = 1_700_000_000
        relay.now = lambda: self.t

    def close(self):
        for name, value in self._saved.items():
            setattr(relay, name, value)
        shutil.rmtree(self.dir, ignore_errors=True)


# Which key prefixes each check owns -- mirrors reconcile()'s frozen_prefixes,
# so the stub checks report findings through the same ownership the real ones do.
_OWNER = {
    "prometheus": ("prom", "blind"),
    "containers": ("container",),
    "host": ("disk", "mem"),
    "backup": ("backup",),
    "site": ("site",),
}


# ── 1. the subject rules ────────────────────────────────────────────────────
# A rejected Publish is a DROPPED ALERT, and the text most likely to carry a
# newline or a non-ASCII byte is an exception quoted from a dependency -- which
# is to say, exactly the alerts that matter most.
def test_subject_rules():
    print("  subject: <=100 printable ASCII characters, no newlines")
    s = relay.clean_subject("a\nb\tc   d")
    eq("newlines and tabs collapse to single spaces", s, "a b c d")
    ok("no newline survives", "\n" not in s)

    s = relay.clean_subject("caf\u00e9 \u2014 na\u00efve \u2713")
    ok("non-ASCII is replaced, not dropped", s == "caf? ? na?ve ?", s)
    ok("every character is printable ASCII",
       all(32 <= ord(c) < 127 for c in s))

    long = relay.clean_subject("x" * 500)
    eq("a long subject is cut to exactly 100", len(long), 100)
    ok("and the cut is marked", long.endswith("..."))
    ok("the front is kept, not the back", long.startswith("xxx"))

    eq("an empty subject becomes something sendable",
       relay.clean_subject("   \n  "), "sf2 alert")

    # The real path: a summary built from an exception message.
    s = relay.clean_subject(
        "sf2 CRITICAL: Container api is running but unhealthy\n"
        "ConnectionError: [Errno 111] Connection refused")
    ok("a two-line summary is one line", "\n" not in s and len(s) <= 100)


# ── 2. hold, then one email, then resolved ──────────────────────────────────
def test_hold_fire_resolve():
    print("  a finding holds, fires ONCE, reminds after 24h, then resolves")
    h = Harness()
    try:
        h.findings = {"container:api": ("critical", "Container api is exited",
                                        "detail")}
        eq("first pass sends nothing: the hold has not elapsed", h.run(), 0)
        eq("  nothing sent", len(h.sent), 0)
        ok("  but a heartbeat went, because quiet must differ from dead",
           len(h.beats) == 1)

        h.tick(relay.HOLD_CONTAINERS - 60)
        h.run()
        eq("still nothing one minute before the hold expires", len(h.sent), 0)

        h.tick(120)
        h.run()
        eq("one email once the hold has elapsed", len(h.sent), 1)
        subject = h.sent[0][0]
        ok("  the subject names the single alert, not a count",
           "Container api is exited" in subject, subject)
        ok("  the body carries the key", "container:api" in h.sent[0][1])

        h.tick(600)
        h.run()
        h.tick(600)
        h.run()
        eq("a still-firing alert is NOT re-sent every pass", len(h.sent), 1)

        h.tick(relay.REMINDER_AFTER)
        h.run()
        eq("but it IS re-sent once a day", len(h.sent), 2)
        ok("  and the reminder says still firing",
           "STILL FIRING" in h.sent[1][1])

        h.findings = {}
        h.tick(60)
        h.run()
        eq("clearing the finding sends a resolved email", len(h.sent), 3)
        ok("  with RESOLVED in the subject", "RESOLVED" in h.sent[2][0],
           h.sent[2][0])
        eq("  and the alert is gone from the state",
           h.state()["alerts"].get("container:api"), None)

        h.tick(60)
        h.run()
        eq("a resolved alert is not resolved again", len(h.sent), 3)
    finally:
        h.close()


def test_one_email_per_pass():
    print("  five findings at once are ONE email, not five")
    h = Harness()
    try:
        h.findings = dict(
            ("container:svc%d" % i,
             ("critical", "Container svc%d is exited" % i, "d"))
            for i in range(5))
        h.run()
        h.tick(relay.HOLD_CONTAINERS + 60)
        h.run()
        eq("one email", len(h.sent), 1)
        subject, body = h.sent[0]
        ok("  the subject counts them", "5 new" in subject, subject)
        ok("  the body lists all five",
           all(("container:svc%d" % i) in body for i in range(5)))
    finally:
        h.close()


# ── 3. a failed check never resolves ────────────────────────────────────────
# The invariant the whole script is built around.
def test_failed_check_does_not_resolve():
    print("  a check that could not look FREEZES its alerts")
    h = Harness()
    try:
        h.findings = {"container:api": ("critical", "Container api is exited",
                                        "d")}
        h.run()
        h.tick(relay.HOLD_CONTAINERS + 60)
        h.run()
        eq("the alert was reported", len(h.sent), 1)

        # Docker stops answering. The finding vanishes from this pass not
        # because it was fixed but because nothing could be seen.
        h.findings = {}
        h.failed_checks = {"containers": "RuntimeError: docker ps: timed out"}
        h.ok_checks = ["prometheus", "host", "backup", "site"]
        h.tick(60)
        h.run()
        eq("NOTHING is resolved while the check is blind", len(h.sent), 1)
        ok("  and the alert is still in the state",
           "container:api" in h.state()["alerts"])

        # After HOLD_BLIND the blindness is itself reportable.
        h.tick(relay.HOLD_BLIND + 60)
        h.run()
        eq("after 5 minutes blind, one new alert about the relay",
           len(h.sent), 2)
        ok("  naming the check", "cannot check 'containers'" in h.sent[1][1],
           h.sent[1][1][:200])
        ok("  and still nothing resolved",
           "RESOLVED" not in h.sent[1][1])

        # Docker answers again, and the container really is fine.
        h.failed_checks = {}
        h.ok_checks = ["prometheus", "containers", "host", "backup", "site"]
        h.tick(60)
        h.run()
        body = h.sent[-1][1]
        ok("once it can see again, BOTH resolve", "RESOLVED" in body, body[:300])
        ok("  the container alert", "container:api" in body)
        ok("  and the blindness alert", "blind:containers" in body)
    finally:
        h.close()


# ── 4. a failed publish is retried, and sends no heartbeat ──────────────────
def test_failed_publish_retries():
    print("  a failed publish saves no state and sends no heartbeat")
    h = Harness()
    try:
        h.findings = {"container:api": ("critical", "Container api is exited",
                                        "d")}
        h.run()
        beats_before = len(h.beats)
        h.tick(relay.HOLD_CONTAINERS + 60)

        h.publish_fails = True
        eq("the pass exits non-zero", h.run(), 1)
        eq("  nothing was sent", len(h.sent), 0)
        eq("  NO HEARTBEAT: a blind relay must not look healthy",
           len(h.beats), beats_before)
        before = h.state()
        ok("  the alert is not recorded as notified",
           before["alerts"]["container:api"]["notified_at"] is None)

        # SNS comes back. The same change must still be pending.
        h.publish_fails = False
        h.tick(60)
        eq("the retry succeeds", h.run(), 0)
        eq("  and the alert is sent, not lost", len(h.sent), 1)
        ok("  the state now records it",
           h.state()["alerts"]["container:api"]["notified_at"] is not None)
        ok("  and the heartbeat resumes", len(h.beats) > beats_before)
    finally:
        h.close()


# ── 5. the real container check ─────────────────────────────────────────────
# Stubs `run`, not docker: the thing under test is how the output is read.
def test_missing_container_caught():
    print("  the container check reads the LIVE RELEASE's service list")
    h = Sandbox()
    try:
        release = os.path.join(h.dir, "release")
        os.makedirs(release)
        open(os.path.join(release, "docker-compose.yml"), "w").write("x")
        relay.CURRENT = release

        # api, web and migrate are declared; only web is up; migrate is the
        # one-shot and must be ignored.
        def fake_run(cmd, timeout=15, check=False):
            if "config" in cmd:
                return 0, "api\nmigrate\nweb\n", ""
            if cmd[:2] == ["docker", "ps"]:
                return 0, "web\trunning\tUp 2 hours (healthy)\n", ""
            return 0, "", ""
        relay.run = fake_run

        p = relay.Pass(relay.load_state())
        relay.check_containers(p)
        ok("a declared container with no container at all is caught",
           "container:api" in p.found)
        ok("  and says it does not exist",
           "does not exist" in p.found["container:api"][1],
           p.found.get("container:api"))
        ok("the one-shot `migrate` is NOT reported",
           "container:migrate" not in p.found)
        ok("a running healthy container is not reported",
           "container:web" not in p.found)
        eq("  exactly one finding", len(p.found), 1)

        # Running but unhealthy is its own case: up, and still broken.
        def fake_unhealthy(cmd, timeout=15, check=False):
            if "config" in cmd:
                return 0, "web\n", ""
            if cmd[:2] == ["docker", "ps"]:
                return 0, "web\trunning\tUp 3 minutes (unhealthy)\n", ""
            return 0, "", ""
        relay.run = fake_unhealthy
        p = relay.Pass(relay.load_state())
        relay.check_containers(p)
        ok("running-but-unhealthy is caught", "container:web" in p.found)
        ok("  and said as such",
           "unhealthy" in p.found["container:web"][1].lower())

        # `health: starting` is NOT unhealthy. A deploy spends minutes there.
        def fake_starting(cmd, timeout=15, check=False):
            if "config" in cmd:
                return 0, "web\n", ""
            if cmd[:2] == ["docker", "ps"]:
                return 0, "web\trunning\tUp 4 seconds (health: starting)\n", ""
            return 0, "", ""
        relay.run = fake_starting
        p = relay.Pass(relay.load_state())
        relay.check_containers(p)
        eq("a container still starting its healthcheck is not an alert",
           len(p.found), 0)

        # Docker failing is a BLIND CHECK, not "no containers are broken".
        relay.run = lambda cmd, timeout=15, check=False: (1, "", "daemon down")
        p = relay.Pass(relay.load_state())
        relay.check_containers(p)
        eq("docker failing yields no findings", len(p.found), 0)
        ok("  and marks the check blind, so nothing resolves",
           "containers" in p.failed)

    finally:
        h.close()


# ── 6. the real backup check ────────────────────────────────────────────────
def test_stale_backup_caught():
    print("  the backup check judges the MARKER's age, not the unit's exit code")
    h = Sandbox()
    try:
        marker = os.path.join(h.dir, ".last-success")
        relay.BACKUP_MARKER = marker
        relay.run = lambda cmd, timeout=15, check=False: (
            0, "Result=success\nExecMainStatus=0\n", "")

        # No marker at all: a fresh host, and deploy.sh starts a backup. Not an
        # alert -- there is nothing to say until the first one finishes.
        p = relay.Pass(relay.load_state())
        relay.check_backup(p)
        eq("a host with no backup yet is not an alert", len(p.found), 0)

        open(marker, "w").close()
        os.utime(marker, (relay.now(), relay.now()))
        p = relay.Pass(relay.load_state())
        relay.check_backup(p)
        eq("a fresh marker is not an alert", len(p.found), 0)

        # 27 hours: the timer is nightly plus five minutes of jitter.
        old = relay.now() - 27 * 3600
        os.utime(marker, (old, old))
        p = relay.Pass(relay.load_state())
        relay.check_backup(p)
        ok("a marker older than 26 hours is caught", "backup:stale" in p.found)
        ok("  and names the age", "27 hours" in p.found["backup:stale"][1],
           p.found.get("backup:stale"))

        # Reset the mtime; now the UNIT is what failed. A successful-looking
        # marker must not hide it.
        os.utime(marker, (relay.now(), relay.now()))
        relay.run = lambda cmd, timeout=15, check=False: (
            0, "Result=exit-code\nExecMainStatus=1\n", "")
        p = relay.Pass(relay.load_state())
        relay.check_backup(p)
        ok("a failed unit is caught even with a recent marker",
           "backup:unit" in p.found)

        # systemctl itself failing is blindness, not health.
        relay.run = lambda cmd, timeout=15, check=False: (1, "", "no systemd")
        p = relay.Pass(relay.load_state())
        relay.check_backup(p)
        eq("systemctl failing yields no findings", len(p.found), 0)
        ok("  and marks the check blind", "backup" in p.failed)

    finally:
        h.close()


# ── 7. Prometheus with no rules loaded ──────────────────────────────────────
def test_prometheus_zero_rules():
    print("  zero loaded rules is a FAULT, because silence looks healthy")
    h = Sandbox()
    try:
        relay.prometheus_url = lambda: "http://stub:9090"

        def fake_get(url, timeout):
            if url.endswith("/rules"):
                return {"data": {"groups": []}}
            return {"data": {"alerts": []}}
        relay.get_json = fake_get
        p = relay.Pass(relay.load_state())
        relay.check_prometheus(p)
        ok("no alerting rules loaded is reported",
           "prometheus:no_rules" in p.found)

        # One rule loaded and one alert firing: the alert is relayed, and its
        # key carries the labels so two instances cannot collapse into one.
        def fake_get2(url, timeout):
            if url.endswith("/rules"):
                return {"data": {"groups": [{"rules": [
                    {"type": "alerting", "name": "X"}]}]}}
            return {"data": {"alerts": [
                {"state": "firing",
                 "labels": {"alertname": "EssentialDependencyFailing",
                            "severity": "critical",
                            "dependency": "narrative_director"},
                 "annotations": {"summary": "s1", "description": "d1"}},
                {"state": "firing",
                 "labels": {"alertname": "EssentialDependencyFailing",
                            "severity": "critical",
                            "dependency": "ending_evaluator"},
                 "annotations": {"summary": "s2", "description": "d2"}},
                {"state": "pending",
                 "labels": {"alertname": "TargetDown", "severity": "critical"},
                 "annotations": {}},
            ]}}
        relay.get_json = fake_get2
        p = relay.Pass(relay.load_state())
        relay.check_prometheus(p)
        eq("two instances of one alert stay two findings", len(p.found), 2)
        ok("  keyed by their labels",
           "prom:EssentialDependencyFailing[dependency=narrative_director]"
           in p.found, sorted(p.found))
        ok("a PENDING alert is not relayed",
           not any("TargetDown" in k for k in p.found))

    finally:
        h.close()


def main():
    print("=== alert-relay tests ===")
    for fn in (test_subject_rules, test_hold_fire_resolve,
               test_one_email_per_pass, test_failed_check_does_not_resolve,
               test_failed_publish_retries, test_missing_container_caught,
               test_stale_backup_caught, test_prometheus_zero_rules):
        fn()
    print()
    if FAILED:
        print("=== %d assertion(s) FAILED (%d ok) ===" % (len(FAILED),
                                                          len(PASSED)))
        return 1
    print("=== %d/%d assertions held ===" % (len(PASSED), len(PASSED)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
