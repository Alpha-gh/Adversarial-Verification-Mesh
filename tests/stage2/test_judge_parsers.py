# Stage 2 · Sandbox & judge tests · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

"""Unit tests for pure-function log, JSONPath, and CSV metric extractors."""

from __future__ import annotations

import pytest

from mesh.contracts import OutputKind, OutputSpec
from mesh.judge.parsers import (
    DEFAULT_MAX_INPUT_LENGTH,
    DEFAULT_MAX_PATTERN_LENGTH,
    extract_csv_cell,
    extract_jsonpath,
    extract_regex,
    extract_regex_with_timeout,
    parse_output_spec,
)


def test_extract_regex_prompt_example() -> None:
    res = extract_regex("Test acc: 86.4\n", r"Test acc: ([0-9.]+)")
    assert res.is_found
    assert res.status == "found"
    assert res.value == pytest.approx(86.4)
    assert res.raw == "86.4"


def test_extract_regex_occurrence_first_vs_last() -> None:
    log = "Epoch 1 acc: 0.710\nEpoch 2 acc: 0.864\n"
    first = extract_regex(log, r"acc: ([0-9.]+)", occurrence="first")
    last = extract_regex(log, r"acc: ([0-9.]+)", occurrence="last")
    assert first.is_found and first.value == pytest.approx(0.710)
    assert last.is_found and last.value == pytest.approx(0.864)


def test_extract_regex_missing_match_returns_not_found() -> None:
    res = extract_regex("loss: 0.123", r"Test acc: ([0-9.]+)")
    assert not res.is_found
    assert res.status == "not_found"
    assert res.value is None


def test_extract_regex_unmatched_optional_group_returns_not_found() -> None:
    res = extract_regex("acc: N/A", r"acc: (?:([0-9.]+)|N/A)")
    assert not res.is_found
    assert res.status == "not_found"
    assert res.value is None


def test_extract_regex_invalid_and_non_numeric_return_typed_errors() -> None:
    assert extract_regex("acc: 1", r"[unclosed").status == "error"
    assert extract_regex("acc: 1", r"acc: [0-9]+").status == "error"
    assert extract_regex("acc: 1", "").status == "error"
    assert extract_regex("acc: abc", r"acc: (\w+)").status == "error"
    assert extract_regex("acc: nan", r"acc: (\w+)").status == "error"
    assert extract_regex("acc: inf", r"acc: (\w+)").status == "error"


def test_extract_regex_length_caps() -> None:
    oversized_text = "x" * (DEFAULT_MAX_INPUT_LENGTH + 1)
    res_text = extract_regex(oversized_text, r"x(y)")
    assert res_text.status == "error"
    assert not res_text.is_found

    oversized_pat = "(" + "a" * DEFAULT_MAX_PATTERN_LENGTH + ")"
    res_pat = extract_regex("a", oversized_pat)
    assert res_pat.status == "error"
    assert not res_pat.is_found


def test_extract_jsonpath_nested_and_filter() -> None:
    payload = '{"metrics": [{"split": "train", "acc": 0.95}, {"split": "test", "acc": 0.864}]}'
    res = extract_jsonpath(payload, "$.metrics[?(@.split=='test')].acc")
    assert res.is_found
    assert res.value == pytest.approx(0.864)

    res_obj = extract_jsonpath({"a": {"b": "91.2"}}, "$.a.b")
    assert res_obj.is_found
    assert res_obj.value == pytest.approx(91.2)


def test_extract_jsonpath_missing_and_errors() -> None:
    assert extract_jsonpath('{"a": 1}', "$.b").status == "not_found"
    assert extract_jsonpath("{bad json", "$.a").status == "error"
    assert extract_jsonpath('{"a": 1}', "$.[invalid").status == "error"
    assert extract_jsonpath('{"a": true}', "$.a").status == "error"
    assert extract_jsonpath('{"a": null}', "$.a").status == "error"
    assert extract_jsonpath('{"a": "nope"}', "$.a").status == "error"
    assert extract_jsonpath("x" * (DEFAULT_MAX_INPUT_LENGTH + 1), "$.a").status == "error"
    assert extract_jsonpath('{"a": 1}', "$." + "a" * DEFAULT_MAX_PATTERN_LENGTH).status == "error"


