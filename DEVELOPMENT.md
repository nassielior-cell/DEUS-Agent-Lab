# Working on the lab

## Change the background example

Open [product-demo/index.html](product-demo/index.html) in a browser. Choose **3 source documents** and set battery life to 10, 12 or 15 hours. Expect R2, R1 or no qualifying recorder respectively. Check the downloaded text against all three documents. Entering 0 should leave the dialog open. Test pause, resume, manual load changes, cancellation, reset, English and Hebrew.

To change the Python experiment in a local checkout, inspect `SAMPLES` in [background.py](background.py). Try lowering the thermal sample to 70 °C. Run `python -B background.py` to inspect the effect. Run `python -B background.py --write` to replace [policy.js](product-demo/policy.js), then reload the page. Review the output before changing any tests. Preset labels and explanations in [home.js](product-demo/home.js) describe the original six inputs. Keep them aligned with any new results. The checked-in data test catches changes to generated output. Repeat the [test suite](TESTING.md) after restoring the original sample and regenerating the file.

Edit the browser sources in `product-demo/` only. Run `python -B build_demo.py` to update the GitHub Pages copy, then `python -B build_demo.py --check` to verify the replay and file parity. The check rejects missing, stale or extra files. A stale decision file must be regenerated explicitly with the command above.

Keep the three WebP sheets beside the source when viewing the original demo. The [media exclusions](THIRD_PARTY_NOTICES.md) apply. For a separate project supply your own media. The native Windows renderer itself is outside this repository.

## Follow a scheduling decision

Run `python -B journey.py` from the checkout with CPython 3.13. The first sample already occupies both available workers. Find the corresponding inputs in [journey.py](journey.py), then follow the [scheduler](agents/scheduler_agent.py) as it evaluates the summary and its dependent review. Compare the next sample where five workers are allowed.

For an experiment, change just one synthetic input in a local copy. Predict how the ready set and selected step should change. Compare the output against the original replay and turn the difference into a small test. Use [the architecture diagram](ARCHITECTURE.md) to identify the owner of the decision.

## Work with extracted files

The [source map](source-map.json) records the upstream and lab digests for 98 backend files. Preserve the source path and original digest. For an intentional change, explain the adaptation and update only the lab digest after reviewing the diff. Use this command with the relative path of the file you changed.

```sh
python -c "import hashlib,pathlib,sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes().replace(b'\r\n',b'\n')).hexdigest())" agents/scheduler_agent.py
```

Run `python -B -m unittest tests.test_journey -v` and follow the [extended test instructions](TESTING.md). The four [policy probes](KNOWN_ISSUES.md) are deliberately separate. Report any change to their results.

## Work with historical prototypes

The [desktop guide](desktop_demo/README.md) describes the Tk shell and static browser demo. Keep the four files in `desktop_demo/web/` together. Edit these sources directly and reload the page. Test a narrow and wide window, English and Hebrew, keyboard navigation and both themes. Walk through D to I and try cancellation from C. Use `python -B desktop_demo/test_offline.py` for the separate Python session checks.

Keep the demo offline. Do not attach live credentials, provider clients, device control, or recorded sessions. Review [contribution guidance](CONTRIBUTING.md) before submitting changes.
