import pytest

from app.config import ProvidersConfig, Settings, expand_env, load_providers


def test_expand_uses_env_value(monkeypatch):
    monkeypatch.setenv("SOME_URL", "http://a:1")
    assert expand_env("${SOME_URL}/v1") == "http://a:1/v1"


def test_expand_uses_default_when_unset_or_empty(monkeypatch):
    monkeypatch.delenv("SOME_URL", raising=False)
    assert expand_env("${SOME_URL:-http://d:2}/v1") == "http://d:2/v1"
    monkeypatch.setenv("SOME_URL", "")
    assert expand_env("${SOME_URL:-http://d:2}") == "http://d:2"


def test_expand_unset_without_default_is_empty(monkeypatch):
    monkeypatch.delenv("SOME_URL", raising=False)
    assert expand_env("x${SOME_URL}y") == "xy"


def test_git_sha_defaults_to_dev(monkeypatch):
    monkeypatch.delenv("GIT_SHA", raising=False)
    assert Settings(_env_file=None).git_sha == "dev"


def test_git_sha_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("GIT_SHA", "abc1234")
    assert Settings(_env_file=None).git_sha == "abc1234"


def test_repo_providers_file_loads(monkeypatch):
    monkeypatch.delenv("SASTA_SHARED_SECRET", raising=False)
    monkeypatch.setenv("MOCK_URL", "http://mock:9000")
    config = load_providers("providers.yaml")
    assert isinstance(config, ProvidersConfig)
    assert config.providers["mock"].base_url == "http://mock:9000/v1"
    assert config.providers["sasta"].headers == {}
    assert config.providers["hf"].api_key_env == "HF_TOKEN"
    assert [t.provider for t in config.aliases["small"]] == ["sasta", "hf"]
    assert [t.provider for t in config.aliases["main"]] == ["hf", "sasta"]


def test_secret_header_kept_when_set(monkeypatch):
    monkeypatch.setenv("SASTA_SHARED_SECRET", "s3")
    assert load_providers("providers.yaml").providers["sasta"].headers == {"X-Shared-Secret": "s3"}


def test_alias_with_unknown_provider_is_rejected(tmp_path):
    path = tmp_path / "p.yaml"
    path.write_text("providers: {}\naliases:\n  a: [{provider: nope, model: m}]\n")
    with pytest.raises(ValueError, match="unknown provider"):
        load_providers(path)


def write_yaml(tmp_path, header_value: str) -> str:
    path = tmp_path / "p.yaml"
    path.write_text(
        "providers:\n"
        "  p:\n"
        "    base_url: http://x\n"
        f'    headers: {{X-Secret: "{header_value}"}}\n'
        "aliases:\n"
        "  a: [{provider: p, model: m}]\n"
    )
    return str(path)


def test_secret_with_yaml_characters_survives_expansion(monkeypatch, tmp_path):
    monkeypatch.setenv("MY_SECRET", "a: b} # [c], {d}")
    config = load_providers(write_yaml(tmp_path, "${MY_SECRET}"))
    assert config.providers["p"].headers == {"X-Secret": "a: b} # [c], {d}"}


def test_numeric_secret_stays_a_string(monkeypatch, tmp_path):
    monkeypatch.setenv("MY_SECRET", "12345")
    config = load_providers(write_yaml(tmp_path, "${MY_SECRET}"))
    assert config.providers["p"].headers == {"X-Secret": "12345"}


def test_alias_with_no_targets_is_rejected(tmp_path):
    path = tmp_path / "p.yaml"
    path.write_text("providers: {}\naliases:\n  a: []\n")
    with pytest.raises(ValueError, match="no targets"):
        load_providers(path)


def test_provider_timeout_defaults_to_60(tmp_path):
    assert load_providers(write_yaml(tmp_path, "x")).providers["p"].timeout_s == 60
