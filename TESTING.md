# Reproducing the backend review

Run commands from a clean checkout root. CPython 3.13.14 on Windows was used. Python optimizations remove assertions from the inherited scenario, so use normal mode. All fixtures are synthetic. The Tk shell has [separate checks](desktop_demo/README.md).

## Browser publication checks

Run these separately from the backend suite.

```sh
python -B build_demo.py --check
python -B check_build.py
```

The first command checks the decision replay, exact file list and byte parity of the published browser files. The second runs two tests, including mismatch and unexpected-file detection in a temporary copy.

Open [the demo](product-demo/index.html), choose Open Chat and start the review. During gaming, switch to Active Work, then return Home. Check that the first step stays complete through recovery. Try pause, resume and cancel. Start again, wait for the report and check that the download names R1 for 12 hours. Change the requirement to 10 hours and repeat to see R2. At 15 hours neither qualifies. Test tab switching, Hebrew, light mode, reduced motion and the keyboard-accessible Menu on a narrow viewport.

## Standard library

```sh
python -B background.py
python -B -m unittest tests.test_background -v
python -B journey.py
python -B demo.py
python -B -m unittest discover -v
python -B -m unittest tests.test_adaptive_workload_e2e tests.test_journey -v
```

The discovery run covers 97 cases including the original 13. The five background tests include a comparison of the generated JavaScript with the checked-in replay. The final command repeats a focused subset. Expect three queue observations, then nine PASS phases from a separate scenario in `journey.py`. The earlier `demo.py` prints five plans.

## Extended checks

The only direct development dependency is pytest. Installation may use the package index. Once installed, the suite runs offline. Use a disposable environment alongside the checkout to avoid collecting third-party packages or unrelated plugins.

Windows PowerShell

```powershell
python -m venv ../deus-test-env
../deus-test-env/Scripts/python.exe -m pip install -r requirements-test.txt
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
../deus-test-env/Scripts/python.exe -B -m pytest -p no:cacheprovider -q tests verification
```

POSIX shell

```sh
python3.13 -m venv ../deus-test-env
../deus-test-env/bin/python -m pip install -r requirements-test.txt
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ../deus-test-env/bin/python -B -m pytest -p no:cacheprovider -q tests verification
```

Expect **669 passing backend cases in total**, including the 97 above. The larger set includes function-style tests in both directories and parameterized pytest cases. Counts exclude desktop tests and open-question probes. Some tests write malformed fixture JSON to temporary directories. Threaded registry and cancellation tests use finite waits. Capture a failing test name and interpreter version if a timing-sensitive check behaves differently.

Within the same environment, use `python -B -m pytest -p no:cacheprovider -q tests verification -k reconstruction` for a focused context run. Replace `reconstruction` with `shutdown`, `profile` or `scheduler` for other areas.

## Open questions

```sh
python -B probes.py
python -B scheduler_probes.py
```

Each script exits with status 1 and reports two assertion failures. Run them individually. [Known issues](KNOWN_ISSUES.md) explains the four observations and proposed contracts. Errors, import failures or a different failed assertion need separate investigation.

## What the source check proves

`tests.test_journey` computes each listed lab file's SHA-256 after converting CRLF to LF and compares it with [the extraction map](source-map.json). This detects a discrepancy with the reviewed snapshot. It cannot authenticate the historical source or verify independent authorship. The map excludes original lab material and desktop files. For an accepted edit, retain the original hash, record the change and update only the reviewed lab hash.
