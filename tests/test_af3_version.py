from pathlib import Path
import shlex

import pytest
from pydantic import ValidationError

from af3_tui.backend import script
from af3_tui.backend.models import JobSpec


def test_job_version_round_trip():
    assert JobSpec().af3_version == "hw"
    assert JobSpec.model_validate(JobSpec(af3_version="bh").model_dump()).af3_version == "bh"
    with pytest.raises(ValidationError):
        JobSpec(af3_version="unknown")


def test_job_template_matches_version(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(script, "templates_dir", lambda: tmp_path)
    for version in ("hw", "bh"):
        template = tmp_path / f"{version}_version" / "job_run.sh.j2"
        with pytest.raises(FileNotFoundError, match=f"AF3 execution script {version}"):
            script.job_template_path(JobSpec(af3_version=version))
        template.parent.mkdir()
        template.touch()
        assert script.job_template_path(JobSpec(af3_version=version)) == template


@pytest.mark.parametrize(
    ("version", "run_inference"),
    [("hw", True), ("bh", True), ("bh", False)],
)
def test_submit_uses_configured_dsub(version, run_inference, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from af3_tui.backend import dsub
    from af3_tui.backend.models import EntitySpec, EntityType

    store = SimpleNamespace(
        materialize=lambda *args, **kwargs: tmp_path,
        update_status=lambda *args, **kwargs: None,
    )
    submitter = dsub.DsubSubmitter(store)
    submitter.dsub_bin = "/site/bin/dsub"
    monkeypatch.setattr(dsub.shutil, "which", lambda binary: binary)

    def run(command, **kwargs):
        assert command == ["/site/bin/dsub", "--script", "job_run.sh"]
        assert kwargs["cwd"] == str(tmp_path)
        return SimpleNamespace(stdout="Submit job <12345> successfully", stderr="", returncode=0)

    monkeypatch.setattr(dsub.subprocess, "run", run)
    spec = JobSpec(
        af3_version=version,
        run_inference=run_inference,
        entities=[EntitySpec(
            entity_type=EntityType.PROTEIN, sequence="AC",
            unpaired_msa="", paired_msa="", templates=[],
        )],
    )
    result = submitter.submit(spec)
    assert result.ok
    assert result.dsub_job_id == "12345"


def test_bh_history_recovers_missing_job_id(tmp_path):
    from af3_tui.backend.store import JobStore

    store = JobStore(root=tmp_path)
    job_dir = tmp_path / "old-job"
    job_dir.mkdir()
    store.write_meta(
        job_dir,
        {
            "job_id": job_dir.name,
            "status": "submitted",
            "dsub_job_id": None,
            "spec": {"af3_version": "bh"},
            "submit_output": '{"job_id": "12345", "directory": "/jobs/12345"}\nwarning',
        },
    )

    assert store.list_jobs()[0]["dsub_job_id"] == "12345"


def test_bh_template_uses_existing_allocation():
    spec = JobSpec(af3_version="bh", model_dir="/custom model")
    spec.dsub.name = "bh-test"
    spec.dsub.queue = "test-queue"
    spec.dsub.stdout = "stdout_%J.txt"
    spec.dsub.stderr = "stderr_%J.txt"
    rendered = script.render_job_run_sh(spec, json_path="./input/test job.json")
    assert set(line for line in rendered.splitlines() if line.startswith("#DSUB")) == {
        "#DSUB -n bh-test", "#DSUB -q test-queue", "#DSUB --mpi hmpi",
        "#DSUB -nn 1", "#DSUB -rpn 1", "#DSUB -N 1", "#DSUB -x job",
        "#DSUB -R cpu=592;mem=420G", "#DSUB -T 14400",
        "#DSUB -o stdout_%J.txt", "#DSUB -e stderr_%J.txt",
    }
    assert 'source "$AF3_RELEASE/runtime/runtime-environment.sh"' in rendered
    command = shlex.split(next(
        line for line in rendered.replace("\\\n", " ").splitlines()
        if "run_stage inference " in line
    ))
    assert command[2].endswith("/resources/bin/run_alphafold_bh")
    assert "--model_dir=/custom model" in command
    assert "--run_data_pipeline=false" in command
    assert "--json_path=./input/test job.json" in command
    assert "--output_dir=./output" in command
    assert "{{" not in rendered


def test_bh_model_default_and_user_override(tmp_path, monkeypatch):
    from af3_tui.backend.models import EntitySpec, EntityType
    from af3_tui.backend.store import JobStore

    store = JobStore(root=tmp_path)
    spec = JobSpec(
        af3_version="bh", entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="AC")]
    )
    monkeypatch.setattr(script, "load_user_settings", lambda: {})
    job_dir = store.materialize(spec)
    assert "--model_dir" not in (job_dir / "job_run.sh").read_text()

    settings = {"flag_overrides": {"model_dir": "/user/weights"}}
    monkeypatch.setattr(script, "load_user_settings", lambda: settings)
    job_dir = store.materialize(spec)
    assert "--model_dir=/user/weights" in (job_dir / "job_run.sh").read_text()
    assert store.read_meta(job_dir)["resolved_model_dir"] == "/user/weights"