def test_extract_csv_cell_header_and_index() -> None:
    csv_text = "epoch,train_acc,test_acc\n1,0.80,0.75\n2,0.92,0.864\n"
    res_header = extract_csv_cell(csv_text, row=1, column="test_acc")
    assert res_header.is_found
    assert res_header.value == pytest.approx(0.864)

    res_last = extract_csv_cell(csv_text, row=-1, column=2)
    assert res_last.is_found
    assert res_last.value == pytest.approx(0.864)

    tsv_text = "0.5\t0.864\n"
    res_no_header = extract_csv_cell(tsv_text, row=0, column=1, delimiter="\t", has_header=False)
    assert res_no_header.is_found
    assert res_no_header.value == pytest.approx(0.864)


def test_extract_csv_cell_missing_and_errors() -> None:
    csv_text = "epoch,test_acc\n1,0.864\n"
    assert extract_csv_cell("", row=0, column=0).status == "not_found"
    assert extract_csv_cell("epoch,test_acc\n", row=0, column="test_acc").status == "not_found"
    assert extract_csv_cell(csv_text, row=0, column="missing").status == "not_found"
    assert extract_csv_cell(csv_text, row=5, column="test_acc").status == "not_found"
    assert extract_csv_cell(csv_text, row=0, column=9).status == "not_found"

    assert extract_csv_cell(csv_text, row=0, column="test_acc", has_header=False).status == "error"
    assert extract_csv_cell(csv_text, delimiter="::").status == "error"
    assert extract_csv_cell("a,b\n1,nope\n", row=0, column="b").status == "error"
    assert extract_csv_cell("a" * (DEFAULT_MAX_INPUT_LENGTH + 1)).status == "error"


def test_parse_output_spec_csv_cell_patterns_and_type_guards() -> None:
    csv_text = "epoch,train_acc,test_acc\n1,0.80,0.75\n2,0.92,0.864\n"

    res_row_col = parse_output_spec(
        OutputSpec(kind=OutputKind.CSV_CELL, pattern="-1:test_acc"),
        csv_text,
    )
    assert res_row_col.is_found and res_row_col.value == pytest.approx(0.864)

    res_col_only = parse_output_spec(
        OutputSpec(kind=OutputKind.CSV_CELL, pattern="train_acc"),
        csv_text,
    )
    assert res_col_only.is_found and res_col_only.value == pytest.approx(0.80)

    tsv_text = "0.5\t0.912\n"
    res_json = parse_output_spec(
        OutputSpec(
            kind=OutputKind.CSV_CELL,
            pattern='{"row": 0, "column": 1, "delimiter": "\\t", "has_header": false}',
        ),
        tsv_text,
    )
    assert res_json.is_found and res_json.value == pytest.approx(0.912)

    # Boolean / string-bool type confusion is rejected cleanly
    assert (
        parse_output_spec(
            OutputSpec(kind=OutputKind.CSV_CELL, pattern='{"row": true, "column": "test_acc"}'),
            csv_text,
        ).status
        == "error"
    )
    assert (
        parse_output_spec(
            OutputSpec(kind=OutputKind.CSV_CELL, pattern='{"row": 0, "column": false}'),
            csv_text,
        ).status
        == "error"
    )
    assert (
        parse_output_spec(
            OutputSpec(
                kind=OutputKind.CSV_CELL,
                pattern='{"row": 0, "column": 0, "has_header": "false"}',
            ),
            csv_text,
        ).status
        == "error"
    )


def test_extract_regex_occurrence_only_single_multiple_missing_and_invalid() -> None:
    single = extract_regex("Test acc: 0.864\n", r"acc:\s*([0-9.]+)", occurrence="only")
    assert single.is_found and single.value == pytest.approx(0.864)

    multi_log = "Epoch 1 acc: 0.710\nEpoch 2 acc: 0.864\n"
    ambiguous = extract_regex(multi_log, r"acc:\s*([0-9.]+)", occurrence="only")
    assert not ambiguous.is_found
    assert ambiguous.status == "not_found"
    assert ambiguous.reason is not None and "ambiguous match" in ambiguous.reason

    missing = extract_regex("loss: 0.25", r"acc:\s*([0-9.]+)", occurrence="only")
    assert missing.status == "not_found"

    bad_mode = extract_regex("acc: 0.5", r"acc:\s*([0-9.]+)", occurrence="second")  # type: ignore[arg-type]
    assert bad_mode.status == "error"
    assert bad_mode.reason is not None and "invalid occurrence" in bad_mode.reason

    bad_num = extract_regex("acc: NaN", r"acc:\s*(\w+)", occurrence="only")
    assert bad_num.status == "error"


