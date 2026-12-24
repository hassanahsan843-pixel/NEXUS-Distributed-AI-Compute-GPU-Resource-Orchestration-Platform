import pytest
from conftest import URL

from nexus.platform.config import Service, load_settings


@pytest.mark.parametrize(
    ("service", "variable"),
    [
        ("api", "NEXUS_DATABASE_URL"),
        ("scheduler", "NEXUS_DATABASE_DIRECT_URL"),
        ("worker", "NEXUS_DATABASE_DIRECT_URL"),
    ],
)
def test_each_process_needs_its_own_database_role(
    service: Service, variable: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    other = {"NEXUS_DATABASE_URL", "NEXUS_DATABASE_DIRECT_URL"} - {variable}
    monkeypatch.setenv(other.pop(), URL)
    with pytest.raises(SystemExit) as stop:
        load_settings(service)
    assert stop.value.code == 2
    assert f"{variable} is required" in capsys.readouterr().err
    monkeypatch.setenv(variable, URL)
    assert load_settings(service).database.get_secret_value() == URL


@pytest.mark.parametrize("password", ["", ":postgres", ":Nexus", ":change%2Dme"])
@pytest.mark.parametrize("environment", ["test", "staging", "production"])
def test_default_password_is_refused_outside_local(
    password: str, environment: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NEXUS_DATABASE_URL", f"postgresql+asyncpg://u{password}@db/nexus")
    load_settings("api")
    monkeypatch.setenv("NEXUS_ENVIRONMENT", environment)
    with pytest.raises(SystemExit):
        load_settings("api")
    assert "default" in capsys.readouterr().err


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:hunter22@db/nexus",
        "postgresql+asyncpg://u:hunter22@db",
        "postgresql+asyncpg://u:hunter22@db:x/n",
        "hunter22",
    ],
)
def test_bad_url_is_explained_without_showing_it(
    url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    with pytest.raises(SystemExit):
        load_settings("api")
    out = capsys.readouterr()
    assert "NEXUS_DATABASE_URL must look like" in out.err
    assert "hunter22" not in out.err + out.out


def test_out_of_range_value_names_the_variable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NEXUS_DATABASE_URL", URL)
    monkeypatch.setenv("NEXUS_PORT", "99999")
    with pytest.raises(SystemExit):
        load_settings("api")
    assert "NEXUS_PORT" in capsys.readouterr().err


def test_secrets_are_not_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_DATABASE_URL", URL)
    assert "long-enough" not in repr(load_settings("api"))
