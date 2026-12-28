"""The numbers on the public page and in the README are the ones in the result files."""

import json

from scripts import measured


def test_the_page_has_the_numbers_of_the_result_files():
    assert json.loads(measured.PAGE_DATA.read_text()) == measured.collect()


def test_the_readme_has_the_same_numbers():
    readme = (measured.ROOT / "README.md").read_text()
    numbers = measured.collect()
    fastest, killed, hang = numbers["load"][-1], numbers["killed"], numbers["hang"]
    for text in (
        f"{fastest['answered']:,} of {fastest['sent']:,}",
        f"{fastest['gateway_p50_ms']:.1f} ms",
        f"{fastest['direct_p50_ms']:.1f} ms",
        f"{killed['answered']:,} of {killed['sent']:,}",
        f"{hang['before_p50_ms']:,.0f} ms",
        f"{hang['after_p50_ms']:,.0f} ms",
    ):
        assert text in readme


def test_the_rollback_time_is_the_one_in_the_deployment_document():
    document = (measured.ROOT / "docs" / "DEPLOYMENT.md").read_text()
    assert f"put the previous image back after {measured.ROLLBACK_S} s" in document


def test_every_result_file_is_named_in_the_load_test_document():
    document = (measured.ROOT / "docs" / "load-test.md").read_text()
    assert [file.name for file in measured.RESULTS.iterdir() if file.name not in document] == []
