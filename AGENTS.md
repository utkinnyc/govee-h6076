# H6076 integration

- The shared protocol lives in `rust/core`. Keep it free of Python, platform dependencies and allocation. Run its tests, rustfmt and a build for `riscv32imafc-unknown-none-elf`.
- Python maintainers own the root Cargo package, PyO3 bindings, Python sources and tests. Preserve the public API. Build the wheel and sdist, install outside the source tree and run `python -B -m unittest discover -s tests` against each.
- Release maintainers own `.github/workflows` and publishing instructions. Run actionlint, exercise the package checks, and keep upload permissions in the version-tag publisher only.
- The ESP32 consumer maintains a versioned snapshot of just `rust/core`. Compare its files with the source before updating. Check firmware logic on the host, then build the RAM and continuous profiles against synthetic targets.
