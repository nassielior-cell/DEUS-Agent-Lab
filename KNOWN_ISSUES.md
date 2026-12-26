# Four reproducible policy questions

Each command below should currently fail one proposed invariant. The inputs are local dictionaries or synthetic task records. These experiments exercise decision code only. No task is dispatched.

## D1 · Admission queues a job while feedback says RUN

**Reproduce** with `python -B probes.py OpenQuestions.test_queue_conflict`. A heavy synthetic job enters GAMING with RUN feedback. Admission returns QUEUE while the plan retains RUN.

**Why it matters.** A plan consumer has to decide which field governs the next step. Should the plan keep the raw observation and add an effective action, or normalize the feedback?

**Scope and acceptance.** Medium. Agree on a contract in [the orchestrator](core/runtime_orchestrator.py) and its [plan schema](schemas/runtime_action_plan_schema.py). A queued job must have one unambiguous non-running instruction. Preserve the trace and input immutability. Extend [pipeline tests](tests/test_pipeline.py) for all queue reasons, ordinary admission, refusal and user choice. If raw feedback remains, align the probe with the agreed effective-action field and retain a test for the original observation.

## D2 · Model reduction takes precedence in CRITICAL

**Reproduce** with `python -B probes.py OpenQuestions.test_critical_precedence`. A LARGE request exceeds a MEDIUM cap with reduction enabled. The result is RUN_REDUCED before the critical-state branch is reached. The proposed result is REJECT_TEMPORARILY.

**Why it matters.** Different rule orderings imply different resource commitments during critical pressure.

**Scope and acceptance.** Medium. Establish a decision table for [admission](core/admission_controller.py). Cover model sizes below, at and above the cap, with and without reduction, under normal, thermal and critical pressure. Retain the [baseline cases](tests/test_pipeline.py) and explain any change in contract.

## D3 · A dependency can pick up another plan's status

**Reproduce** with `python -B scheduler_probes.py SchedulerQuestions.test_plan_scope`. Plan one has a failed `draft` and a pending `review` that depends on it. Plan two has its own completed `draft`. Alone or with plan two listed first, plan one cannot advance. With plan two listed last, the scheduler selects plan one's review.

**Why it matters.** Reordering two unrelated plans changes eligibility. The [scheduler](agents/scheduler_agent.py) flattens rows and indexes status by step identifier alone.

**Scope and acceptance.** Medium to high. Decide whether step identifiers must be globally unique or local to each plan. Reject ambiguous input or scope dependency lookups, admission maps and pause references consistently. In both orders the failed draft must leave its review ineligible. Preserve [single-plan behavior](verification/test_runtime_scheduler.py) and add tests for duplicate identifiers within one plan.

## D4 · A dependency cycle looks like ordinary waiting

**Reproduce** with `python -B scheduler_probes.py SchedulerQuestions.test_cycle`. Pending A needs B and B needs A. Both appear in `waiting_steps`. There are no blocked rows or next step. An unchanged retry repeats that answer.

**Why it matters.** A caller cannot distinguish a self-contained cycle from work that could finish after an external event. No loop is executed in the reproducer.

**Scope and acceptance.** Medium. Decide whether to validate the graph on input or report cyclic rows in the [scheduler](agents/scheduler_agent.py). The proposed probe expects both blocked. Test a self-edge, longer loop, valid chain and an independent ready step alongside a cycle. A missing dependency should retain its distinct explanation.

Run [the passing suites](TESTING.md) alongside these probes. Preserve each minimal input and observed result when proposing a change. The probe expresses one possible design. Record a different accepted contract explicitly before changing the assertion.
