# Working on the lab

## Follow a scheduling decision

Run `python -B journey.py` from the checkout with CPython 3.13. The first sample already occupies both available workers. Find the corresponding inputs in [journey.py](journey.py), then follow the [scheduler](agents/scheduler_agent.py) as it evaluates the summary and its dependent review. Compare the next sample where five workers are allowed.

For an experiment, change just one synthetic input in a local copy. Predict how the ready set and selected step should change. Compare the output against the original replay and turn the difference into a small test. Use [the architecture diagram](ARCHITECTURE.md) to identify the owner of the decision.

## Work with extracted files

The [source map](source-map.json) records the upstream and lab digests for 98 backend files. Preserve the source path and original digest. For an intentional change, explain the adaptation and update only the lab digest after reviewing the diff. Use this command with the relative path of the file you changed.

```sh
python -c "import hashlib,pathlib,sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes().replace(b'\r\n',b'\n')).hexdigest())" agents/scheduler_agent.py
```

Run `python -B -m unittest tests.test_journey -v` and follow the [extended test instructions](TESTING.md). The four [policy probes](KNOWN_ISSUES.md) are deliberately separate. Report any change to their results.

## Work with the interfaces

The [desktop guide](desktop_demo/README.md) describes the Tk shell and static browser demo. Keep the four files in `desktop_demo/web/` together. Edit these sources directly and reload the page. Test a narrow and wide window, English and Hebrew, keyboard navigation and both themes. Walk through D to I and try cancellation from C. Use `python -B desktop_demo/test_offline.py` for the separate Python session checks.

Keep the demo offline. Do not attach live credentials, provider clients, device control, or recorded sessions. Review [contribution guidance](CONTRIBUTING.md) before submitting changes.
