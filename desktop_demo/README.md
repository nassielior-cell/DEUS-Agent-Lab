# DEUS desktop demonstrations

These examples adapt two DEUS interfaces from August 2026. Historical names such as LocalAgent remain in some policy labels and identifiers. They run independently. Neither launches the product runtime.

[Current browser demonstration](https://nassielior-cell.github.io/DEUS-Agent-Lab/demo/) · [August prototype screenshot](../docs/desktop.png)

## Run the desktop slice

Use Python 3.10 or later with Tk 8.6 and a graphical session. Run these commands at the repository root. The first command also works without a display or Tk.

```sh
python -B desktop_demo/test_offline.py
python -B desktop_demo/shell_demo.py
```

1. In **Interaction**, type a short sample. Observe the partial text. Select **Submit stable text**. The submitted value moves to Stable, and the shell reports the disconnected model. **Cancel** clears the presentation state. The historical input field can retain the typed text.
2. In **Performance**, enter `50` and select **Apply**. Try `80`. The validator rejects the second value and preserves 50 as the effective limit. **Use system default** restores 65. The valid range is 10 through 65 inclusive.
3. Close the window to discard the session. These settings change only the displayed policy in memory. The code samples no hardware and applies no system limits.

The demo preserves two page renderers, their input callbacks, the text state machine, the policy validator, and the presentation of the unbound runtime state. A small adapter replaces startup, authorization, storage, receipts, diagnostics, refresh scheduling and the remaining navigation. The adapter directly calls the historical state and policy code. The original protections are outside this test. No capability to execute actions is connected.

The shell expects a desktop-sized window. High display scaling can clip its fixed-width sidebar. It has no microphone, model, browser control, background workers, runtime monitoring or persistent account.

## Explore the HTML prototype

Open [web/index.html](web/index.html) in a modern browser. Its local stylesheet and two local scripts must stay together. No build, server, package installation or network connection is needed. A browser that blocks scripts on local files may need a static preview server.

Select **Start scenario D** on Home or choose a scenario in the header. The language switch changes text direction. The main workflow and navigation support Hebrew. Some technical labels, preset names and secondary screens remain in English. On narrow screens, open the navigation menu to switch pages. Use Escape to dismiss a dialog or menu.

| Scenario | What to try |
| --- | --- |
| D | Advance through four mock events. Select **Review proposal** after the last one. |
| E | Select **Review & authorize** to move to the account choice. Deny to cancel instead. |
| F | Choose any sample account. Each one leads to the same example. No sign-in occurs. |
| G → H → I | Select **Next simulated step** twice to see execution, verification and a simulated outcome. |
| C | Select **Pause**, **Resume**, then **Stop**. Use **Restart example** to reset the example. |
| AC | Inspect local and external model modes and their configuration states. |
| BE | Compare temporary context with durable memory and storage categories. |

Reload to reset the demonstration. The 65 presets include different views of the same screens. Some controls are illustrative. Only enter invented text. The composer has no inference engine. Readiness, approvals, file actions and memory contents use fixtures. The guided transitions were added for the lab. No Python policy runs in the browser.

## Source and attribution

The owner's AI-assisted DEUS project supplied the historical application code. The extraction, offline adapters, tests and notes also used AI assistance.

| Source | Included material |
| --- | --- |
| `ui/product_shell_app.py`, 21 August 2026 | `shell_demo.py` uses the original Tk shell layout, selected navigation, cards, presenter methods, Interaction and Performance pages. The adapter specifies two routes and labels the offline session. |
| `ui/deus_visual_system.py` | Original presentation tokens and helper functions, without runtime dependencies. |
| `schemas/product_authority_schema.py`, `schemas/product_experience_schema.py`, `core/product_experience.py` | `offline_session.py` retains selected enums, data classes, policy validation, limit calculation and interaction methods. The in-memory session replaces the service host. |
| `prototype/pre11_1_task_4/`, 25 August 2026 | Task 4's four static reference files. The copied version replaces example identifiers, adds a simulation notice and restricts browser access to local scripts and styles. Inline formatting moved to CSS. The lab adds a responsive drawer, keyboard navigation, Hebrew labels, proposal and account selection steps and simulated outcomes. |
| `test_offline.py` | Four new regression tests for input, cancellation, validation and session isolation. |

Native launchers, overlays, privileged controls, telemetry and the full Windows shell depend on facilities outside this demonstration. No browser engine, font files, model, SDK or interpreter is bundled. See [source and licensing details](../THIRD_PARTY_NOTICES.md).
