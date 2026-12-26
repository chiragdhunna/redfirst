<p align="center">
  <img src="docs/cover.svg" width="100%" alt="redfirst: runs old and new code side by side, then writes the test that fails">
</p>

<p align="center">
  <a href="https://github.com/chiragdhunna/redfirst/actions/workflows/ci.yml"><img src="https://github.com/chiragdhunna/redfirst/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB" alt="Python 3.11 or newer">
  <img src="https://img.shields.io/badge/cost-free%2C%20runs%20locally-2e7d32" alt="Free, runs locally">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-444" alt="MIT license"></a>
</p>

<p align="center"><a href="#results">Results</a> &nbsp;·&nbsp; <a href="#quick-start">Quick start</a> &nbsp;·&nbsp; <a href="#use-it-on-pull-requests">GitHub Action</a> &nbsp;·&nbsp; <a href="#how-it-works">How it works</a> &nbsp;·&nbsp; <a href="#limits">Limits</a></p>

Reviewers now read more code that no teammate wrote. LinearB reports that AI-written pull requests are [accepted 32.7% of the time, against 84.4% for human ones](https://linearb.io/resources/ai-code-review-bottleneck).

**redfirst does not give opinions about a diff. It runs both versions** on the same inputs. When they differ, it writes a pytest test and proves it: green on the old code, red on the new code.

## Results

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/results-dark.svg">
  <img src="docs/results-light.svg" width="100%" alt="Bar chart. redfirst caught 13 of 15 bugs with no false alarms. A local model reading the same diffs caught 8 with 5 false alarms.">
</picture>

Thirty small pull requests, each reviewed as real git revisions: 15 with a bug, 15 safe refactors or declared changes.

- redfirst caught **13 of 15** bugs with **0** false alarms.
- A free 4B model reading the same diffs caught 8, with 5 false alarms. A larger model would do better.
- **The two misses are instructive.** One bug appears only above 280,000, which the inputs never reached. The other function has no type hints, so redfirst reported it as *not checked* rather than approving it.

I wrote these cases for this project. See [`cases.py`](src/redfirst/cases.py) and [`results/bench.json`](results/bench.json).

## Quick start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). Everything runs on your computer, with no account and no API key.

```sh
git clone https://github.com/chiragdhunna/redfirst.git
cd redfirst
uv sync
uv run redfirst bench
```

To check your own branch:

```sh
uv run redfirst check --repo ../my-project --base main --head my-branch --tests test_regressions.py
```

```text
## redfirst: changes behavior

**value** `shop.discount(500): was 50, now 0`

def test_discount_value_1():
    from shop import discount

    assert discount(500) == 50
```

> [!WARNING]
> redfirst **executes the code under review** with your user rights. For code you do not trust, run it in CI or a disposable machine.

## Use it on pull requests

```yaml
name: redfirst
on: pull_request
permissions:
  contents: read
jobs:
  redfirst:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: chiragdhunna/redfirst@main
```

The report appears in the job summary. If a change is intended, say so in the pull request description, and it will be listed without failing the check:

```text
Behavior-change: discount
```

## How it works

```mermaid
flowchart LR
    D[Git diff] --> F[Changed functions<br/>and their callers]
    F --> I[Typed inputs around<br/>constants in the code]
    I --> B[Run base]
    I --> H[Run head]
    B --> C{Different?}
    H --> C
    C -->|yes| S[Shrink the input]
    S --> T[Write a test]
    T --> P{Green on base,<br/>red on head, twice?}
    P -->|yes| R[Report]
    P -->|no| U[List as unproven]
```

It reports changed values, new exceptions, hangs, and functions that start changing their caller's data. With `--model`, a local Ollama model may suggest extra inputs. It can only suggest. Execution decides.

## Limits

- It checks synchronous, module-level Python functions with simple type hints. Methods, async code and custom types are listed as not checked.
- Packages that your code imports must be installed in the environment that runs redfirst. If an import fails, for example in the Action, the function is listed as not checked.
- It finds behavior that changed. It cannot tell whether brand-new code is right.
- Code that needs a database, network or clock is skipped if its results are not repeatable.
- "No difference found" covers only the inputs that were tried.

## Development

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

CI runs the same checks on Linux and Windows with Python 3.11 and 3.13.

## License

[MIT](LICENSE) © 2026 Chirag Dhunna
