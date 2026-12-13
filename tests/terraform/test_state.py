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
