# DEUS Agent Lab

What should happen to a background request when both available workers are busy? In this offline Python lab, the original DEUS scheduler postpones a summary. Its reviewer has to wait for a different reason. The input is missing until the summary is ready.

The DEUS desktop platform is **Under Reconstruction**. This lab extracts scheduling, context and resource policies from the larger AI-assisted DEUS project. It includes a separate, scripted view of the desktop interface. No account, model, sensor, GPU or special privileges are needed for the command line.

[Download the interactive demo and watch the walkthrough](https://github.com/nassielior-cell/DEUS-Agent-Lab/releases/tag/v1.0.0) · [Architecture](ARCHITECTURE.md) · [Development](DEVELOPMENT.md) · [License and scope](THIRD_PARTY_NOTICES.md)

![The scripted DEUS desktop shows a research task waiting for account selection](docs/desktop.png)

## Try the Python replay in one minute

Use a fresh checkout with CPython 3.13, tested on 3.13.14 on Windows. Run from the repository root with assertions enabled. These commands need only the standard library.

```sh
python -B journey.py
python -B demo.py
python -B -m unittest discover -v
```

The first command prints two separate traces. Read `scheduler_replay` from top to bottom.

| Simulated state | Occupied / allowed | Selected | Why |
|---|---|---|---|
| GAMING | 2 / 2 | None | The worker cap postpones the summary. Review depends on the summary. |
| NORMAL | 2 / 5 | summarize | The registry constructs a handler on demand. A count-only mock represents the provider. |
| NORMAL | 2 / 5 | review | The original goal still anchors the reconstructed context. The summary is supplemental. |

The second trace in `journey.py` reuses an inherited nine-phase workload test. A separate fixture reduces the model recommendation, checkpoints a task at a safe point and restores it after a recovery hold. The trace shows policy transitions on simulated records. No worker runs a model.

`demo.py` preserves the five earlier policy examples. `unittest` runs 92 checks. The [extended test instructions](TESTING.md) cover all 664 passing backend checks and four deliberately separate failing probes.

## Explore the desktop

See [desktop demo instructions](desktop_demo/README.md) for the isolated desktop experience and its source boundaries. Run `python -B desktop_demo/shell_demo.py` with Tk available, or open [desktop_demo/web/index.html](desktop_demo/web/index.html) locally after extracting the source archive. Choose **Start scenario D** for a guided simulation. The downloadable demo also runs directly from its extracted `index.html`. The desktop and command-line experiments have separate fixtures.

## Choose a starting point

| Question | Read | Check |
|---|---|---|
| When does a step become ready? | [Scheduler](agents/scheduler_agent.py) | [Dependencies and budgets](verification/test_runtime_scheduler.py) |
| Which handler is created, and when? | [Agent registry](core/agent_registry.py) | [Concurrent construction, scopes and cleanup](verification/test_agent_registry.py) |
| Can a task resume from the same checkpoint? | [Preemption controller](core/task_preemption_controller.py) | [Adaptive workload](tests/test_adaptive_workload_e2e.py) |
| Was cancellation acknowledged? | [Coordinator](core/interruption_cancellation_coordinator.py) | [Reporting](verification/test_cancellation_reporting.py) |
| What fits in memory? | [Model selection](core/model_resource_selection.py) | [Hardware profiles](verification/test_task_218_1_model_resource_selection.py) |
| Can a summary replace a missing source? | [Context authority](core/context_lineage_authority.py) | [Reconstruction](verification/test_parallel_product_body_013_reconstruction.py) |

[Architecture and source boundaries](ARCHITECTURE.md) · [Provenance by file](source-map.json) · [Open questions](KNOWN_ISSUES.md) · [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Attribution and licensing](THIRD_PARTY_NOTICES.md)


## Reuse

Original lab code is available under the [Mozilla Public License 2.0](LICENSE). The `docs/` site includes demonstration materials. Presentation content, screenshots, branding and media are outside the grant. See [the site terms](docs/legal.html) and [source notices](THIRD_PARTY_NOTICES.md) for the scope, including any copies of covered code. The private DEUS platform is outside this release.

[Get the corresponding v1.0.0 source](https://github.com/nassielior-cell/DEUS-Agent-Lab/tree/v1.0.0). Both the underlying project and the extraction, fixtures, tests and documentation used AI assistance.