@pytest.mark.parametrize("version", ["hw", "bh"])
@pytest.mark.parametrize("sharded", [False, True])
def test_preparation_only_uses_shared_pipeline(version, sharded):
    from af3_tui.backend.models import EntitySpec, EntityType

    spec = JobSpec(
        af3_version=version,
        run_inference=False,
        use_sharded_search=sharded,
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="AC")],
        flag_overrides={"run_inference": True},
    )
    rendered = script.render_job_run_sh(spec)
    shared_script = script.templates_dir() / "run_data_pipline_from_shards.py"
    assert shared_script.is_file()
    command = shlex.split(next(
        line for line in rendered.replace("\\\n", " ").splitlines()
        if shared_script.name in line
    ))
    assert "${AF3_TUI_ROOT:?AF3_TUI_ROOT must be set}/templates/" + shared_script.name in command
    assert command[command.index("--output") + 1] == "output/job_data.json"
    assert "--run_data_pipeline" not in rendered
    assert "if false; then\n    run_stage inference" in rendered
    assert ("--shards-db-dir " in rendered) is sharded



@pytest.mark.parametrize("sharded", [True, False])
@pytest.mark.parametrize("version", ["hw", "bh"])
def test_single_job_with_preprocessing_and_inference(tmp_path, monkeypatch, sharded, version):
    from types import SimpleNamespace

    from af3_tui.backend import dsub
    from af3_tui.backend.models import EntitySpec, EntityType
    from af3_tui.backend.store import JobStore

    store = JobStore(root=tmp_path)
    submitter = dsub.DsubSubmitter(store)
    submitter.dsub_bin = "dsub"
    monkeypatch.setattr(dsub.shutil, "which", lambda binary: binary)
    calls = []

    def run(command, *, cwd, **kwargs):
        calls.append((command, Path(cwd)))
        return SimpleNamespace(
            stdout="Submit job <12341> successfully", stderr="", returncode=0
        )

    monkeypatch.setattr(dsub.subprocess, "run", run)
    spec = JobSpec(
        name="single-job", af3_version=version,
        use_sharded_search=sharded,
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="AC")],
    )
    result = submitter.submit(spec)
    assert result.ok
    assert result.dsub_job_id == "12341"
    assert calls == [(["dsub", "--script", "job_run.sh"], result.job_dir)]
    assert len(store.list_jobs()) == 1
    rendered = (result.job_dir / "job_run.sh").read_text()
    assert rendered.index("run_stage search") < rendered.index("run_stage inference ")
    assert "time -p" not in rendered
    assert "--output local_af3_tmp/single-job.json" in rendered
    assert "--json_path=local_af3_tmp/single-job.json" in rendered
    assert ("--run_data_pipeline=false" in rendered) == (version == "bh")
    assert ("#DSUB -x job" in rendered) == (sharded or version == "bh")
    assert ("--shards-db-dir " in rendered) is sharded


