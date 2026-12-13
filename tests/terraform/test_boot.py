"""Boot the rendered user_data in a real Ubuntu VM and look at it from outside.

Reading a bootstrap script proves little. Here the exact bytes EC2 would hand
to cloud-init run on the release the module targets, and the checks are made
the way a client or an attacker would make them: over the network.
"""
import re
import uuid

import pytest

from lib import plan as graph, terraform as tf, vm
from lib.metrics import Metrics

pytestmark = [pytest.mark.vm, pytest.mark.required]


# QEMU's user-mode network presents every forwarded connection as coming from this address.
SLIRP_HOST = "10.0.2.2/32"


def boot(request, subject, metrics, name, variables=None):
    """Boot the user_data rendered with `variables` (default: the ones every other test uses)."""
    reason = vm.unavailable()
    if reason:
        pytest.skip(reason)
    runner, tree, tfvars, plan = (request.getfixturevalue(n) for n in ("runner", "initialized", "tfvars", "plan"))
    if variables:
        tfvars = dict(tfvars, **variables)
        plan = runner.planned(tree, tfvars)
    # Not the plan's own value: provider 5 keeps only a SHA-1 of user_data there.
    key, value = tf.rendered(runner, tree, tfvars, plan)
    script = request.getfixturevalue("user_data").executable
    if re.search(r"\b(dnf|yum)\s+install\b", script) and not re.search(r"\bapt(-get)?\s+install\b", script):
        pytest.skip("The bootstrap targets an RPM distribution; the test VM is Ubuntu")
    directory = request.getfixturevalue("workspace") / name
    directory.mkdir()
    seen = vm.Observation()
    marker = "ITT-PROBE-" + uuid.uuid4().hex
    try:
        vm.observe(seen, directory, subject.slug, vm.ec2_bytes(key, value),
                   request.getfixturevalue("host_port"), marker, metrics)
    except AssertionError as exc:
        raise AssertionError("%s\n--- serial console ---\n%s" % (exc, vm.tail(directory / "console.log"))) from None
    return seen


@pytest.fixture(scope="session")
def observation(request, subject, metrics):
    return boot(request, subject, metrics, "vm")


@pytest.fixture(scope="session")
def observation_with_ssh(request, subject):
    quiet = Metrics(subject.report_dir / "metrics-ssh-opt-in.json")
    return boot(request, subject, quiet, "vm-ssh",
                {"host_firewall_allows_ssh": "true", graph.ssh_variable(request.getfixturevalue("plan")): SLIRP_HOST})


def test_t60_cloud_init_finishes_clean(observation):
    status = observation.first.get("cloud_init", {})
    assert status.get("status") == "done" and not status.get("errors"), (
        "Expected cloud-init to finish with status done and no error, saw %s" % status)


def test_t61_app_answers_from_outside(observation):
    assert observation.first_app.app_ok(), (
        "Expected 'hello from intern-task' on the app port from outside the VM, saw %s" % observation.first_app)


def test_t62_other_ports_are_closed(observation):
    assert observation.first.get("decoy_local"), (
        "The decoy listener never answered inside the VM, so this check would prove nothing")
    assert observation.decoy.status == 0, (
        "A second listening port answered from outside (HTTP %d): the host firewall does not restrict "
        "inbound traffic to the app port" % observation.decoy.status)


def test_t63_app_survives_reboot(observation):
    assert observation.second_app.app_ok(), (
        "Expected the app to answer again after a reboot with nobody logged in, saw %s" % observation.second_app)


def test_t64_passwordless_sudo_user(observation):
    assert observation.first.get("sudoers"), (
        "Expected a non-root login user for whom `sudo -n true` succeeds, found none")


@pytest.mark.contract
def test_t65_ssh_opt_in_opens_ssh_and_nothing_else(observation_with_ssh):
    seen = observation_with_ssh
    assert seen.ssh_reachable, (
        "host_firewall_allows_ssh is set and the test host is the allowed CIDR, yet no SSH banner came back")
    assert seen.first_app.app_ok(), "The app stopped answering once SSH was opened, saw %s" % seen.first_app
    assert seen.first.get("decoy_local") and seen.decoy.status == 0, (
        "Opening SSH also made another port reachable (HTTP %d)" % seen.decoy.status)
