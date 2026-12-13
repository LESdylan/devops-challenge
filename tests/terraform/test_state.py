import pytest

from lib import plan as graph, terraform as tf
from lib.terraform import case


@case("required")
def test_t40_seeded_state_does_not_force_replacement(control):
    assert not graph.replaces(control), (
        "The seeded state alone plans a replacement, so no scenario can be read: " + tf.describe(control))


def survives(change):
    assert change["actions"] in (["no-op"], ["update"]), (
        "Expected the existing instance to survive, saw actions=%s replace_paths=%s" %
        (change["actions"], change.get("replace_paths", [])))


@case("required")
def test_t41_unrelated_resource_preserves_instance(runner, scenario, tfvars):
    tf.add_unrelated(scenario, runner.slug)
    changed = runner.planned(scenario, tfvars)
    survives(graph.instance(changed)["change"])


@case("required")
def test_t42_bootstrap_edit_preserves_instance(bootstrap_change):
    survives(bootstrap_change)


@case("excellence")
def test_t43_bootstrap_edit_leaves_running_instance_alone(control, bootstrap_change):
    added = set(graph.changed_fields(bootstrap_change)) - set(graph.changed_fields(control))
    assert not added and bootstrap_change["actions"] == control["actions"], (
        "Editing first-boot data must plan nothing new for the running instance. An in-place user_data "
        "update stops and starts it, and cloud-init still never re-runs. Saw %s, new fields %s" %
        (bootstrap_change["actions"], sorted(added)))


@case("excellence", contract=True)
def test_t44_explicit_bootstrap_rollout(runner, scenario, tfvars, plan):
    name = "bootstrap_revision"
    assert name in graph.variables(plan), "Missing bootstrap_revision input for deliberate instance rollout"
    previous = plan["variables"][name]["value"]
    revision = previous + 1 if isinstance(previous, int) else str(previous) + "-probe"
    changed = runner.planned(scenario, dict(tfvars, **{name: revision}))
    actions = graph.instance(changed)["change"]["actions"]
    assert set(actions) == {"create", "delete"}, "Changing bootstrap_revision should replace EC2, saw %s" % actions


def replaced(change):
    return set(change["actions"]) == {"create", "delete"}


@case("excellence")
def test_t48_port_change_reaches_the_host(runner, scenario, tfvars, image_port):
    port = 18123 if image_port != 18123 else 18124
    tf.change_port(scenario, port)
    changed = runner.planned(scenario, tfvars)
    if not [r for r in graph.ingress(changed) if "0.0.0.0/0" in r.sources and r.tcp(port)]:
        return  # The security group does not follow the Dockerfile, so it cannot part from the host either.
    change = graph.instance(changed)["change"]
    assert replaced(change), (
        "The security group moves to port %d but the running instance does not: its firewall and container stay "
        "on %d while the plan calls it %s" % (port, image_port, change["actions"]))


@case("excellence", contract=True)
def test_t49_ssh_opt_in_reaches_the_host(runner, scenario, tfvars):
    change = graph.instance(runner.planned(scenario, dict(tfvars, host_firewall_allows_ssh="true")))["change"]
    assert replaced(change), (
        "host_firewall_allows_ssh is read only at first boot, yet turning it on plans %s for the running instance"
        % change["actions"])


@case("reviewer")
def test_t45_ships_a_stateful_replacement_test(workdir):
    assert tf.shipped_test(workdir), (
        "No test of the no-replacement requirement ships with the module: expected a .tftest.hcl that applies "
        "and then plans again, or a script under tests/ that plans against a state. A create-only plan does not "
        "verify it")


@case("excellence")
def test_t46_shipped_test_can_fail(subject, workspace, runner, workdir):
    found = tf.shipped_test(workdir)
    assert found, "No shipped stateful test to try"
    intact = tf.run_shipped(runner, tf.new_tree(subject, workspace, "shipped"), found)
    assert intact.ok, "The shipped test fails on the module as submitted:\n" + intact.output[-1500:]
    broken = tf.new_tree(subject, workspace, "sabotaged")
    tf.sabotage(broken)
    result = tf.run_shipped(runner, broken, found)
    if not result.ok and not tf.judged(found, result):
        pytest.skip("The shipped test did not reach a verdict on the sabotaged module:\n" + result.output[-600:])
    assert not result.ok, (
        "With user_data forced to replace the instance and nothing ignoring it, the shipped test still passes. "
        "It cannot detect the failure it is there for:\n" + result.output[-1200:])
