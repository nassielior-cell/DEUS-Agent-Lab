# How a request moves through the lab

## Background document review

[background.py](background.py) runs the original Python decision components in isolation. The lab supplies a four-step dependency chain and a hypothetical heavy batch with no model demand. Each preset is an independent observation on the same invented 32 GiB computer. The temperature adapter supplies a value where the extracted telemetry mapper normally emits `None`. Stabilization delays in the state analyzer are set to zero for this experiment.

| Stage | What runs | What to inspect |
|---|---|---|
| Classify | [Analyzer](core/runtime_state_analyzer.py) and [budgeter](core/resource_budgeter.py) | An active game cuts the worker ceiling from five to two. |
| Admit | [Admission controller](core/admission_controller.py) and [scheduler](agents/scheduler_agent.py) | The next heavy step queues under gaming. Memory pressure allows reduction. Thermal and critical pressure defer new work. The scheduler previews the dependency order with an inert control adapter. |
| Recover | [Gaming policy](core/gaming_runtime_policy.py) | Admission can allow full work before the gaming guard clears. The first stable reading keeps reduced settings. The second releases them. Waiting through this interval is a demo choice. |
| Preserve progress | [Preemption controller](core/task_preemption_controller.py) | A separate synthetic running task reaches a safe point after its first step. Pause and resume retain the checkpoint ID. This tests in-memory metadata. |

The [generated replay](product-demo/policy.js) connects these runs to the [browser](product-demo/home.js). A demonstration timer selects samples. Manual choices replace the current sample. Recovery always replays the two post-game readings. A held step retains its position in the tab. The browser compares four structured fields with explicit minimum or maximum rules, then picks the lightest qualifying recorder. Timings, simulated background work and the connection between the samples and documents are lab additions. There is no live sensor, language model, file parser, worker or durable storage.

## What you see in the browser

The November 26, 2026 DEUS Personal pilot used a WinUI shell. The [browser adaptation](product-demo/index.html) follows Home, the left navigation, language and appearance controls. The sample Conversation uses scripted messages. Active Work and the recorder report use the same in-memory comparison as Home. Switching views preserves the task. Opening Files, hiding the tab or pausing the task suspends its clock. The native chat runtime, speech response, overlay and device controls stay outside this lab.

[home.js](product-demo/home.js) separates the task clock from the canvas. Three WebP sheets hold 288 different captured frames each, sampled at 60 Hz from the pilot’s original C++ Eye animation and HLSL shaders in isolated software Direct3D with silent audio inputs. This is recorded output. Each sheet is played forward and backward to avoid a jump at the loop boundary. An elapsed-time animation callback selects the frame, crossfading aligned captures for 200 ms on a state change. Idle, working and paused are linked to the example task. Reduced motion starts with a still Eye. The display rate depends on the device.

[build_demo.py](build_demo.py) compares the checked-in decisions with a fresh Python replay, then publishes exactly seven files from `product-demo/` to `docs/demo/`. The browser reads the same scripts offline. [Earlier interfaces](desktop_demo/README.md) and [component experiments](docs/archive.html) are separate.

## Replay a queue

```mermaid
flowchart TD
  T[Invented telemetry and foreground] --> S[RuntimeStateAnalyzer]
  S --> B[ResourceBudgeter]
  B --> Q[SchedulerAgent]
  O[Occupied workers and dependencies] --> Q
  P[Mock resource decision] --> Q
  Q -->|Preview only| H[journey.py]
  H --> R[AgentRegistry]
  R --> A[Fixed summary handler]
  V[Two synthetic text turns] --> A
  A --> C[ContextLineageAuthorityV1]
  C <--> M[Test source and storage ports]
  C --> D[Manifest and receipt]
  A --> F[Count-only provider]
  D --> J[Review handler]
  F --> J
```

1. [The replay](journey.py) supplies typed policy inputs from the [adaptive fixture](tests/test_adaptive_workload_e2e.py). The simulated foreground uses 65% CPU and 82% GPU. The next sample uses 25% and 20%. Persistence is set to zero to isolate the two observations. The current worker count stays at two.
2. [State analysis](core/runtime_state_analyzer.py) and [budgeting](core/resource_budgeter.py) calculate a worker limit from the fixture and the bundled [budget defaults](config/resource_budget_defaults.json). [The scheduler](agents/scheduler_agent.py) reads status, dependencies, admission and cost. It ranks eligible steps. The returned dictionary cannot dispatch actions.
3. [The adapter](lab_support.py) supplies a fixed preview decision and synthetic handles. The scheduler's normal concurrency check still postpones a step and releases its handle. A missing binding rejects work. The adapter includes neither a sensor nor a working executor. Its presence may set the inherited `reads_telemetry` metadata flag. This flag describes the binding and provides no evidence of a host read.
4. Only the harness calls Python methods on two locally declared handlers. [AgentRegistry](core/agent_registry.py) freezes descriptors and resolves each handler lazily. A mock counts fictional turns. The real [conversation controller](core/continuous_conversation.py) handles wake and one-use history on supplied strings. [Stop recognition](core/immediate_stop_intent.py) classifies text. No audio is acquired.
5. The original [lineage implementation](core/context_lineage_authority.py) reconstructs a source reference and a lossy derivative through [test ports](tests/parallel_product_body_013_fixtures.py). The input digest identifies the synthetic turns. The count-only text and the derived-item metadata are separate fixture outputs. The reviewer verifies completeness, supplemental status and absence of new authority. It cannot establish the truth of a generated summary.

