# Source, licensing and third-party notices

The selected Python components, schemas, defaults and inherited tests originate in the owner's AI-assisted LocalAgent project. [The source map](source-map.json) identifies original files, normalized hashes, relocated tests and adaptations. The earlier demo, isolated adapters, new queue scenario, probe scripts, checks and documentation were prepared with AI assistance for review. Desktop-specific source notes are in the [desktop guide](desktop_demo/README.md).

## Original source

This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of the MPL was not distributed with this file, You can obtain one at https://mozilla.org/MPL/2.0/.

The [full license](LICENSE) applies to the original lab source to the extent of the contributor's rights. This covers the Python modules and tests, their policy configurations and fixture code, and the HTML, CSS and JavaScript in `desktop_demo/web/`, `product-demo/` and identical copies under `docs/demo/`. AI assistance does not establish exclusive ownership.

Get the [corresponding source for v1.2.0](https://github.com/nassielior-cell/DEUS-Agent-Lab/tree/v1.2.0), including the [browser sources](https://github.com/nassielior-cell/DEUS-Agent-Lab/tree/v1.2.0/product-demo). The browser runs these files directly. No compilation step is needed. The downloadable demo includes the editable files and license.

You may use and modify the covered code. If you distribute covered source or modifications, keep the covered files under MPL 2.0 and preserve notices. When distributing executable forms, make the corresponding covered source available under the MPL and tell recipients how to obtain it. See the [official license](https://www.mozilla.org/en-US/MPL/2.0/) and [FAQ](https://www.mozilla.org/en-US/MPL/2.0/FAQ/).

## Other materials

© 2026 Elior Nassi. Rights in original prose, branding, images, screenshots, video and presentation materials are reserved to the extent held. The site under `docs/` includes demonstration materials with [separate terms](docs/legal.html). Those terms do not restrict the MPL rights in any copies of covered source. The full DEUS application is outside this grant. Third-party names remain with their owners and imply no affiliation.

The three 60 Hz capture sheets in `product-demo/` and their website copies are presentation media. They show captures of the project owner's supplied Aqua design rendered with the DEUS Personal Eye component in an isolated software renderer. Each WebP sheet contains a sequence of rendered samples. Rights are reserved to the extent held. No source texture, native renderer, Microsoft component, recording of a user session or media encoder is included. The lab's AI-assisted browser adapter, Python replay, generated policy data and tests are covered code. The [architecture notes](ARCHITECTURE.md) distinguish the captures and adapter.

## External runtime and test tools

The backend demos use only the standard library of CPython 3.13.14 in the tested environment. [Python](https://docs.python.org/3.13/license.html) is installed separately and retains its own PSF and bundled component notices. The desktop shell additionally uses [Tcl/Tk](https://www.tcl-lang.org/software/tcltk/license.html) through the interpreter. No interpreter, Tk runtime, package distributions, LibreHardwareMonitor library, vendor SDKs, model weights, inference engine or drivers are shipped in the backend. Provider and device names in tests or schemas refer to data fields and policy examples.

The following versions were observed in the isolated Windows test environment. License expressions were checked against installed distribution metadata and license files. These packages remain separate development tools. Only pytest is directly requested by [the optional requirements file](requirements-test.txt). Transitive versions can vary on a new installation.

| Test dependency | Version | License |
|---|---|---|
| pytest | 8.4.2 | MIT |
| colorama (Windows) | 0.4.6 | BSD-3-Clause |
| iniconfig | 2.3.1 | MIT |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pluggy | 1.7.0 | MIT |
| Pygments | 2.21.1 | BSD-2-Clause |

These labels document the review environment. No package source or binaries from the listed tools are included in the lab source. Recheck each distribution's own license and notices before bundling or redistributing dependencies.
