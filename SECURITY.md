# Offline review boundary

Run only the supplied synthetic examples in a clean environment. This lab contains no provider client, host action executor, live sensor reader or product storage binding. It is ordinary Python code, **not a sandbox**. Importing untrusted modules or supplying arbitrary factories, callbacks, paths, configuration or test fixtures can run code with the interpreter's privileges. Never attach real accounts, conversations, models, devices or production services to a reproducer.

The command-line examples read bundled policy JSON. Some inherited readers accept a caller-supplied path. Use only the supplied files. Tests also read local source files for import assertions and can create temporary malformed JSON. Registry and coordinator tests exercise threads and synthetic callbacks. The scheduler control fixture creates sequential preview identifiers in memory. They have no external authority. Mock ownership and thermal decisions do not protect the host.

Some negative tests intentionally contain invented error strings, placeholder passwords, fake paths, invalid web addresses and command-like text. They check rejection and suppression in [agent construction](verification/test_agent_registry.py), [cancellation contracts](verification/test_cancellation_contract.py) and [status reporting](verification/test_cancellation_reporting.py). These strings are input data. No such command or URL is executed. The test overlay marker in thermal policy is a fixed validation label. The eligibility of a synthetic decision says nothing about authorization in a live product.

Keep generated caches, environment folders, raw logs, real traces, hidden local settings and captured sessions out of review artifacts. Treat all recorded test values as potentially private until inspected.

For unexpected data access or other security concerns, use **Security → Report a vulnerability** on GitHub when available. Otherwise use an established private channel to the maintainer. Include the affected revision, a minimal artificial fixture and the observed difference. Exclude tokens, personal paths and live screenshots. Do not open a public issue.
