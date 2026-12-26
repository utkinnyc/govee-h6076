# Releasing govee-h6076

## Before the first public upload

1. In the GitHub repository settings, restrict the `pypi` environment to version tags
   matching `v*`. Limit who can create those tags.
2. In the intended maintainer's [PyPI publishing settings](https://pypi.org/manage/account/publishing/),
   add a pending GitHub publisher using these exact values.

   | Field | Value |
   | --- | --- |
   | PyPI project | `govee-h6076` |
   | Owner | `utkinnyc` |
   | Repository | `govee-h6076` |
   | Workflow filename | `release.yml` |
   | Environment | `pypi` |

3. Inspect the CI artifacts on the release commit. PyPI will distribute the wheels,
   the README, package metadata and the source archive including the Rust code publicly,
   even while GitHub remains private. Review the first release before tagging it.

A [pending publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
creates the project on its first successful upload. It does not reserve the name.
If the project already exists, configure its publisher in the project's settings instead.
No repository API token is required.

## Release a version

1. Update the package version in the root `Cargo.toml` and `src/govee_h6076/__init__.py`.
   Run `cargo check` to update `Cargo.lock`. Version the core separately when it changes.
2. Merge the reviewed changes and check the build on main. Tag the exact tested commit
   with `v` followed by the installed version. For example, for version 0.1.1,
   use `git tag v0.1.1 <tested-commit>` and `git push origin v0.1.1`.
   The private GitHub release tag `v0.1.0` already exists.
3. Check the PyPI files and the matching GitHub release. The tag run tests the source
   archive and wheels, then passes those files to a separate OIDC publishing job.
   If registration is missing, complete it and rerun the failed job. If PyPI has
   already accepted any files, inspect the release before retrying. Never replace
   a published file or move a release tag.
