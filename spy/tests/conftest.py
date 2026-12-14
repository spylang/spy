# type: ignore

import shutil
import sys

import hypothesis
import py
import pytest

from spy.util import cleanup_spyc_files

# pytest --hypothesis-profile=...
# "default" is loaded automatically; keep the example count low so the normal
# test run stays fast. Use --hypothesis-profile=stress for thorough fuzzing.
hypothesis.settings.register_profile("default", max_examples=5)
hypothesis.settings.register_profile("dev", max_examples=1, database=None)
hypothesis.settings.register_profile("stress", max_examples=500)

ROOT = py.path.local(__file__).dirpath()
HAVE_EMCC = shutil.which("emcc") is not None


@pytest.hookimpl
def pytest_collection_modifyitems(session, config, items):
    """
    Reorder the test to have a "better" order. In particular:

      - test_zz_mypy.py is always the last, after the subdirectories
      - tests in the root tests/ directory run before tests in subdirectories
      - tests directly in a directory run before tests in its subdirectories
    """

    def key(item):
        filename = item.fspath.relto(ROOT)

        # very slow tests always run last
        if filename == "test_zz_mypy.py":
            return (100, 0)  # last
        elif filename == "test_cli.py":
            return (98, 0)
        elif filename == "test_llwasm.py":
            return (97, 0)

        # Check for markers and assign priority
        if item.get_closest_marker("emscripten") or item.get_closest_marker("pyodide"):
            marker_priority = 90
        elif item.get_closest_marker("C"):
            marker_priority = 80
        elif item.get_closest_marker("doppler"):
            marker_priority = 70
        elif item.get_closest_marker("interp"):
            marker_priority = 60
        else:
            marker_priority = 0

        # Sort by directory depth (fewer slashes = higher priority)
        depth = filename.count("/")
        return (marker_priority, depth)

    items.sort(key=key)


def pytest_addoption(parser):
    parser.addoption(
        "--dump-c", action="store_true", default=False, help="Dump generated C code"
    )
    parser.addoption(
        "--dump-redshift",
        action="store_true",
        default=False,
        help="Dump the redshifted module",
    )
    parser.addoption(
        "--spdb", action="store_true", default=False, help="Enter SPdb on errors"
    )
    parser.addoption(
        "--cleanup",
        action="store_true",
        default=False,
        help="Remove all .spyc cache files from stdlib before running tests",
    )
    parser.addoption(
        "--slow-tests",
        action="store_true",
        default=False,
        help="Also run slow tests on interp/doppler backends",
    )


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown(item):
    # pytest keeps the instances of the test classes alive for the whole
    # session, which means the vm and everything which is stored on self is
    # collected only at the end of the process. Avoid resource leaks by clearing
    # the variables of the test class.
    instance = getattr(item, "instance", None)
    if instance is not None:
        vars(instance).clear()


@pytest.fixture(autouse=True)
def skip_if_no_emcc(request):
    if request.node.get_closest_marker("emscripten") and not HAVE_EMCC:
        pytest.skip("Requires emcc")


@pytest.fixture(scope="session", autouse=True)
def cleanup_spyc_files_fixture(request):
    """
    Remove all .spyc cache files from stdlib if --cleanup option is used.
    """
    if request.config.getoption("--cleanup"):
        stdlib_dir = ROOT.join("..", "..", "stdlib")
        if stdlib_dir.check(dir=True):
            cleanup_spyc_files(stdlib_dir)


@pytest.fixture(scope="session", autouse=True)
def spy_backend_sanity_check_fixture(tmpdir_factory):
    """
    Run SPy backend sanity check at the end of the test session.

    This ensures that the SPy backend can format all AST nodes that were
    compiled during the test run. This runs on every xdist worker.
    """
    from spy.tests.test_backend_spy import run_sanity_check_fixture

    yield
    run_sanity_check_fixture(tmpdir_factory)
