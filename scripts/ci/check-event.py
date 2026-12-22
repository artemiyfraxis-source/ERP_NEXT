"""Job-start gate of the own CI runners (label erp-ci): may this job run on this host?

The workflow's `runs-on` keeps fork PRs on GitHub-hosted runners, but a fork PR runs the FORK's workflow file, which can
ask for `erp-ci` itself; only the maintainers' run approval would stand in the way. This check runs on the host before
every job (hooks/job-started.sh, from the root-owned CI tree) and refuses the job unless:
  - GITHUB_REPOSITORY is the expected repository (CI_ROOT/etc/repository);
  - the event is push, workflow_dispatch or pull_request (pull_request_target, workflow_run and anything else: refused);
  - for pull_request the head repository is this repository;
  - GITHUB_ACTOR and GITHUB_TRIGGERING_ACTOR are both in CI_ROOT/etc/allowed-actors (one login per line, compared
    case-insensitively, as GitHub logins are);
  - every numeric account id that is available — GITHUB_ACTOR_ID and the event's sender.id — is in
    CI_ROOT/etc/allowed-actor-ids (a login that is renamed and taken over by someone else keeps no access).
This is a gate against FORK code and outsiders, as long as no job of this repository has gone bad: a compromised job
runs as the CI account and can switch the hook off for later jobs (docs/development.md, «Проверка PR»).
Unknown or broken event data: refused. Exit 0 = allowed, 1 = refused (the runner fails the job before any step).

  python3 -I check-event.py <etc dir>          (reads GITHUB_* from the environment)
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ALLOWED_EVENTS = {"push", "workflow_dispatch", "pull_request"}


def decide(
    event_name: str,
    event: object,
    repository: str,
    actor: str,
    triggering_actor: str,
    expected_repository: str,
    allowed_actors: set[str],
    allowed_ids: set[str] | None = None,
    actor_id: str = "",
) -> tuple[bool, str]:
    """Pure decision: (allowed, reason). Never raises for bad input — bad input is a refusal."""
    if not expected_repository or repository != expected_repository:
        return False, f"repository {repository!r} is not the expected one"
    if event_name not in ALLOWED_EVENTS:
        return False, f"event {event_name!r} is not allowed on this runner"
    if not isinstance(event, dict):
        return False, "event payload is not an object"
    event_repo = event.get("repository")
    if not isinstance(event_repo, dict) or event_repo.get("full_name") != repository:
        return False, "event repository does not match"
    if event_name == "pull_request":
        pull = event.get("pull_request")
        head = pull.get("head") if isinstance(pull, dict) else None
        head_repo = head.get("repo") if isinstance(head, dict) else None
        head_name = head_repo.get("full_name") if isinstance(head_repo, dict) else None
        if head_name != repository:
            return False, f"pull request from another repository ({head_name!r})"
    allowed = {login.lower() for login in allowed_actors}
    for label, login in (("actor", actor), ("triggering actor", triggering_actor)):
        if not login or login.lower() not in allowed:
            return False, f"{label} {login!r} is not allowed on this runner"
    if allowed_ids:
        sender = event.get("sender")
        sender_id = sender.get("id") if isinstance(sender, dict) else None
        for label, value in (("actor id", actor_id), ("sender id", sender_id)):
            if value in (None, ""):
                continue
            if str(value) not in allowed_ids:
                return False, f"{label} {value!r} is not allowed on this runner"
    return True, "ok"


def read_allowed(path: Path) -> set[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check-event.py <etc dir>", file=sys.stderr)
        return 1
    etc = Path(argv[1])
    try:
        expected = (etc / "repository").read_text(encoding="utf-8").strip()
        allowed = read_allowed(etc / "allowed-actors")
        ids_file = etc / "allowed-actor-ids"
        allowed_ids = read_allowed(ids_file) if ids_file.exists() else set()
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
            event = json.load(handle)
        env = os.environ
        ok, reason = decide(
            env.get("GITHUB_EVENT_NAME", ""), event, env.get("GITHUB_REPOSITORY", ""), env.get("GITHUB_ACTOR", ""),
            env.get("GITHUB_TRIGGERING_ACTOR", ""), expected, allowed, allowed_ids, env.get("GITHUB_ACTOR_ID", ""),
        )
    except (OSError, KeyError, ValueError) as error:
        ok, reason = False, f"cannot read the job's event: {type(error).__name__}"
    print(f"erp-ci job gate: {'allowed' if ok else 'REFUSED'}: {reason}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
