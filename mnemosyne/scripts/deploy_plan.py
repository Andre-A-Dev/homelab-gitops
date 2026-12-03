#!/usr/bin/env python3
"""Turn a list of changed repository paths into a per-stack deploy plan.

Reads repo-relative paths (one per line) on stdin and prints one
tab-separated line per affected stack:

    <stack> <compose_changed 0|1> <recreate services> <build services> <note> <unmapped files> <reload URLs>

"unmapped" lists changed files that no running service mounts or builds
from. They reach no container, so the handler reports them as a manual
follow-up instead of letting the deploy look complete.

"reload" lists the endpoints the handler POSTs to instead of recreating the
service (see RELOAD). It is the last field on purpose: a handler that still
reads six fields gets it appended to "unmapped" - a spurious manual entry,
never a wrong action.

With --host-units it prints instead the systemd units (HOST_UNITS) whose
files changed, one per line, for the handler to restart.

Empty service lists are written as "-": bash `read` with IFS=$'\\t' treats
tab as whitespace and would silently collapse empty fields.

Why services are resolved per changed file instead of a plain `up -d` per
stack: a config file bind-mounted as a single file stays on its old inode
inside the running container after a git checkout, and `docker compose up -d`
does not recreate a service whose compose definition is unchanged. The old
handler only reacted to docker-compose.yml changes, so alerts.yml,
alertmanager.yml.tmpl or a Caddyfile edit never reached the container.
Only --force-recreate of exactly the services mounting the file picks it up.
A directory mount shows the new file at once; for a service in RELOAD that is
enough to reload it in place instead.
"""

import json
import os
import subprocess
import sys
from collections import defaultdict

STACKS_DIR = "/home/<user>/stacks"
PREFIX = "mnemosyne/stacks/"

# Never touched automatically: the runner executing this very deploy, and the
# Gitea instance that runner reports to. Recreating either mid-job kills the
# job that is waiting for this handler's answer.
MANUAL_STACKS = {"gitea", "gitea-runner"}

# Services that re-read their config on an HTTP POST. A reload keeps the TSDB
# open (no WAL replay, no scrape gap), keeps the old config running when the
# new one is invalid, and writes stale markers for removed targets. Used only
# when the changed file sits in a directory mount (a single-file mount would
# reload the old inode) and the compose file is unchanged (`up -d` may just
# have restarted the container, which then reads the new file anyway).
RELOAD = {"prometheus": "http://127.0.0.1:9090/-/reload"}

# Systemd units on this host that run from a stack directory of the checkout
# instead of from a container: stack -> (unit, its files, relative to the
# stack, a trailing / for a directory). A changed file restarts the unit
# (`--host-units`, after the checkout) instead of being reported as
# unmapped. Only units polkit lets the handler's user restart
# (mnemosyne/polkit/50-rack-power.rules).
HOST_UNITS = {
    "rack-display": ("rack-display-client.service",
                     ("display_client.py", "mirror.py", "display.yml", "panels/")),
}

# Files only a dry run on a workstation reads: nothing to apply on the host.
DRY_RUN_ONLY = {"rack-display": ("display.dev.yml", "mock_state.json")}


def host_file(stack, rest):
    """True if rest is one of the files a host unit of stack runs from."""
    _, files = HOST_UNITS.get(stack, (None, ()))
    return any(rest.startswith(f) if f.endswith("/") else rest == f for f in files)


def ignored(stack, rest):
    """Files that change nothing at runtime."""
    return (
        rest in DRY_RUN_ONLY.get(stack, ())
        or rest.endswith(".md")
        or os.path.basename(rest) == ".env.example"
        # Exports only: Grafana mounts just grafana/provisioning, so a changed
        # dashboard JSON changes nothing at runtime.
        or "/grafana/dashboards/" in "/" + rest
    )


def inside(path, root):
    return path == root or path.startswith(root + os.sep)


def missing(path):
    """True if a bind source does not exist on this host.

    Docker creates a missing source as an empty root-owned directory and
    starts the container anyway: a host-local config file that never reached
    the host, or a data path on a disk that is not mounted, silently becomes
    a directory. PermissionError counts as present: the handler runs as the
    login user, dockerd as root resolves the path regardless.
    """
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except PermissionError:
        return False
    return False


def emit(stack, compose_changed, recreate, build, note, unmapped=(), reload=()):
    print("\t".join([
        stack,
        "1" if compose_changed else "0",
        " ".join(sorted(recreate)) or "-",
        " ".join(sorted(build)) or "-",
        note,
        ",".join(sorted(unmapped)) or "-",
        " ".join(sorted(RELOAD[name] for name in reload)) or "-",
    ]))


