"""The root `_dependency_overrides_guard` (tests/conftest.py): a test that leaves `app.dependency_overrides` changed fails
at its own teardown, naming the key and where the override was written, and the next test sees the app as before; an
override set by a wider-scope fixture is part of the snapshot and is not a leak."""

import pytest

pytest_plugins = ["pytester"]

CONFTEST = "from tests.conftest import _dependency_overrides_guard  # noqa: F401\n"
HEAD = '''
import pytest
from app.main import app
from app.shared.clock import moscow_now
from app.shared.http_auth import authenticated_principal
'''


def _run(pytester, body: str):
    pytester.makeconftest(CONFTEST)
    pytester.makepyfile(test_inner=HEAD + body)
    return pytester.runpytest_inprocess("-p", "no:cacheprovider", "-p", "no:randomly")


def test_a_leaking_test_errors_at_its_teardown_and_the_next_test_sees_a_clean_app(pytester):
    result = _run(pytester, '''
def test_leaks():
    app.dependency_overrides[authenticated_principal] = lambda: None


def test_next():
    assert authenticated_principal not in app.dependency_overrides
''')
    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(["*authenticated_principal: *test_inner.py:*"])


def test_an_override_of_a_module_scope_fixture_is_not_a_leak(pytester):
    result = _run(pytester, '''
@pytest.fixture(scope="module")
def wide():
    app.dependency_overrides[moscow_now] = lambda: None
    yield
    app.dependency_overrides.pop(moscow_now)


def test_one(wide):
    assert moscow_now in app.dependency_overrides


def test_two(wide):
    assert moscow_now in app.dependency_overrides


def test_gone_after_the_module():
    pass
''')
    result.assert_outcomes(passed=3)


def test_a_test_that_replaces_or_drops_a_wider_override_is_named_and_the_app_is_restored(pytester):
    result = _run(pytester, '''
@pytest.fixture(scope="module")
def wide():
    app.dependency_overrides[moscow_now] = lambda: 1
    yield
    app.dependency_overrides.pop(moscow_now)


def test_replaces(wide):
    app.dependency_overrides[moscow_now] = lambda: 2


def test_drops(wide):
    app.dependency_overrides.pop(moscow_now)


def test_sees_the_original(wide):
    assert app.dependency_overrides[moscow_now]() == 1
''')
    result.assert_outcomes(passed=3, errors=2)
    result.stdout.fnmatch_lines(["*moscow_now: *test_inner.py:*", "*moscow_now: removed*"])


def test_a_clean_test_passes_untouched(pytester):
    result = _run(pytester, '''
def test_clean():
    app.dependency_overrides[moscow_now] = lambda: None
    app.dependency_overrides.pop(moscow_now)
''')
    result.assert_outcomes(passed=1)
