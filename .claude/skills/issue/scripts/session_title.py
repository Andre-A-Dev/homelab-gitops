#!/usr/bin/env python3
"""UserPromptSubmit hook: name the session after the issue it works on.

Fires on every prompt; acts only when the prompt invokes /issue.
  /issue              -> "Issue board YYYY-MM-DD"
  /issue next         -> "Issue next YYYY-MM-DD"
  /issue <item>       -> "Issue: <item> YYYY-MM-DD"
  /issue add <text>   -> "Issue add: <text> YYYY-MM-DD"
  /issue done <item>  -> "Issue done: <item> YYYY-MM-DD"
  /issue import <note> -> "Issue import: <note> YYYY-MM-DD"
"""
import datetime
import json
import sys

MAX_ITEM = 50

event = json.load(sys.stdin)
parts = event.get("prompt", "").split(maxsplit=1)

if parts and parts[0] == "/issue":
    today = datetime.date.today().isoformat()
    arg = " ".join(parts[1].split()) if len(parts) > 1 else ""
    mode, _, rest = arg.partition(" ")
    if not arg:
        title = f"Issue board {today}"
    elif arg == "next":
        title = f"Issue next {today}"
    elif mode in ("add", "done", "import") and rest:
        title = f"Issue {mode}: {rest[:MAX_ITEM]} {today}"
    else:
        title = f"Issue: {arg[:MAX_ITEM]} {today}"
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "sessionTitle": title,
        }
    }))
