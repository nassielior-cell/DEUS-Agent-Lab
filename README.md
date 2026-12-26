# DEUS Agent Lab

[Try DEUS in your browser](https://nassielior-cell.github.io/DEUS-Agent-Lab/demo/) · [Project and video](https://nassielior-cell.github.io/DEUS-Agent-Lab/) · [Source and release files](https://github.com/nassielior-cell/DEUS-Agent-Lab/releases/tag/v1.2.0)

I started DEUS to explore how a local AI assistant could keep working while I use my computer. When a game takes over the GPU, can a background task give way and later pick up where it left off?

The desktop assistant is **under reconstruction**. This lab makes its resource decisions, scheduling and context checks available offline. LocalAgent was an earlier name for DEUS. I define requirements, direct the experiments and review results. I use ChatGPT, Codex and other AI tools extensively for implementation, testing and documentation.

![The DEUS document review with a captured native Eye and simulated resource readings](docs/media/deus/work.jpg)

[Engineering archive](https://nassielior-cell.github.io/DEUS-Agent-Lab/archive.html) · Earlier interfaces, component films and research results.

## Start here

Select **Start review**. Compare two fictional recorders against a field brief. Watch the next step queue while a game is active, then open and download the report. In **3 source documents**, try changing the battery requirement from 12 hours to 10. The lighter recorder now qualifies.

The browser calculates the comparison locally. It replays saved Python policy outputs and switches between recordings of the November 2026 native Eye. The workload and timeline are simulated. No live model, desktop access or account is required.

The browser interface adapts the Personal Windows pilot. Open the sample chat or start on Home. Movement comes from three sets of 288 native frames captured at 60 Hz. The browser selects frames by elapsed time and blends task states. The native renderer stays outside this package. Run `python -B build_demo.py --check` from the repository root to compare the policy output and every browser file with the Pages copy.

## How to run

From a fresh checkout with CPython 3.13 and assertions enabled, run the following at the repository root. These commands need only the standard library.

```sh
python -B background.py
python -B -m unittest tests.test_background -v
```

Look for the worker limit changing from 5 to 2, the gaming decision `QUEUE`, and a matching checkpoint on resume. For offline viewing, open [product-demo/index.html](product-demo/index.html) with its six sibling files in place. [Development](DEVELOPMENT.md) explains how to change a sample and refresh the replay.

## Core components

| Question | Source | Test example |
|---|---|---|
| What should run next? | [Replay](background.py) → [admission](core/admission_controller.py) → [scheduler](agents/scheduler_agent.py) | [Six load samples](tests/test_background.py) |
| Can work resume from the same checkpoint? | [Preemption controller](core/task_preemption_controller.py) | [Adaptive workload](tests/test_adaptive_workload_e2e.py) |
| Which handler is created? | [Agent registry](core/agent_registry.py) | [Concurrent construction and cleanup](verification/test_agent_registry.py) |
| Was cancellation acknowledged? | [Coordinator](core/interruption_cancellation_coordinator.py) | [Reporting](verification/test_cancellation_reporting.py) |
| Which model fits? | [Selection](core/model_resource_selection.py) | [Hardware profiles](verification/test_task_218_1_model_resource_selection.py) |
| Can a summary replace a missing source? | [Context authority](core/context_lineage_authority.py) | [Reconstruction](verification/test_parallel_product_body_013_reconstruction.py) |

[Architecture](ARCHITECTURE.md) maps the component boundaries. [Source provenance](source-map.json) tracks changes to the extracted Python files. [August prototypes](desktop_demo/README.md) preserve the earlier Tk and browser interfaces.

## Known limitations

Admission can say **QUEUE** while feedback still says **RUN**. The demo follows admission and scheduler output. [Four open issues](KNOWN_ISSUES.md) have separate failing probes. [Test instructions](TESTING.md) cover 669 passing backend cases, including the standard-library subset, plus separate desktop checks.

## How to contribute

Start with a [small synthetic reproduction](CONTRIBUTING.md) and explain the expected decision. See [security reporting](SECURITY.md) for sensitive findings.

[Corresponding source for v1.2.0](https://github.com/nassielior-cell/DEUS-Agent-Lab/tree/v1.2.0) · [Mozilla Public License 2.0](LICENSE) · [Attribution and exclusions](THIRD_PARTY_NOTICES.md) · [Site terms](docs/legal.html)

The code license excludes presentation content, Eye captures, branding, video and the private DEUS application.
