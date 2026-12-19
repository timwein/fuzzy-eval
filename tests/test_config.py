import pytest

from fuzzy_eval import config
from fuzzy_eval.io import data_repo


def test_registry_lists_exact_ids_for_the_four_models():
    registry = config.load_models()
    assert {name: spec.id for name, spec in registry.models.items()} == {
        "haiku": "claude-haiku-5-5",
        "sonnet": "claude-sonnet-5-5",
        "opus": "claude-opus-5-5",
        "fable": "claude-fable-5-2",
    }
    for spec in registry.models.values():
        assert spec.prices.output > spec.prices.input > spec.prices.cache_read > 0
        assert spec.prices.cache_write_5m == pytest.approx(spec.prices.input * 1.25)


def test_resolve_accepts_a_registry_name_or_an_exact_id_only():
    registry = config.load_models()
    assert registry.resolve("opus").id == "claude-opus-5-5"
    assert registry.resolve("claude-opus-5-5").name == "opus"
    for alias in ("claude-opus", "opus-latest", "OPUS", ""):
        with pytest.raises(config.ConfigError, match="unknown model"):
            registry.resolve(alias)


def test_long_prompt_tier_applies_above_the_threshold_only():
    haiku = config.load_models().models["haiku"]
    assert haiku.prices_for(100_000).input == 0.10
    assert haiku.prices_for(100_001).input == 0.50
    opus = config.load_models().models["opus"]
    assert opus.prices_for(900_000) == opus.prices


def test_defaults_carry_the_phase_1_values():
    defaults = config.load_defaults()
    assert defaults.max_run_usd == 35
    assert defaults.max_tokens > 0
    assert (defaults.samples.side_by_side, defaults.samples.automated) == (1, 3)
    assert defaults.tools["none"] == []
    assert [tool["name"] for tool in defaults.tools["search_code"]] == [
        "web_search",
        "code_execution",
    ]


def test_api_key_comes_from_the_environment_only(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("FUZZY_EVAL_API_KEY=from-a-file\n")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(config.ConfigError, match="FUZZY_EVAL_API_KEY is not set"):
        config.api_key()
    monkeypatch.setenv("FUZZY_EVAL_API_KEY", "from-the-shell")
    assert config.api_key() == "from-the-shell"


def test_data_path_unset_means_examples_only():
    assert data_repo.data_dir_from_env() is None
    repo = data_repo.open_data_repo()
    assert repo.root == config.EXAMPLES_DIR
    with pytest.raises(data_repo.DataPathError, match="Results never live in this repository"):
        _ = repo.results_dir


def test_data_path_outside_the_repo_is_used(monkeypatch, tmp_path):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(tmp_path))
    repo = data_repo.open_data_repo()
    assert repo.root == tmp_path.resolve()
    assert repo.results_dir == tmp_path.resolve() / "results"
    assert repo.manifest_path == tmp_path.resolve() / "inputs" / "MANIFEST.yaml"


def test_data_path_that_does_not_exist_is_a_clear_error(monkeypatch, tmp_path):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(tmp_path / "missing"))
    with pytest.raises(data_repo.DataPathError, match="not a directory"):
        data_repo.data_dir_from_env()


@pytest.mark.parametrize("inside", [".", "examples", "src/fuzzy_eval"])
def test_data_path_inside_this_repo_is_a_clear_error(monkeypatch, inside):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(config.REPO_ROOT / inside))
    with pytest.raises(data_repo.DataPathError, match="inside this repository"):
        data_repo.data_dir_from_env()


def test_data_path_reached_through_a_symlink_is_still_caught(monkeypatch, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(config.REPO_ROOT / "examples", target_is_directory=True)
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(link))
    with pytest.raises(data_repo.DataPathError, match="inside this repository"):
        data_repo.data_dir_from_env()
