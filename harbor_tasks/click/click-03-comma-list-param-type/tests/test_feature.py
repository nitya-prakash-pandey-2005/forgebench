import click
from click.testing import CliRunner


def _cli(**kw):
    @click.command()
    @click.option("--items", type=click.CommaList(**kw), default="")
    def cli(items):
        click.echo(repr(items))

    return cli


def test_split_and_strip():
    r = CliRunner().invoke(_cli(), ["--items", " a, b ,c"])
    assert r.exit_code == 0, r.output
    assert r.output.strip() == repr(("a", "b", "c"))


def test_empty_string_and_empty_items():
    assert CliRunner().invoke(_cli(), []).output.strip() == repr(())
    for bad in ["a,,b", "a,"]:
        r = CliRunner().invoke(_cli(), ["--items", bad])
        assert r.exit_code == 2 and "empty item" in r.output


def test_typed_items():
    r = CliRunner().invoke(_cli(item_type=int), ["--items", "1,2,3"])
    assert r.output.strip() == repr((1, 2, 3))
    assert CliRunner().invoke(_cli(item_type=int), ["--items", "1,x"]).exit_code == 2


def test_unique_and_sequence_input():
    r = CliRunner().invoke(_cli(unique=True), ["--items", "a,b,a"])
    assert r.exit_code == 2 and "duplicate item" in r.output
    t = click.CommaList(item_type=int)
    assert t.convert(["4", "5"], None, None) == (4, 5)
    assert t.name == "list"
