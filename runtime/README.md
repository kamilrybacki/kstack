# Skills and the engine

Two things that work with or without each other:

- `skills/`: instructions for agents, each a folder with a `SKILL.md` and sometimes small scripts.
- `kstack/` and `packages/core/`: a small engine. It takes an agent through a case one step at a time, keeps every answer
  in SQLite and goes on only when a step came with proof. It never calls a model itself.

## Try it

With [uv](https://docs.astral.sh/uv/) and Python 3.11+, from this folder:

```bash
uv sync --frozen --dev
uv run --frozen kstack route "Implement feature: CSV export"   # which skills, in which order
uv run --frozen kstack plan                                    # how a finished change is verified
uv run --frozen python -m pytest -q
```

## How a change is accepted

```text
an agent writes ──> the project's own checks ──> review by another vendor's model ──> gate
                                                                                      ├── ACCEPT
                                                                                      ├── REPAIR   twice at most, then STOP
                                                                                      └── BLOCKED  a right, a result or a review is missing
```

The evidence of each run goes to `.kstack/runs/<id>` and can be replayed later without calling a model.

## Skills

**Plan**

| Skill | Use it to |
|---|---|
| [kplan](skills/kplan/SKILL.md) | plan a project or a feature: short numbered proposals, examples of what counts as done |
| [kusecase](skills/kusecase/SKILL.md) | write down business rules and use cases |
| [kbdd](skills/kbdd/SKILL.md) | turn criteria into Given/When/Then scenarios |
| [kadr](skills/kadr/SKILL.md) | record a technical decision, its alternatives and when to reverse it |
| [kimpact](skills/kimpact/SKILL.md) | see what a change touches further down |
| [kprototype](skills/kprototype/SKILL.md) | settle one question with something to click and throw away |
| [kcompare](skills/kcompare/SKILL.md) | put variants side by side for a person to choose |

**Build**

| Skill | Use it to |
|---|---|
| [kstack](skills/kstack/SKILL.md) | start a case and find its steps; the entry to the rest |
| [kcontext](skills/kcontext/SKILL.md) | collect the least that a task needs to know |
| [kimplement](skills/kimplement/SKILL.md) | make one bounded change against agreed criteria |
| [ktest](skills/ktest/SKILL.md) | write focused tests of behaviour |
| [kscout](skills/kscout/SKILL.md) | find a library instead of writing one |

**Check**

| Skill | Use it to |
|---|---|
| [kverify](skills/kverify/SKILL.md) | accept or refuse a finished change |
| [kcode-review](skills/kcode-review/SKILL.md) | review a diff without touching it |
| [kvisual-review](skills/kvisual-review/SKILL.md) | get a person's verdict on a screen, a prototype or an output |
| [kperf](skills/kperf/SKILL.md) | measure speed and memory, and compare with a budget |
| [kpr](skills/kpr/SKILL.md) | write the text of a pull request from the real change |

**Learn**

| Skill | Use it to |
|---|---|
| [kretro](skills/kretro/SKILL.md) | keep what finished work has taught |
| [kreplay](skills/kreplay/SKILL.md) | replay a recorded run without side effects |
| [kbenchmark](skills/kbenchmark/SKILL.md) | compare models, skills or harnesses on the same cases |
| [keval-creator](skills/keval-creator/SKILL.md) | design test cases for an agent |
| [kgrader-creator](skills/kgrader-creator/SKILL.md) | write the program that grades them |
| [kskill-creator](skills/kskill-creator/SKILL.md) | write or change a skill |
| [kskill-audit](skills/kskill-audit/SKILL.md) | find skills that overlap or have gone stale |
| [kblueprint-creator](skills/kblueprint-creator/SKILL.md) | describe a workflow of checks, tools, agents and people |

**Write**

| Skill | Use it to |
|---|---|
| [kwrite](skills/kwrite/SKILL.md) | draft articles, newsletters and mails; the entry to the rest |
| [kcopy](skills/kcopy/SKILL.md) | landing pages, ads, texts on buttons |
| [ksocial](skills/ksocial/SKILL.md) | posts, threads, carousels, short videos |
| [kdeck](skills/kdeck/SKILL.md) | presentations |
| [kedit](skills/kedit/SKILL.md) | improve a passage and leave the rest |
| [khumanize](skills/khumanize/SKILL.md) | make a text sound less like a machine |
| [kvoice](skills/kvoice/SKILL.md) | match the voice of an author or a brand |
| [kvoice-creator](skills/kvoice-creator/SKILL.md) | build a private profile of that voice |

## Changing a skill

1. Edit `skills/<name>/SKILL.md`. For a new one, or one that goes: also the list above, `kstack/routes.json` with its
   copy `skills/kstack/routes.json`, and the number of skills in `tests/test_routing.py`.
2. `kverify` or `kperf`: `uv run --frozen python tools/pin_local.py`. The engine accepts only the version it was pinned to.
3. Run the tests.
4. After the merge, move the commit from which Splicedock takes the skills. Until then agents see the old ones.

## More, in Polish

- [Cases over MCP](docs/routing.md), [with agents in Herdr](docs/herdr.md), [verification alone](docs/runtime.md)
- [Prototypes and decisions by people](docs/hitl.md)
- [The writing skills](docs/editorial.md) and [where they come from](docs/editorial-sources.md)
- [File formats](schemas/README.md)
