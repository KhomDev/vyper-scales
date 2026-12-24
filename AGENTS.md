# Agent operating rules

This directory is the standalone Vyper Scales workspace. Keep it independently runnable;
do not import private KhomDev protocol packages or rely on sibling repository layout.

## Work loop

1. Read the relevant tool README, schema, fixtures, and tests before editing.
2. Write or update the failing test first when changing verdict behavior.
3. Keep the core dependency-free unless a dependency removes more security surface than
   it adds.
4. Run the narrow test, the full suite, `ruff check .`, and `ruff format --check .`.
5. Put generated reports under `reports/` or `artifacts/`; both are gitignored.
6. Never rewrite an authored article from generated output.

## Safety contract

- No private keys, seed phrases, RPC credentials, transaction signing, or broadcast code.
- External compiler execution must use an argument vector, never `shell=True`.
- Paths from manifests must remain inside the manifest project root.
- A missing input is an error, never an implicit PASS.
- Unsupported semantics are reported as `UNASSESSED`, never silently ignored.
- Tests may use adversarial fixtures. Fixtures must be labeled as fixtures, not real
  protocol neighbors.

## Shipping bar

A change ships only when its machine-readable format, CLI output, regression tests,
example, limitations, and article statement agree. If any disagree, the code wins and
the documentation must be corrected before merge.

## Agents-first code: no docstrings

Code is the only source of truth in this repository.

- Write no docstrings or doc comments: no Python or Vyper docstrings, Rust `///` or `//!`, NatSpec, JSDoc or
  TSDoc. This applies to new code, tests and scripts.
- Put the meaning in names, types, constants, assertions and tests. If code needs a docstring to be understood,
  change the code.
- When you edit a file that still has one, delete it. Then fix every `file:line` reference to that file.
- Text that a program shows or reads is data, so keep it explicit: `#[arg(help = "...")]`, a named constant
  passed to `argparse`, a `description=` argument. Never read it from `__doc__` or a doc comment.
- Leave alone: comments a tool requires (Anchor `/// CHECK:`, `@solidity memory-safe-assembly`,
  `@custom:oz-*`, `@type` in checked JavaScript), third-party code, test fixtures, corpora and frozen
  evaluation data.
