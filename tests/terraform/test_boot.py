"""Boot the rendered user_data in a real Ubuntu VM and look at it from outside.

Reading a bootstrap script proves little. Here the exact bytes EC2 would hand
to cloud-init run on the release the module targets, and the checks are made
the way a client or an attacker would make them: over the network.
"""
import re
import uuid

import pytest

from lib import terraform as tf, vm

pytestmark = [pytest.mark.vm, pytest.mark.required]


@pytest.fixture(scope="session")
def observation(request, subject, metrics):
    reason = vm.unavailable()
    if reason:
        pytest.skip(reason)
    # Not the plan's own value: provider 5 keeps only a SHA-1 of user_data there.
    key, value = tf.rendered(*(request.getfixturevalue(name) for name in ("runner", "initialized", "tfvars", "plan")))
    script = request.getfixturevalue("user_data").executable
    if re.search(r"\b(dnf|yum)\s+install\b", script) and not re.search(r"\bapt(-get)?\s+install\b", script):
        pytest.skip("The bootstrap targets an RPM distribution; the test VM is Ubuntu")
    directory = request.getfixturevalue("workspace") / "vm"
    directory.mkdir()
    seen = vm.Observation()
    marker = "ITT-PROBE-" + uuid.uuid4().hex
    try:
        vm.observe(seen, directory, subject.slug, vm.ec2_bytes(key, value),
                   request.getfixturevalue("host_port"), marker, metrics)
    except AssertionError as exc:
        raise AssertionError("%s\n--- serial console ---\n%s" % (exc, vm.tail(directory / "console.log"))) from None
    return seen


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
