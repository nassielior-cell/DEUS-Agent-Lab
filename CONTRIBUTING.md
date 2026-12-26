# Contributing to DEUS Lab

Start with a [synthetic reproduction](.github/ISSUE_TEMPLATE/reproduction.md) or an existing issue. Discuss changes to public contracts before preparing a pull request. Use the [change checklist](.github/PULL_REQUEST_TEMPLATE.md) to make review easier.

1. Pick one [open question](KNOWN_ISSUES.md). State the existing behavior and desired contract before editing a rule. Separate a failing invariant from the passing baseline.
2. Start from a fresh checkout. Follow [the test instructions](TESTING.md). Keep fixtures invented, deterministic and small. For concurrency issues record the ordering of steps and a nearby passing case.
3. Keep live execution, credentials, sensor discovery, private storage and provider calls outside the lab. Review [the security boundary](SECURITY.md) and list any new dependency, origin and license.
4. Change one behavior at a time. Add focused regression coverage, rerun both suites and record all probe outcomes. For an extracted file retain the original source path and digest in [the source map](source-map.json). Describe the delta and update the lab digest after review.
5. Explain how the decision changes downstream fields. State what the test proves and what it leaves open. Include only synthetic output, with local paths removed.

Submit only code you have the right to contribute under [MPL 2.0](LICENSE). Preserve attribution, describe any AI assistance, and identify third-party material with its origin and license. A maintainer reviews proposed changes before merging them.
