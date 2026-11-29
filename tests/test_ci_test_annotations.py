"""CI failure annotations contain identifiers, never assertion values."""
from scripts.ci_test_annotations import annotate


def test_failed_test_annotations_hide_values_and_escape_control_characters(tmp_path, capsys):
    report = tmp_path / "results.xml"
    report.write_text('''<testsuites><testsuite>
      <testcase classname="tests.test_example" name="test_failure%[case]">
        <failure type="AssertionError" message="private assertion value">private output</failure>
      </testcase>
      <testcase classname="tests.test_example" name="test_error"><error type="RuntimeError" /></testcase>
      <testcase classname="tests.test_example" name="test_pass" />
    </testsuite></testsuites>''')
    annotate(report)
    output = capsys.readouterr().out
    assert "test_failure%25[case] (AssertionError)" in output
    assert "test_error (RuntimeError)" in output
    assert "test_pass" not in output and "private" not in output


def test_missing_junit_is_reported_without_crashing(tmp_path, capsys):
    annotate(tmp_path / "missing.xml")
    assert "report unavailable" in capsys.readouterr().out