def plan_stack(stack, files):
    stack_dir = os.path.join(STACKS_DIR, stack)

    if stack in MANUAL_STACKS:
        emit(stack, False, (), (), "manual")
        return True
    if not os.path.isfile(os.path.join(stack_dir, "docker-compose.yml")):
        # Stack removed from the repo, or a directory that is not a stack.
        # Either way a human has to decide - never guess here.
        emit(stack, False, (), (), "no-compose")
        return True

    try:
        result = subprocess.run(
            ["docker", "compose", "config", "--format", "json"],
            cwd=stack_dir, capture_output=True, text=True, check=True,
        )
        config = json.loads(result.stdout)
    except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        stderr = getattr(exc, "stderr", "") or str(exc)
        print(f"{stack}: docker compose config failed: {stderr.strip()}", file=sys.stderr)
        emit(stack, False, (), (), "config-error")
        return False

    compose_changed = "docker-compose.yml" in files
    # realpath on both sides: ~/stacks is a symlink into the repo, and some
    # stacks (jobiris) mount the repo path directly. Comparing unresolved
    # strings would miss exactly those.
    changed = {
        os.path.realpath(os.path.join(stack_dir, f)): f
        for f in files if f != "docker-compose.yml"
    }
    mapped = set()

    recreate, build, reload = set(), set(), set()
    for name, service in (config.get("services") or {}).items():
        # Services behind a profile (e.g. jobiris-monitor, profile "cli") are
        # not running. Naming one in `up --force-recreate` would START it.
        startable = not service.get("profiles")

        for volume in service.get("volumes") or []:
            if volume.get("type") != "bind":
                continue
            source = os.path.realpath(volume["source"])
            hits = {f for f in changed if inside(f, source)}
            if startable and hits:
                if name in RELOAD and os.path.isdir(source) and not compose_changed:
                    reload.add(name)
                else:
                    recreate.add(name)
                mapped |= hits

        context = (service.get("build") or {}).get("context")
        if context:
            context = os.path.realpath(context)
            hits = {f for f in changed if inside(f, context)}
            if hits:
                # Building a profiled service is harmless - it only refreshes
                # the image that the running services may share.
                build.add(name)
                mapped |= hits
                if startable:
                    recreate.add(name)

    # A recreate (another changed mount, a rebuild) reads every file anew.
    reload -= recreate
    # A host unit's files reach it through the restart (--host-units).
    unmapped = [changed[f] for f in changed
                if f not in mapped and not host_file(stack, changed[f])]

    # Checked only for the services `up -d` is about to (re)create: all
    # startable ones when the compose file changed, else the recreate set.
    services = config.get("services") or {}
    started = (
        {n for n, s in services.items() if not s.get("profiles")}
        if compose_changed else recreate
    )
    absent = sorted(
        f"{name}:{volume['source']}"
        for name in started
        for volume in services[name].get("volumes") or []
        if volume.get("type") == "bind" and missing(volume["source"])
    )
    if absent:
        print(f"{stack}: missing bind source(s), not deployed: {' '.join(absent)}",
              file=sys.stderr)
        emit(stack, compose_changed, recreate, build, "missing-source", unmapped, reload)
        return False

    if compose_changed or recreate or build or reload:
        emit(stack, compose_changed, recreate, build, "deploy", unmapped, reload)
    else:
        emit(stack, False, (), (), "no-service-affected", unmapped)
    return True


def main():
    by_stack = defaultdict(list)
    for line in sys.stdin:
        path = line.strip()
        if not path.startswith(PREFIX):
            continue
        parts = path[len(PREFIX):].split("/", 1)
        if len(parts) < 2 or not parts[1]:
            continue  # file directly under stacks/, e.g. README.md
        stack, rest = parts
        if not ignored(stack, rest):
            by_stack[stack].append(rest)

    if sys.argv[1:] == ["--host-units"]:
        # A mode of its own rather than another plan field: the handler
        # still running when a push changes this file reads the new plan
        # with its old field count (see the module docstring).
        units = {HOST_UNITS[stack][0] for stack, files in by_stack.items()
                 if any(host_file(stack, rest) for rest in files)}
        print("\n".join(sorted(units)))
        return 0

    ok = True
    for stack in sorted(by_stack):
        ok = plan_stack(stack, by_stack[stack]) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
