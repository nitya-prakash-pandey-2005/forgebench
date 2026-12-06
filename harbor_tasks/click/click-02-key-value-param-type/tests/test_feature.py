import click
from click.testing import CliRunner


def _cli(value_type=None):
    @click.command()
    @click.option("--set", "pairs", type=click.KeyValue(value_type), multiple=True)
    def cli(pairs):
        click.echo(repr(dict(pairs)))

    return cli


def test_pairs_and_first_equals_split():
    r = CliRunner().invoke(_cli(), ["--set", "a=1", "--set", " b =x=y", "--set", "empty="])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == repr({"a": "1", "b": "x=y", "empty": ""})


def test_missing_equals_or_key_fails():
    for bad in ["novalue", "=v"]:
        r = CliRunner().invoke(_cli(), ["--set", bad])
        assert r.exit_code == 2
        assert "expected KEY=VALUE" in r.output


def test_value_type_conversion():
    r = CliRunner().invoke(_cli(int), ["--set", "n=3"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == repr({"n": 3})
    bad = CliRunner().invoke(_cli(int), ["--set", "n=three"])
    assert bad.exit_code == 2


def test_passthrough_and_name():
    t = click.KeyValue()
    assert t.convert(("k", "v"), None, None) == ("k", "v")
    assert t.name == "key=value"
