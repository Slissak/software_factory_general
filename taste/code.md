# Code
- Default stack for a new Python product: Python 3.12, uv, pytest, ruff, mypy --strict, and a Makefile with setup/test/lint/format/typecheck/build. (daily-highlights plan, approved)
- Prefer the standard library over a new dependency. Every new tool or dependency is listed in the PR body with its licence and the reason for it. (factory builder rules)
- PRs stay small: about 300 changed lines, hard limit 400, lockfiles not counted. Split pure logic into its own low-risk card. (Israel, factory.yml limits)
- Every Makefile target in the plan works from a clean checkout; CI runs the same targets. (factory gates)
