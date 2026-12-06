import click
import pytest
from click.testing import CliRunner


def _run(*args, **kw):
    @click.command()
    @click.option("--size", type=click.ByteSize(**kw))
    def cli(size):
        click.echo(repr(size))

    return CliRunner().invoke(cli, list(args))


@pytest.mark.parametrize("raw,n", [("10MB", 10_000_000), ("512KiB", 524_288), ("10 mb", 10_000_000), ("2GiB", 2 * 1024**3), ("1.5KB", 1500), ("0.5KiB", 512), ("42", 42), ("7B", 7)])
def test_valid_sizes(raw, n):
    r = _run("--size", raw)
    assert r.exit_code == 0, r.output
    assert r.output.strip() == str(n)


@pytest.mark.parametrize("raw", ["-1MB", "10XB", "", "MB"])
def test_invalid_sizes(raw):
    r = _run("--size", raw)
    assert r.exit_code == 2 and "is not a valid size" in r.output


def test_max_and_passthrough():
    r = _run("--size", "2MB", max=1_000_000)
    assert r.exit_code == 2 and "exceeds the maximum" in r.output
    t = click.ByteSize(max=10)
    assert t.convert(5, None, None) == 5
    assert t.name == "size"
