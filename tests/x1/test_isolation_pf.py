"""x1_isolation_pf.sh load: abort, bounded SSH checks and automatic rollback.

Every external command is simulated: fake sudo/pfctl/ifconfig/ndp/ssh first
on PATH record their calls, so no pf rule is touched and no robot is
contacted. The fake ssh answers each call from a scripted plan:
  ok:<stdout>   exit 0 printing <stdout>
  fail          exit 255 (connection refused)
  hang          sleep far beyond the configured time limit
"""

import os
import pathlib
import subprocess
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PF = ROOT / "scripts/x1_isolation_pf.sh"

FAKE_PFCTL = r"""#!/bin/bash
echo "pfctl $*" >> "$FAKE_LOG"
state="$FAKE_DIR/anchor_loaded"
case " $* " in
  *" -s info "*) echo "Status: Enabled for 1 days 00:00:00   Debug: Urgent" ;;
  *" -vnf "*|*" -nf "*) echo "block drop in log quick on bridge100 all" ;;
  *" -a "*" -f "*)
    [[ "${FAKE_PF_LOAD_FAIL:-0}" == 1 ]] && { echo "load error" >&2; exit 1; }
    touch "$state" ;;
  *" -F rules "*)
    [[ "${FAKE_PF_FLUSH_FAIL:-0}" == 1 ]] && { echo "flush error" >&2; exit 1; }
    rm -f "$state" ;;
  *" -a "*" -s rules "*)
    [[ "${FAKE_PF_SHOW_FAIL:-0}" == 1 ]] && { echo "pfctl: DIOCGETRULES" >&2; exit 1; }
    [[ -e "$state" ]] && echo "block drop in log quick on bridge100 all" ;;
  *" -s rules "*)
    echo 'anchor "com.apple/*" all'
    echo 'anchor "com.apple.internet-sharing" all' ;;
esac
exit 0
"""

FAKE_SSH = r"""#!/bin/bash
echo "ssh ${@: -1}" >> "$FAKE_LOG"
n=$(( $(cat "$FAKE_DIR/ssh_calls" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$FAKE_DIR/ssh_calls"
step="$(sed -n "${n}p" "$FAKE_DIR/ssh_plan")"
case "$step" in
  ok:*) echo "${step#ok:}"; exit 0 ;;
  hang) sleep 60; exit 0 ;;
  *) echo "ssh: connect: Connection refused" >&2; exit 255 ;;
esac
"""