## Inspect the separate adaptive workload

The existing [workload test](tests/test_adaptive_workload_e2e.py) supplies different usage estimates to the budgeter. It lowers the limit to one. It leaves the scheduler's current concurrency field unset for the third request. In that run the admission policy recommends `RUN_REDUCED` because LARGE exceeds SMALL. The orchestrator combines quality, communication and feedback. The manager adapter explains the pause.

A [runtime record](core/runtime_control_protocol.py) transitions from running to waiting for a safe point. A [checkpoint](schemas/checkpoint_schema.py) records progress before pause. Two stable recovery observations allow the task to resume. The test verifies the same checkpoint identifier and cleared synthetic ownership at completion. Its peak-worker field is a fixture constant, so this run cannot measure concurrency or prove compliance with the worker cap. The queue replay above explicitly supplies occupancy to demonstrate deferral.

The earlier [five-policy demo](demo.py) separately feeds fixed scheduling feedback to the orchestrator. It can expose contradictory signals. The two original [probes](probes.py) preserve those observations.

## Additional independent assemblies

| Assembly | Coverage and boundary |
|---|---|
| Task control | [Task contract](schemas/task_runtime_contract.py), [safe points](core/task_preemption_controller.py) and [tests](tests/test_task_preemption_controller.py) model transitions, ownership and cooperative release. No process control. |
| Cancellation | [Contract](schemas/cancellation_contract.py) → [coordinator](core/interruption_cancellation_coordinator.py) → [reporting](core/cancellation_reporting.py) → [event bus](core/runtime_event_bus.py). [Shutdown](core/cancellation_runtime_lifecycle.py) tests use fake adapters and a disabled logger. A request, acknowledgement, timeout and observed effect are separate facts. |
| Model choice | A [representative catalog](core/model_resource_catalog.py) drives advisory [selection](core/model_resource_selection.py). The older [model registry](core/model_registry.py) aliases the component registry used by [lifecycle recommendations](core/model_lifecycle_manager.py). These are separate API generations. No model is loaded. |
| Resource estimates | [Workload profiles](core/workload_profiler.py), [thermal rules](core/thermal_resource_policy.py), [memory policy](core/memory_pressure_policy.py) and [capability scores](core/capability_score_engine.py) operate on supplied values. Hardware profiles and thresholds are examples, unsuitable for device protection. |
| Display and communication | [Telemetry history](core/telemetry_display_history.py) retains extrema and gaps. [Quality](core/adaptive_quality_controller.py) and [modality](core/modality_selector.py) choose recommendations. [UI state](schemas/ui_runtime_state_schema.py) describes data. The [desktop](desktop_demo/README.md) is separately staged. |
| Context and recovery | [Storage](ports/context_storage_port.py) and [source truth](ports/context_source_truth_port.py) define boundaries. [Crash tests](verification/test_parallel_product_body_013_crash_restart.py) inject interruptions into synthetic in-memory storage. They cannot establish disk durability. |

## What changed

[The source map](source-map.json) lists the 98 backend files traced to one historical DEUS snapshot. Each entry gives the original relative path, lab path, original and lab SHA-256 hashes after LF normalization, and edits. Before the public MPL notices were added, 82 of these files matched after normalization. Lab digests include the new notices. Fifteen suites reside under `verification/` so that importing the standard library tests does not require pytest. A path move alone leaves the content hash unchanged.

The extraction adapted three runtime files beyond the license notices. The scheduler imports inert settings, logging and resource fixtures. The conversation controller uses a standard logger. Context lineage always requires marked test ports. The other thirteen changed files are tests. The source map names omitted methods, removed imports, substituted fixtures and the anonymized thermal identity. This includes a workload-profiler test whose patch targets require the absent executor and manager, a negative test containing payment-like strings and tests that launch an interpreter or require live composition.

Package markers, [local paths](core/paths.py), [lab fixtures](lab_support.py), [queue replay](journey.py), [integration tests](tests/test_journey.py), probe scripts and documentation are lab work. The existing demo, pipeline checks and two original probes remain in place. Desktop provenance is tracked separately.

## Excluded boundaries

| Excluded assembly | Reason and replacement |
|---|---|
| Live manager, executor, router and resource grants | They can reach real services and machine actions. Only decision metadata, two fixed handlers and an inert control double are included. |
| Durable queue, resource governor and runtime logger | They rely on machine paths, persistent state or product configuration. Queue rows are dictionaries. The logger double only tracks closure. |
| Vault, personal context, recordings and conversations | Source history belongs to the private runtime. Marked memory ports, input strings and bounded histories are constructed inside tests. |
| Inference adapters, speech engines, model weights and vendor integrations | They require external rights, credentials or services. Selection uses metadata and the example provider returns a count. |
| Sensor discovery, drivers, browser control, desktop automation | These inspect or affect a real host. The lab uses invented telemetry and passive schemas. |
| Full validation runners, production startup and operational logs | They depend on excluded adapters, subprocesses or private artifacts. Selected isolated policies and test assertions expose the same design questions at the component level. |
