import re

import click
from click.testing import CliRunner


def _run(*args, **kw):
    @click.command()
    @click.option("--pattern", type=click.Regex(**kw))
    @click.argument("text")
    def cli(pattern, text):
        click.echo(repr(bool(pattern.search(text))))

    return CliRunner().invoke(cli, list(args))


def test_compiles_and_matches():
    r = _run("--pattern", r"ab+c", "xxabbbc")
    assert r.exit_code == 0, r.output
    assert r.output.strip() == "True"


def test_invalid_pattern_is_usage_error():
    r = _run("--pattern", "a(", "x")
    assert r.exit_code == 2
    assert "is not a valid regular expression" in r.output


def test_flags():
    assert _run("--pattern", "HELLO", "say hello", flags=re.IGNORECASE).output.strip() == "True"
    assert _run("--pattern", "HELLO", "say hello").output.strip() == "False"


def test_groups_and_passthrough():
    r = _run("--pattern", r"(\w+)", "x", groups=2)
    assert r.exit_code == 2 and "capture group" in r.output
    p = re.compile(r"(a)(b)")
    t = click.Regex(groups=2)
    assert t.convert(p, None, None) is p
    assert t.name == "regex"
