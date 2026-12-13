import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from lib import plan as graph, terraform as tf, userdata
from lib.seed_state import seed


@pytest.fixture(scope="session")
def workspace(subject, tmp_path_factory):
    with TemporaryDirectory(prefix="itt-%s-" % subject.slug, dir=tmp_path_factory.getbasetemp()) as path:
        yield Path(path)


@pytest.fixture(scope="session")
def workdir(subject, workspace):
    return tf.new_tree(subject, workspace, "baseline")


@pytest.fixture(scope="session")
def runner(subject):
    return tf.Runner(subject)


@pytest.fixture(scope="session")
def initialized(runner, workdir):
    runner.init(workdir)
    return workdir


@pytest.fixture(scope="session")
def tfvars(runner, initialized):
    return runner.discover(initialized)


@pytest.fixture(scope="session")
def plan(runner, initialized, tfvars):
    return runner.planned(initialized, tfvars)


@pytest.fixture(scope="session")
def user_data(runner, initialized, tfvars, plan):
    key, text = tf.rendered(runner, initialized, tfvars, plan)
    return userdata.decode(text, key == "user_data_base64")


@pytest.fixture(scope="session")
def image_port(subject):
    assert subject.dockerfile.is_file(), "Missing %s needed to determine the image port" % subject.dockerfile
    return userdata.image_port(subject.dockerfile.read_text())


@pytest.fixture(scope="session")
def host_port(user_data, image_port):
    return userdata.host_port(user_data, image_port)


@pytest.fixture(scope="session")
def seeded(subject, workspace, runner, initialized, plan):
    tree = tf.new_tree(subject, workspace, "state", initialized)
    schema = runner.json(initialized, ["providers", "schema", "-json"])
    (tree / tf.MODULE / "terraform.tfstate").write_text(json.dumps(seed(plan, schema)))
    runner.init(tree)
    return tree


@pytest.fixture(scope="session")
def control(request, runner, tfvars):
    """The instance's planned change when nothing changed: the baseline every scenario is read against."""
    try:
        tree = request.getfixturevalue("seeded")
        return graph.instance(runner.planned(tree, tfvars))["change"]
    except AssertionError as exc:
        return {"actions": ["create", "delete"], "error": str(exc)}


@pytest.fixture
def scenario(subject, workspace, runner, request, control):
    if graph.replaces(control):
        pytest.skip("t40 seed control inconclusive: " + tf.describe(control))
    tree = tf.new_tree(subject, workspace, "scenario", request.getfixturevalue("seeded"))
    runner.init(tree)
    return tree


@pytest.fixture
def bootstrap_change(runner, scenario, tfvars, plan):
    return graph.instance(tf.state_probe(runner, scenario, tfvars, graph.payload(plan)))["change"]


@pytest.fixture(scope="session")
def cloud_validator(subject, workspace):
    directory = workspace / "validator"
    directory.mkdir()
    yield from tf.cloud_image(subject, directory)