@pytest.mark.parametrize("customized", [False, True])
def test_migration_keeps_only_user_overrides(tmp_path, monkeypatch, customized):
    from shutil import copytree

    import yaml

    from af3_tui.backend import config
    from af3_tui.backend.store import JobStore
    from af3_tui.backend.models import EntitySpec, EntityType

    source = tmp_path / "project" / "config"
    copytree(config.config_dir(), source)
    # Make zh a real user override independently of the site's bundled language.
    app_defaults = config.load_yaml(source / "app.yaml")
    app_defaults["language"] = "en"
    (source / "app.yaml").write_text(yaml.safe_dump(app_defaults))
    monkeypatch.setattr(config, "config_dir", lambda: source)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    user = config.user_settings_path()
    user.parent.mkdir(parents=True)
    defaults = config.system_database_directories()
    full = ["/custom/databases"] if customized else defaults["db_dir"]
    legacy_registry = user.parent / "run_alphafold_flags.yaml"
    legacy_registry.write_text(yaml.safe_dump({"flags": [
        {"name": "db_dir", "default": full + defaults["shards_db_dir"]},
        {"name": "jackhmmer_n_cpu", "default": 4},
    ]}))
    (user.parent / "job.yaml").write_text("dsub:\n  queue: custom-queue\n  binary: obsolete-dsub\n")
    (user.parent / "settings.yaml").write_text("language: zh\n")
    legacy_yaml = legacy_registry.read_bytes()

    def effective_flags():
        return {flag["name"]: flag.get("default") for flag in config.load_flag_defs()["flags"]}

    try:
        config.reload_config()
        assert config.migrate_user_settings()
        assert config.load_yaml(user) == {
            "schema_version": 1, "language": "zh", "dsub": {"queue": "custom-queue"},
            "flag_overrides": {"jackhmmer_n_cpu": 4, **({"db_dir": full} if customized else {})},
        }
        assert config.load_defaults()["dsub"]["queue"] == "custom-queue"
        assert config.load_defaults()["dsub"]["binary"] != "obsolete-dsub"
        assert effective_flags()["db_dir"] == full
        assert effective_flags()["shards_db_dir"] == defaults["shards_db_dir"]

        store = JobStore(root=tmp_path / "jobs")
        spec = JobSpec(entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")])
        submitted = store.materialize(spec)
        submitted_flags = store.read_meta(submitted)["resolved_flags"]

        project_registry = source / "run_alphafold_flags.yaml"
        bundled = config.load_yaml(project_registry)
        for flag in bundled["flags"]:
            if flag["name"] == "db_dir":
                flag["default"] = ["/new/default/db"]
            elif flag["name"] == "max_template_date":
                flag["default"] = "2022-01-01"
        project_registry.write_text(yaml.safe_dump(bundled))
        saved = user.read_bytes()
        config.reload_config()
        assert not config.migrate_user_settings()
        assert user.read_bytes() == saved
        assert legacy_registry.read_bytes() == legacy_yaml
        assert not (user.parent / "app.yaml").exists()
        assert effective_flags()["db_dir"] == (full if customized else ["/new/default/db"])
        assert effective_flags()["max_template_date"] == "2022-01-01"
        assert submitted_flags["db_dir"] == full
        assert submitted_flags["max_template_date"] == "2021-09-30"
    finally:
        config.reload_config()


def test_database_directory_lists_validate_and_empty_values_use_system_defaults(tmp_path, monkeypatch):
    import json

    from af3_tui.backend import config
    from af3_tui.backend.flags import FlagRegistry

    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    full = tmp_path / "full"
    (full / "mmcif_files").mkdir(parents=True)
    for name in (*config._MSA_DATABASE_FILES, "pdb_seqres_2022_09_28.fasta"):
        (full / name).touch()
    name = "uniref90_2022_05.fa"
    shards = tmp_path / f"{name}.shards1"
    shards.mkdir()
    (shards / "manifest.json").write_text(json.dumps({
        "shard_prefix": name, "shard_count": 1, "sequence_count_z_value": 1,
    }))
    (shards / f"{name}-00000-of-00001").touch()
    custom = {"db_dir": [str(full)], "shards_db_dir": [str(shards)]}
    empty = {"db_dir": [], "shards_db_dir": []}
    try:
        config.save_user_settings({"model_dir": str(tmp_path), "flag_overrides": custom})
        assert config.user_database_directory_overrides() == custom
        registry = FlagRegistry.from_config()
        values = registry.resolve(
            json_path="input.json", output_dir="output", model_dir="", run_data_pipeline=True,
            run_inference=False, overrides=empty,
        )
        for flag, default in config.system_database_directories().items():
            assert values[flag] == default

        with pytest.raises(config.DatabaseDirectoryError):
            config.save_user_settings({"flag_overrides": {"shards_db_dir": [str(full)]}})
        assert config.user_database_directory_overrides() == {}
        config.save_user_settings({"flag_overrides": empty})
        assert config.load_yaml(config.user_settings_path())["flag_overrides"] == {"model_dir": str(tmp_path)}
    finally:
        config.reload_config()
