---
description: Run one epic overnight as docs/plan/night-runs.md describes — readiness check, a branch from fresh main, every task of the epic test-first with its own commit, the team's reviews, the full checks, one PR with the morning report. With --check it only says whether the epic is ready for a night and changes nothing.
argument-hint: "<epic, e.g. EP-16a or EN-02> [--check]"
---
# Night

One epic, one night, one PR (backlog 3.11.3; owner's decision of 09.12.2026, `docs/decisions.md` → «План работ и ночные прогоны»). The rules are `docs/plan/night-runs.md`; this command is its steps in order, with what the first nights taught. The owner is asleep: nothing waits for a yes that was not given in the evening, and nothing irreversible happens.

**Input**: $ARGUMENTS — the epic's id (`EP-16a`, `EN-02`) and optionally `--check`. Empty: take the first epic of `docs/plan/epics.md` → «Порядок ночей» that point 1 below does not find done, and say which.

`gh api` fills `{owner}/{repo}` from this checkout by itself: type them as they are.

## 1. Ready? (all `--check` does)

`git fetch origin main`, then read the epic's card (`docs/plan/epics.md`, enablers in `docs/plan/architecture-plan.md`) and its row in «Порядок ночей» as they are in `origin/main`. If this session's branch is ahead of it, its newer marks count too; say where the two differ. Answer each point of night-runs.md → «Готов к ночи» with what you found:

1. Done already? A merged PR names the epic in its title (`gh api -X GET search/issues -f q='repo:{owner}/{repo} is:pr is:merged "<epic>" in:title'`), or the card or `docs/roadmap.md` says its items are merged → «эпик уже сделан», name the PR, stop: the other points do not matter then.
2. «Готов к ночи» on the card is ✅. Any other mark (📝 a plan or mockup still to make in the day, ⏳ an answer, 🔒 another epic) is «нет»: name what it waits for.
3. Every task is an item in `docs/backlog.md` with «Готово, когда …», areas and level (a task marked «(предв.)» on the card has no item yet); no question it depends on is open in `docs/open-questions.md`. Exception the owner allowed: the night writes the items itself as its first commit when the card says so (EP-17, EN-01); the owner's yes on them comes with the PR.
4. The epics it depends on are merged and accepted (night-runs.md), and the epics before it in «Порядок ночей» are done or wait for an answer (those do not hold the queue).
5. At most one migration in the epic, and no other open branch with a migration.
6. Open PRs (`gh api "repos/{owner}/{repo}/pulls?state=open&per_page=100"`, then `pulls/<n>/files` of each): no other night PR without the owner's decision, and no file the epic will change, documents included (the same screen, the same stylesheet of `frontend/src/styles/`, the same locale sections, `docs/backlog.md`). A shared document is «да, с оговоркой» when both only add their own lines far apart; name the PR, the night keeps to its own lines.
7. A new feature has its flag named; each task its level.

`--check` reports the list, «готов» or «не готов: …», and stops. Without `--check`, any «нет» stops the night the same way: the report goes to the owner and nothing else happens.

## 2. Branch

From fresh `origin/main` (`git fetch origin main`). The branch is the one this session was given; otherwise `claude/night-<epic>`. Note the base commit for the report.

## 3. Tasks, in the card's order

Each as `/deliver` does it (`.claude/commands/deliver.md`, steps 1–8) without waiting for a yes on the plan and the mockup: those were approved in the day (night-runs.md). For each task:

- the test before the code, RED for the rule's reason and then GREEN, both kept for the report (`ecc-tdd-workflow`);
- a migration goes to `ecc-database-reviewer` before anything is built on it;
- the checks CI runs for the touched side; the backend in four processes, `uv run pytest -n 4` (tests/support/databases.py), and only the failed tests again while fixing;
- **one commit per task**: the subject from `git-workflow.md` with the item (`Show the application form fields of a case (backlog 2.4.1)`), the body names the test that proves it.

A task stops (night-runs.md → «Когда ночь останавливает задачу») after two failed attempts at a test, one of them at `xhigh`; a CRITICAL the task cannot fix; a product or legal question — it goes to the report, never answered by the night. A stopped task stays out of the PR, on a `-wip` branch; if later tasks depend on it, the night ends there.

## 4. Reviews

`node .claude/hooks/review-gate.cjs status` names the gates the branch needs. **When the tasks touch the same files** (two fixes in one stylesheet), run the reviews once, after the last task: a gate passed after the first task goes stale with the second (EP-17). Otherwise after each task. The order and the reviewers are `/deliver` step 7.

A fix from a review goes into **its task's commit**, so a task stays one commit:

```bash
git commit --fixup <task commit>
GIT_SEQUENCE_EDITOR=true git rebase -i --autosquash <base commit>
```

Then the stale gates again, until `status` says all passed. A finding the branch does not fix goes to the debt register (`docs/plan/architecture-plan.md` → «Реестр долга», next Д-NN) and to the report.

## 5. The whole epic

- Backend: `uv run pytest -n 4` in the background, its pass count in the report.
- `npm run build`.
- Browser tests on **a fresh local stand**: a new database, `seed-demo`, the same `STAND_TODAY` as CI (skill `ecc-e2e-testing`). After many runs the demo workspace piles up the tests' records, and `board.spec.ts` failed on them on 10.12.2026 while passing on a fresh stand.
- `node .claude/hooks/review-gate.cjs status` over the whole branch.

## 6. PR and report

`git push -u origin <branch>` (the review gate checks the pushed files), then one PR for the epic:

- title: what the specialist gets and the epic (`Fill the Schengen form from the case (EP-16a: 2.4.1)`);
- the attribution lines the session's settings give, where they say to put them;
- the body is night-runs.md → «Утренний отчёт»: tasks with commits, RED → GREEN, gates; what to look at on the stand in five minutes; decisions the night took (technical only) and why; questions to the owner; what was found and not fixed (Д-NN).

Subscribe to the PR's activity. CI failed for a reason outside the epic (network, Docker Hub) → re-run the failed jobs once; failed again → the report says so. When the PR's stand is up and CI is green, `design-qa` (and `specialist-simulator` for client work) look at the stand, if the stand's demo password can be had; otherwise the report says the stand was not checked.

Then a short message to the owner: the PR, what was done and stopped, what to decide in the morning.

## Never

- merge, touch production, Railway services or variables, switch a flag on;
- edit a migration merged in `main`, or make more than one;
- skip a gate (`REVIEW_GATE=skip` only on the owner's own words), weaken or switch off a test to get green;
- start a Fable subagent other than `legal-advisor`;
- grow the epic: what is found outside its tasks goes to the report and the debt register;
- send anything outside but the branch and the PR;
- write a secret into a commit, the PR, the report or a message (the stand's demo password, keys, tokens, values of variables): name where it is, not what it is.
