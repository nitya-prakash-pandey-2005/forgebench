import click
import pytest
from click.testing import CliRunner


def _run(*args):
    @click.command()
    @click.option("--timeout", type=click.Duration())
    def cli(timeout):
        click.echo(repr(timeout))

    return CliRunner().invoke(cli, list(args))


@pytest.mark.parametrize("raw,seconds", [("1h30m", 5400), ("45s", 45), ("2d", 172800), ("30m1h", 5400), ("10M", 600), ("90", 90)])
def test_valid_durations(raw, seconds):
    r = _run("--timeout", raw)
    assert r.exit_code == 0, r.output
    assert r.output.strip() == str(seconds)


@pytest.mark.parametrize("raw", ["abc", "5x", "-5s", "1.5h", "1h1h", ""])
def test_invalid_durations(raw):
    r = _run("--timeout", raw)
    assert r.exit_code == 2
    assert "is not a valid duration" in r.output


def test_int_passthrough_and_name():
    t = click.Duration()
    assert t.convert(7, None, None) == 7
    assert t.name == "duration"
