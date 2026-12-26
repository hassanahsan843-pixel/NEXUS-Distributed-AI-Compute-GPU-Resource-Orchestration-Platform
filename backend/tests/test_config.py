import pytest
from conftest import URL

from nexus.platform.config import Service, load_settings


@pytest.mark.parametrize(
    ("service", "variable"),
    [
        ("api", "NEXUS_DATABASE_URL"),
        ("scheduler", "NEXUS_DATABASE_DIRECT_URL"),
        ("worker", "NEXUS_DATABASE_DIRECT_URL"),
        ("migrate", "NEXUS_DATABASE_OWNER_URL"),
    ],
)
def test_each_process_needs_its_own_database_role(
    service: Service, variable: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for other in {"NEXUS_DATABASE_URL", "NEXUS_DATABASE_DIRECT_URL", "NEXUS_DATABASE_OWNER_URL"} - {variable}:
        monkeypatch.setenv(other, URL)
    monkeypatch.delenv(variable, raising=False)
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


@pytest.mark.parametrize("name", ["NEXUS_DATABASE_API_PASSWORD", "NEXUS_DATABASE_SYSTEM_PASSWORD"])
@pytest.mark.parametrize("password", ["", "Nexus"])
def test_roles_never_get_a_default_password(
    name: str, password: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NEXUS_DATABASE_OWNER_URL", URL)
    monkeypatch.setenv(name, "long-enough")
    load_settings("migrate")
    monkeypatch.setenv(name, password)
    with pytest.raises(SystemExit):
        load_settings("migrate")
    assert name in capsys.readouterr().err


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


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("NEXUS_REDIS_URL", None),
        ("NEXUS_REDIS_URL", "http://hunter22@redis"),
        ("NEXUS_JWT_PRIVATE_KEY", None),
        ("NEXUS_JWT_PRIVATE_KEY", "hunter22"),
        ("NEXUS_JWT_PREVIOUS_KEY", "hunter22"),
        ("NEXUS_DATABASE_DIRECT_URL", None),
    ],
)
def test_the_api_needs_redis_a_signing_key_and_the_system_role(
    name: str, value: str | None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NEXUS_DATABASE_URL", URL)
    load_settings("api")
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit):
        load_settings("api")
    error = capsys.readouterr().err
    assert name in error
    assert "hunter22" not in error


@pytest.mark.parametrize(
    ("proxies", "works"), [("10.0.0.5, 10.1.0.0/16", True), ("*", False), ("web", False)]
)
def test_only_named_addresses_are_trusted_as_proxies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], proxies: str, works: bool
) -> None:
    monkeypatch.setenv("NEXUS_DATABASE_DIRECT_URL", "postgresql+asyncpg://nexus_system:x@db:5432/nexus")
    monkeypatch.setenv("NEXUS_TRUSTED_PROXIES", proxies)
    if works:
        assert load_settings("worker").trusted_proxies == proxies
        return
    with pytest.raises(SystemExit):
        load_settings("worker")
    assert "NEXUS_TRUSTED_PROXIES must look like" in capsys.readouterr().err
