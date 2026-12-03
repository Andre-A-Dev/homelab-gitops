#!/bin/bash
# Cron fallback for the Gitea webhook. Fetches, and when upstream has new
# commits runs gitea-webhook-handler.sh, which pulls and applies the host
# actions. A plain pull here would move HEAD without applying anything, and
# the next webhook would then find no change to apply.
# Every run also writes gitea_pull.prom for the textfile collector, so a pull
# that keeps failing or a checkout that drifted from upstream raises an alert
# (GitPullFailing, RepoCheckoutDrift) instead of only a log line. The login
# user needs write access to the textfile directory (shared/README.md).
# Runs unattended via cron — requires SSH key auth (no passphrase).

REPO_DIR="$HOME/homelab-infra"
LOG_TAG="gitea-pull"
HANDLER="$REPO_DIR/shared/scripts/gitea-webhook-handler.sh"
# Node Exporter container (Boreas, Hephaestus, Zephyros), Debian package
# (Daidalos, Eos): the first one that exists is used.
TEXTFILE_DIRS=(/var/lib/node_exporter/textfile_collector /var/lib/prometheus/node-exporter)

cd "$REPO_DIR" || { logger -t "$LOG_TAG" "ERROR: repo dir not found: $REPO_DIR"; exit 1; }

FAILED=0
if ! RESULT=$(git fetch --quiet 2>&1); then
    logger -t "$LOG_TAG" "ERROR: git fetch failed: $RESULT"
    FAILED=1
else
    LOCAL=$(git rev-parse --short HEAD)
    UPSTREAM=$(git rev-parse --short '@{u}')
    # Up to date: nothing to log — no noise for the common case
    if [ "$LOCAL" != "$UPSTREAM" ]; then
        logger -t "$LOG_TAG" "INFO: upstream at $UPSTREAM, local at $LOCAL - running the webhook handler"
        # The handler writes its own log (/var/log/webhook-handler.log) and
        # copies it to stdout; that copy is dropped so cron has nothing to
        # mail. stderr stays.
        if "$HANDLER" cron > /dev/null; then
            logger -t "$LOG_TAG" "INFO: handler finished, now at $(git rev-parse --short HEAD)"
        else
            logger -t "$LOG_TAG" "ERROR: handler failed (exit $?), see /var/log/webhook-handler.log"
            FAILED=1
        fi
    fi
fi

# -- Metrics -----------------------------------------------------------------
# Checked on every run, not only after a pull: a local edit with nothing new
# upstream would otherwise go unnoticed until the next push.
if ! BEHIND=$(git rev-list --count 'HEAD..@{u}') \
   || ! AHEAD=$(git rev-list --count '@{u}..HEAD') \
   || ! STATUS=$(git status --porcelain --untracked-files=no); then
    logger -t "$LOG_TAG" "ERROR: cannot read the checkout state - metrics not written"
    exit 1
fi
if [ -z "$STATUS" ]; then
    CHANGES=0
else
    CHANGES=$(printf '%s\n' "$STATUS" | wc -l)
fi
if [ "$FAILED" -eq 0 ] && [ "$BEHIND" -gt 0 ]; then
    logger -t "$LOG_TAG" "ERROR: still $BEHIND commit(s) behind upstream after the run"
fi

TEXTFILE_DIR=""
for d in "${TEXTFILE_DIRS[@]}"; do
    if [ -d "$d" ]; then TEXTFILE_DIR=$d; break; fi
done
if [ -z "$TEXTFILE_DIR" ]; then
    logger -t "$LOG_TAG" "ERROR: no textfile directory (${TEXTFILE_DIRS[*]}) - metrics not written"
    exit 1
fi
PROM="$TEXTFILE_DIR/gitea_pull.prom"

# The last success survives failed runs: it is what the alert measures.
LAST_SUCCESS=0
if [ -f "$PROM" ]; then
    LAST_SUCCESS=$(awk '$1 == "gitea_pull_last_success_timestamp_seconds" { print $2 }' "$PROM")
    LAST_SUCCESS=${LAST_SUCCESS:-0}
fi
if [ "$FAILED" -eq 0 ] && [ "$BEHIND" -eq 0 ]; then
    LAST_SUCCESS=$(date +%s)
fi

TMP="$PROM.$$" # not *.prom: the collector skips it while it is written
# No `if ! { ... } > file`: bash ignores the ! when the redirection fails.
if {
    cat <<EOF
# HELP gitea_pull_last_success_timestamp_seconds Last run whose fetch and pull succeeded and left HEAD containing upstream.
# TYPE gitea_pull_last_success_timestamp_seconds gauge
gitea_pull_last_success_timestamp_seconds $LAST_SUCCESS
# HELP gitea_pull_commits_ahead Local commits that are not upstream.
# TYPE gitea_pull_commits_ahead gauge
gitea_pull_commits_ahead $AHEAD
# HELP gitea_pull_local_changes Tracked files with uncommitted changes in the checkout.
# TYPE gitea_pull_local_changes gauge
gitea_pull_local_changes $CHANGES
EOF
} > "$TMP" && chmod 644 "$TMP" && mv "$TMP" "$PROM"; then
    exit "$FAILED"
fi
logger -t "$LOG_TAG" "ERROR: cannot write $PROM - check the directory's group and mode (shared/README.md)"
rm -f "$TMP"
exit 1
