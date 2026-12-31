# Self-test

Run the integration test from the YAE checkout.

```bash
yae self-test
```

The test uses the [minimal project](../tests/fixtures/minimal_project) in a temporary directory.
It invokes the launcher and exercises generation, configuration and a real build. The fixture
stages library content beside the executable, so the [build requirements](getting-started.md#requirements)
include Python 3.12 or newer on the build host.

It also adds a second member, builds both defaults, runs targets across the workspace
and checks that conflicting build types are rejected.

Use `--yae-root PATH` to select a specific checkout containing the fixtures. See the
[self-test implementation](../src/yae/tests/self_test.py) for the checks and
[content staging](project-model.md#copying-directories-after-build) for the expected behaviour.

## Unit tests

From the YAE checkout, run the [test suite](../tests) with uv.

```bash
uv run pytest
```