def test_extract_regex_with_timeout_occurrence_modes() -> None:
    multi_log = "Epoch 1 acc: 0.710\nEpoch 2 acc: 0.864\n"
    assert extract_regex_with_timeout(
        "Test acc: 0.864\n", r"acc:\s*([0-9.]+)", occurrence="only"
    ).value == pytest.approx(0.864)
    ambiguous = extract_regex_with_timeout(multi_log, r"acc:\s*([0-9.]+)", occurrence="only")
    assert ambiguous.status == "not_found"
    assert ambiguous.reason is not None and "ambiguous match" in ambiguous.reason
    assert extract_regex_with_timeout(
        multi_log, r"acc:\s*([0-9.]+)", occurrence="first"
    ).value == pytest.approx(0.710)
    assert extract_regex_with_timeout(
        multi_log, r"acc:\s*([0-9.]+)", occurrence="last"
    ).value == pytest.approx(0.864)
    assert (
        extract_regex_with_timeout(
            multi_log,
            r"acc:\s*([0-9.]+)",
            occurrence="invalid",  # type: ignore[arg-type]
        ).status
        == "error"
    )


def test_extract_jsonpath_occurrence_only_first_last_and_invalid() -> None:
    payload = '{"runs": [{"acc": 0.71}, {"acc": 0.864}]}'
    assert extract_jsonpath(
        '{"runs": [{"acc": 0.864}]}', "$.runs[*].acc", occurrence="only"
    ).value == pytest.approx(0.864)
    ambiguous = extract_jsonpath(payload, "$.runs[*].acc", occurrence="only")
    assert ambiguous.status == "not_found"
    assert ambiguous.reason is not None and "ambiguous match" in ambiguous.reason
    assert extract_jsonpath(payload, "$.runs[*].acc", occurrence="first").value == pytest.approx(
        0.71
    )
    assert extract_jsonpath(payload, "$.runs[*].acc", occurrence="last").value == pytest.approx(
        0.864
    )
    assert extract_jsonpath(payload, "$.runs[*].missing", occurrence="only").status == "not_found"
    assert extract_jsonpath(payload, "$.runs[*].acc", occurrence="bogus").status == "error"  # type: ignore[arg-type]


def test_parse_output_spec_respects_occurrence_attribute_and_backward_compat() -> None:
    from types import SimpleNamespace

    multi_log = "Epoch 1 acc: 0.710\nEpoch 2 acc: 0.864\n"
    spec_default = OutputSpec(kind=OutputKind.REGEX, pattern=r"acc:\s*([0-9.]+)")
    # Default/ONLY rejects multiple matches as ambiguous
    res_default = parse_output_spec(spec_default, multi_log)
    assert res_default.status == "not_found"
    assert res_default.reason is not None and "ambiguous match" in res_default.reason

    # Upstream-like OutputSpec objects carrying .occurrence attribute
    for mode, expected in (("only", None), ("first", 0.710), ("last", 0.864)):
        fake_spec = SimpleNamespace(
            kind=OutputKind.REGEX, pattern=r"acc:\s*([0-9.]+)", occurrence=mode
        )
        res = parse_output_spec(fake_spec, multi_log)  # type: ignore[arg-type]
        if expected is None:
            assert res.status == "not_found"
        else:
            assert res.is_found and res.value == pytest.approx(expected)


def test_parser_helpers_default_occurrence_is_only() -> None:
    multi_log = "Epoch 1 acc: 0.710\nEpoch 2 acc: 0.864\n"
    multi_json = '{"runs": [{"acc": 0.710}, {"acc": 0.864}]}'

    # extract_regex defaults to occurrence='only'
    r_single = extract_regex("Test acc: 0.864\n", r"acc:\s*([0-9.]+)")
    assert r_single.is_found and r_single.value == pytest.approx(0.864)
    r_multi = extract_regex(multi_log, r"acc:\s*([0-9.]+)")
    assert r_multi.status == "not_found"
    assert r_multi.reason is not None and "ambiguous" in r_multi.reason

    # extract_jsonpath defaults to occurrence='only'
    j_single = extract_jsonpath('{"runs": [{"acc": 0.864}]}', "$.runs[*].acc")
    assert j_single.is_found and j_single.value == pytest.approx(0.864)
    j_multi = extract_jsonpath(multi_json, "$.runs[*].acc")
    assert j_multi.status == "not_found"
    assert j_multi.reason is not None and "ambiguous" in j_multi.reason

    # extract_regex_with_timeout defaults to occurrence='only'
    t_single = extract_regex_with_timeout("Test acc: 0.864\n", r"acc:\s*([0-9.]+)")
    assert t_single.is_found and t_single.value == pytest.approx(0.864)
    t_multi = extract_regex_with_timeout(multi_log, r"acc:\s*([0-9.]+)")
    assert t_multi.status == "not_found"
    assert t_multi.reason is not None and "ambiguous" in t_multi.reason