@pytest.fixture(name="sim")
def fixture_sim(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fakes = {
        "sudo": '#!/bin/bash\nexec "$@"\n',
        "pfctl": FAKE_PFCTL,
        "ifconfig": "#!/bin/sh\nexit 0\n",
        "ndp": "#!/bin/sh\nexit 0\n",
        "ssh": FAKE_SSH,
    }
    for name, body in fakes.items():
        path = bindir / name
        path.write_text(body)
        path.chmod(0o755)
    log = tmp_path / "calls.log"
    log.write_text("")

    def run(plan, *args, timeout_s="2", **env_extra):
        (tmp_path / "ssh_plan").write_text("\n".join(plan) + "\n")
        (tmp_path / "ssh_calls").unlink(missing_ok=True)
        env = {
            "HOME": str(tmp_path),
            "PATH": f"{bindir}{os.pathsep}/usr/bin:/bin",
            "X1_ENV": str(tmp_path / "absent.env"),
            "X1_SSH_HOST": "192.0.2.2",
            "X1_PF_ASSUME_YES": "1",
            "X1_PF_SSH_TIMEOUT": timeout_s,
            "FAKE_LOG": str(log),
            "FAKE_DIR": str(tmp_path),
            **env_extra,
        }
        started = time.monotonic()
        done = subprocess.run(
            ["bash", str(PF), *(args or ("load",))],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        done.elapsed = time.monotonic() - started
        done.calls = log.read_text().splitlines()
        done.loaded = (tmp_path / "anchor_loaded").exists()
        return done

    return run


def loads(calls):
    return [c for c in calls if " -a " in f" {c} " and " -f " in f" {c} "]


def flushes(calls):
    return [c for c in calls if "-F rules" in c]


def ssh_calls(calls):
    return [c for c in calls if c.startswith("ssh ")]


# Plans continue with healthy answers, so ONLY the pre-load SSH check can
# explain an abort (a weaker implementation would go on and load).
HEALTHY_REST = ["ok:1", "ok:", "ok:1"]


def test_ssh_failing_before_load_aborts_without_loading(sim):
    done = sim(["fail", *HEALTHY_REST])
    assert done.returncode == 1
    assert "refusing to load" in done.stderr
    assert len(ssh_calls(done.calls)) == 1  # nothing after the failed check
    assert loads(done.calls) == []
    assert not done.loaded


def test_hanging_ssh_before_load_is_bounded_and_aborts(sim):
    done = sim(["hang", *HEALTHY_REST], timeout_s="2")
    assert done.returncode == 1
    assert done.elapsed < 15
    assert "refusing to load" in done.stderr
    assert loads(done.calls) == []
    assert len(ssh_calls(done.calls)) == 1


def test_unreadable_station_count_before_load_aborts(sim):
    done = sim(["ok:", "ok:not-a-number"])
    assert done.returncode == 1
    assert "station clients" in done.stderr
    assert loads(done.calls) == []


def test_successful_load_keeps_the_anchor(sim):
    done = sim(["ok:", "ok:1", "ok:", "ok:1"])
    assert done.returncode == 0, done.stderr
    assert len(loads(done.calls)) == 1
    assert flushes(done.calls) == []
    assert done.loaded
    assert "new SSH session ok" in done.stderr


def test_ssh_failing_after_load_rolls_back_automatically(sim):
    done = sim(["ok:", "ok:1", "fail"])
    assert done.returncode == 1
    assert len(loads(done.calls)) == 1
    assert len(flushes(done.calls)) == 1
    assert not done.loaded
    assert "rollback done" in done.stderr


def test_hanging_ssh_after_load_is_bounded_and_rolls_back(sim):
    done = sim(["ok:", "ok:1", "hang"], timeout_s="2")
    assert done.returncode == 1
    assert done.elapsed < 20
    assert not done.loaded
    assert len(flushes(done.calls)) == 1


def test_lost_station_client_after_load_rolls_back(sim):
    done = sim(["ok:", "ok:1", "ok:", "ok:0"])
    assert done.returncode == 1
    assert "station clients on wlan1: 1 -> 0" in done.stderr
    assert not done.loaded


def test_pfctl_load_failure_rolls_back(sim):
    done = sim(["ok:", "ok:1"], FAKE_PF_LOAD_FAIL="1")
    assert done.returncode == 1
    assert "pfctl failed to load" in done.stderr
    assert len(flushes(done.calls)) == 1


def test_incomplete_rollback_is_reported(sim):
    done = sim(["ok:", "ok:1", "fail"], FAKE_PF_FLUSH_FAIL="1")
    assert done.returncode == 3
    assert "ROLLBACK INCOMPLETE" in done.stderr


def test_rollback_never_flushes_globally(sim):
    done = sim(["ok:", "ok:1", "fail"])
    pf_calls = [c for c in done.calls if c.startswith("pfctl")]
    assert pf_calls
    for call in pf_calls:
        assert "-F all" not in call and "-F states" not in call
        if "-F" in call or " -f " in f" {call} ":
            assert "-a com.apple/100.x1-isolation" in call


# ---- rollback confirmation: an unreadable anchor is never "empty" ----------


def test_rollback_unconfirmed_when_flush_and_listing_both_fail(sim):
    done = sim(
        ["ok:", "ok:1", "fail"], FAKE_PF_FLUSH_FAIL="1", FAKE_PF_SHOW_FAIL="1"
    )
    assert done.returncode == 3
    assert "ROLLBACK UNCONFIRMED" in done.stderr
    assert "rollback done" not in done.stderr
    assert "no rules" not in done.stderr


def test_rollback_unconfirmed_when_listing_fails(sim):
    done = sim(["ok:", "ok:1", "fail"], FAKE_PF_SHOW_FAIL="1")
    assert done.returncode == 3
    assert "ROLLBACK UNCONFIRMED" in done.stderr
    assert "rollback done" not in done.stderr


def test_rollback_with_failed_flush_but_confirmed_empty_is_reported(sim):
    # pfctl reported an error, yet a successful listing shows no rules: the
    # flush error is surfaced, the outcome rests on the confirmed listing.
    done = sim(["ok:", "ok:1", "fail"], FAKE_PF_FLUSH_FAIL="1")
    assert done.returncode == 3  # anchor was loaded and is still there
    assert "ROLLBACK INCOMPLETE" in done.stderr
    assert (
        "flushing com.apple/100.x1-isolation reported an error" in done.stderr
    )


def test_unload_unconfirmed_when_listing_fails(sim):
    done = sim([], "unload", FAKE_PF_SHOW_FAIL="1")
    assert done.returncode == 3
    assert "UNLOAD UNCONFIRMED" in done.stderr
    assert "confirmed empty" not in done.stdout


def test_unload_confirms_an_empty_anchor(sim):
    done = sim([], "unload")
    assert done.returncode == 0, done.stderr
    assert "confirmed empty" in done.stdout


# ---- station check: a zero baseline proves nothing -------------------------

AP_DOWN = "ok:wlan1 down, hostapd not running"


def test_zero_station_clients_before_load_refuses(sim):
    done = sim(["ok:", "ok:0", AP_DOWN, "ok:", "ok:0"])
    assert done.returncode == 1
    assert "cannot be verified, refusing to load" in done.stderr
    assert "wlan1 down, hostapd not running" in done.stderr
    assert loads(done.calls) == []
    assert not done.loaded


def test_zero_station_clients_can_be_explicitly_accepted(sim):
    done = sim(
        ["ok:", "ok:0", AP_DOWN, "ok:", "ok:0"], X1_PF_ALLOW_NO_STATION="1"
    )
    assert done.returncode == 0, done.stderr
    assert done.loaded
    assert "station link stays UNVERIFIED" in done.stderr
    assert "station link NOT verified" in done.stderr
