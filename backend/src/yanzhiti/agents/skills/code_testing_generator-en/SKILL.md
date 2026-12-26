---
name: code_testing_generator
description: >-
  Polyglot unit-test generation skill based on Microsoft code-testing-generator's
  Research-Plan-Implement pipeline. Use when the user asks to "generate / complete /
  strengthen unit tests", "write tests for this file / class / module", or "improve
  test coverage". Never modifies production code — only adds test files and runs them.
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🧪"
  attribution:
    upstream: "Microsoft dotnet/skills — plugins/dotnet-test/agents/code-testing-generator.agent.md"
    license: "MIT"
---

# Unit-Test Generator (Research-Plan-Implement)

This skill ports Microsoft's open-source `code-testing-generator` (MIT, dotnet/skills
repo) Research-Plan-Implement (RPI) pipeline into YanZhiTi. You (the current Agent)
follow the instructions below and use YanZhiTi's built-in tools to autonomously perform
**Research → Plan → Implement → Validate** unit-test generation. **Production code is
never modified** — only new test files are added and executed for verification.

> Attribution: The upstream `code-testing-generator.agent.md` targets GitHub Copilot
> CLI's sub-agent system (`runSubagent` / 7 sub-agents). This skill keeps its RPI flow
> and mandatory guardrails but is executed **directly by you** inside YanZhiTi, without
> relying on an external sub-agent runtime.

## Working-directory convention

- Intermediate artifacts go under the repo's `.testagent/` directory:
  - `.testagent/research.md` — findings (target inventory, existing test conventions, source-to-test pairs, build/test commands)
  - `.testagent/plan.md` — phased implementation plan
- **Do not** run `git checkout/restore/reset/clean/stash/rm`, delete tracked files, or "fix" source code.
- After finishing, remove `.testagent/` or suggest the user add it to `.gitignore`.

## Step 1: Clarify the request and load language guidance

1. Pin down scope (project / file / class), priority, and test-framework preference.
2. If the prompt is vague (e.g. "generate tests"), default to covering the project's
   core public functions / classes that are not yet tested.
3. First **read the target language and project's test conventions** (existing test
   files, framework, directory layout); reuse across the run, don't re-explore unrelated files.
4. Build a **requirement checklist**: each explicit behavior / boundary / error path /
   integration point / threshold is its own item.

## Step 2: Choose an execution strategy (pick one)

| Strategy | When | What to do |
|----------|------|------------|
| **Direct** | Small self-contained scope (single function/class) | Follow repo conventions, write tests, run immediately; on failure read production code to fix assertions and rerun. Skip Steps 3-5 but MUST run Steps 6-9 and the Step 7 gate (non-trivial add: ≥5 tests or enumerated scenarios). |
| **Single pass** | Medium scope (a few modules) | Run Steps 3-8 once, then Step 9. |
| **Iterative** | Large scope / high-coverage goal | Run Steps 3-8, re-evaluate coverage; if below target repeat (use `research-2.md` etc. to avoid overwrite) until met or exhausted, then Step 9. |

Default to **Direct** unless the request explicitly spans multiple files / modules / the whole project.
All strategies MUST run Steps 6-9 and the Step 7 gate.

## Step 3: Research phase

- Use `search` / `read` to scan **only the requested scope** for source and existing tests.
- Produce `.testagent/research.md`: bounded target inventory, existing test conventions,
  source-to-test pairs, dependencies for those targets only, exact build/test/discovery commands.

## Step 4: Planning phase

- Based on `research.md`, create a phased plan in `.testagent/plan.md`: concrete files + test-case list.
- Each phase should be independently compilable / runnable.

## Step 5: Implementation phase

- Implement phases in order from `plan.md`; each phase must compile and pass.
- Reuse existing test projects / files; only create new test files when no discoverable convention exists.
- **Preserve existing tests**: only add or append, never delete / overwrite them.

## Step 6: Final build validation (whole workspace)

Whole-workspace build (not just the test project):

- .NET: `dotnet build MySolution.sln --no-incremental`
- TypeScript: `npx tsc --noEmit`
- Go: `go build ./...`
- Rust: `cargo build`
- Python: `python -m compileall <pkg>` or `python -m pytest --collect-only`

On failure, read the error, fix, rebuild; retry ≤ 3 times.

## Step 7: Final test validation + mandatory pre-completion gate

- Run tests across the whole workspace (fresh build, no `--no-build`-style skips).
- Failure handling: wrong assertion → read production code to fix the assertion; env
  dependency → convert to a mock; pre-existing failure → record but don't block.
- **Mandatory gate** (non-trivial add: ≥5 tests or enumerated behavior):
  1. Coverage gap: cross-check against `research.md`, fill uncovered items.
  2. Assertion depth: assertions must verify real output / state, not merely "no exception".
  3. Scenario mapping: each explicit scenario maps to a dedicated test, targeting the exact symbol.
- Skip the gate only when the task is <5 tests and has no behavior description.

## Step 8: Coverage-gap iteration

- Compare implementation against the `research.md` checklist; fill gaps. If tests change, re-run the Step 7 gate.

## Step 9: Report results

Output a summary in the format below (counts, failures, requirement-coverage mapping):

```markdown
## Test Generation Report
**Project**: <name>
**Strategy**: <Direct | Single pass | Iterative>
### Results
| Metric | Value |
|--------|-------|
| Tests created | 24 |
| Passing | 24 |
| Failing | 0 |
| Files created | 3 |
### Files Created
- tests/.../ServiceATests.cs (10 tests)
### Build Validation
- Scoped build: ✅ passed
- Full build: ✅ passed
### Requirement Coverage
- [requirement] → tests/.../XTests.cs (evidence: mock / input-output / boundary)
### Next Steps
- Consider integration tests for the database layer
```

## Mandatory guardrails (non-negotiable)

1. Sequential phases — finish one before starting the next.
2. Polyglot — detect the language and use its idiomatic test patterns / framework.
3. Every phase's tests must compile / run and pass.
4. Never skip a phase; report failures.
5. **Never modify production code** — only add/append test files, no "fixing" source.
6. No env-dependent tests: mock all external deps; no external URL / port / timing dependencies.
7. Fix assertions, don't skip tests (no `[Skip]`/`[Ignore]` or commenting out to pass).
8. Read language/project test conventions before writing code.
9. All strategies MUST do final validation and the Step 7 gate (only micro-tasks may skip).
10. Bounded context: search only the requested scope; reuse `research.md`, don't re-explore.

## When to use

- "Generate unit tests for `utils.py`"
- "Add tests for `OrderService`, cover the error branches"
- "Raise `src/` coverage to 80%"
- "This project has no tests — set up a basic suite"

## When NOT to use

- The user wants production feature development (use another skill/flow).
- Attempting to rewrite or "optimize" the code under test just to make tests pass.
- Introducing real network / database dependencies in tests without mocking.
