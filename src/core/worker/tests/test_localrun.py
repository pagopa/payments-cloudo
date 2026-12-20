import json
import stat

from core import localrun


def _script(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def test_run_exposes_worker_env_contract(tmp_path, capsys):
    script = _script(
        tmp_path,
        "show.sh",
        "#!/bin/bash\n"
        'echo "rg=$RESOURCE_RG ns=$AKS_NAMESPACE mc=$MONITOR_CONDITION name=$CLOUDO_NAME"\n'
        'echo "args=$*"\n',
    )
    payload = tmp_path / "p.json"
    payload.write_text(
        json.dumps(
            {
                "resource_info": {"resource_rg": "rg-a", "aks_namespace": "pay"},
                "monitor_condition": "Fired",
            }
        )
    )

    rc = localrun.main(
        ["--script", str(script), "--payload", str(payload), "--args", "--x 1"]
    )

    out = capsys.readouterr().out
    assert rc == 0
    assert "rg=rg-a ns=pay mc=Fired name=show.sh" in out
    assert "args=--x 1" in out


def test_exit_code_is_propagated(tmp_path, capsys):
    script = _script(tmp_path, "fail.sh", "#!/bin/bash\necho boom >&2\nexit 7\n")

    assert localrun.main(["--script", str(script)]) == 7
    assert "boom" in capsys.readouterr().err


def test_missing_script_is_reported(tmp_path, capsys):
    assert localrun.main(["--script", str(tmp_path / "nope.sh")]) == 2
    assert "script not found" in capsys.readouterr().err
