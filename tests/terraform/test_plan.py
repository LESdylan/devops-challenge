import re

from lib import plan as g, terraform as tf, userdata
from lib.terraform import case


@case("required")
def test_t01_format(runner, workdir):
    tf.checked(runner.call(workdir, ["fmt", "-check", "-recursive", "-diff"]), "terraform fmt -check -recursive")


@case("required")
def test_t02_init_and_validate(runner, initialized):
    tf.checked(runner.call(initialized, ["validate", "-no-color"]), "terraform validate after init")


@case("required")
def test_t03_offline_plan(plan):
    assert plan.get("errored") is not True and "planned_values" in plan, "Expected a successful offline plan"


@case("required")
def test_t04_offline_provider_flags(plan):
    flags = g.provider_flags(plan)
    assert all(v is True for v in flags.values()), "Expected three enabled offline AWS provider flags, saw %s" % flags


@case("required")
def test_t05_cloud_init_without_provisioners(plan):
    g.payload(plan)
    offenders = g.provisioners(g.module(plan))
    assert not offenders, "Expected bootstrap entirely through user_data, found provisioners on %s" % offenders


@case("required")
def test_t10_gateway_on_instance_vpc(plan):
    assert g.gateways(plan), "No internet gateway attached to the VPC of %s" % g.addresses(g.subnets(plan))


@case("required")
def test_t11_default_route_to_gateway(plan):
    assert list(g.routes(plan)), "Expected a default IPv4 route through %s" % g.addresses(g.gateways(plan))


@case("required")
def test_t12_instance_subnet_route_table(plan):
    assert g.associations(plan), "No association connects %s to its internet route table" % g.addresses(g.subnets(plan))


@case("required")
def test_t13_public_ipv4(plan):
    assert g.public_ip(plan), "Instance has no enabled public IPv4 assignment or associated EIP"


@case("reviewer")
def test_t14_first_boot_dependencies(plan):
    deps = g.dependencies(plan, g.instance(plan))
    for route, table in g.routes(plan):
        for assoc in g.associations(plan):
            if table in g.links(plan, assoc, "route_table_id", "aws_route_table"):
                if {route["address"], assoc["address"]} <= deps:
                    return
    raise AssertionError(
        "Boot can precede the default route or subnet association. Instance depends on %s" % sorted(deps))


@case("required")
def test_t20_only_ssh_and_app_ingress(plan, host_port):
    rules = g.ingress(plan)
    assert len(rules) == 2 and all(sum(r.tcp(p) for r in rules) == 1 for p in (22, host_port)), (
        "Expected exactly TCP/22 and TCP/%d on the instance, saw %s" % (host_port, rules))


@case("required")
def test_t21_required_ssh_source(plan, runner, initialized, tfvars):
    var = g.ssh_variable(plan)
    assert "default" not in g.variables(plan)[var], "SSH input %s has a misleading default" % var
    for p, expected in [(plan, g.CIDR), (runner.planned(initialized, dict(tfvars, **{var: "198.51.100.8/32"})),
                                        "198.51.100.8/32")]:
        sources = [r.sources for r in g.ingress(p) if r.tcp(22)]
        assert sources == [[expected]], "Expected SSH ingress only from %s, saw %s" % (expected, sources)


@case("required")
def test_t22_public_app_port(plan, host_port):
    rules = [r for r in g.ingress(plan) if "0.0.0.0/0" in r.sources]
    assert len(rules) == 1 and rules[0].tcp(host_port), (
        "Expected public IPv4 ingress on TCP/%d only, saw %s" % (host_port, rules))


def rejects(runner, tree, variables, plan, value):
    name = g.ssh_variable(plan)
    result = runner.plan(tree, dict(variables, **{name: value}), save=False)
    variable_error = re.search(r'Invalid value for (?:input )?variable', result.output, re.I) and (
        re.search(r'\bvar\.' + re.escape(name) + r'\b|variable "' + re.escape(name) + '"', result.output))
    cidr_error = value in result.output and re.search(r'^Error:[^\n]*(?:CIDR|precondition)', result.output, re.I | re.M)
    assert not result.ok and (variable_error or cidr_error), (
        "Expected validation of %s to reject %r, exit %d:\n%s" % (name, value, result.returncode, result.output[-2000:]))


@case("excellence")
def test_t23_reject_world_ssh(runner, initialized, tfvars, plan):
    rejects(runner, initialized, tfvars, plan, "0.0.0.0/0")


@case("excellence")
def test_t25_reject_world_ssh_in_another_spelling(runner, initialized, tfvars, plan):
    # Parsed as /0 by Terraform and planned as such, but a check on the text
    # ("ends with /0") lets it through.
    rejects(runner, initialized, tfvars, plan, "0.0.0.0/00")


@case("excellence")
def test_t24_reject_malformed_ssh(runner, initialized, tfvars, plan):
    rejects(runner, initialized, tfvars, plan, "not-a-cidr")


@case("required")
def test_t30_public_ip_and_port_outputs(plan, host_port, request):
    if not g.ip_output(plan):
        runner = request.getfixturevalue("runner")
        resolved = runner.planned(request.getfixturevalue("seeded"), request.getfixturevalue("tfvars"))
        address = g.values(g.instance(resolved)).get("public_ip")
        assert address and g.equal_output(resolved, address), "No output exposes the instance public_ip %r" % address
    assert g.port_output(plan, host_port), "No planned output exposes host port %d" % host_port


@case("required")
def test_t31_default_ami_input(plan):
    refs = g.field_origins(plan, g.instance(plan), "ami")
    assert any("var." + k in refs and v.get("default") for k, v in g.variables(plan).items()), (
        "Expected instance AMI from a defaulted input variable, saw references %s" % refs)


@case("excellence")
def test_t32_dockerfile_drives_network_and_firewall(subject, workspace, runner, tfvars, image_port):
    tree = tf.new_tree(subject, workspace, "port")
    port = 18123 if image_port != 18123 else 18124
    tf.change_port(tree, port)
    runner.init(tree)
    changed = runner.planned(tree, tfvars)
    rules = [r for r in g.ingress(changed) if "0.0.0.0/0" in r.sources]
    assert len(rules) == 1 and rules[0].tcp(port), "Image port %d missing from %s" % (port, rules)
    assert g.port_output(changed, port), "No output follows mutated Dockerfile port %d" % port
    key, text = tf.rendered(runner, tree, tfvars, changed)
    assert userdata.firewall(userdata.decode(text, key.endswith("_base64")), port), "Firewall did not follow port %d" % port


@case("excellence")
def test_t33_metadata_tokens_and_encrypted_root(plan):
    attrs = g.values(g.instance(plan))
    for block, field, expected in [("metadata_options", "http_tokens", "required"), ("root_block_device", "encrypted", True)]:
        items = attrs.get(block) or []
        assert items and all(item.get(field) == expected for item in items), (
            "Expected %s.%s=%r for instance hardening, saw %s" % (block, field, expected, items))


@case("excellence")
def test_t34_provider_constraint_and_lock(plan, subject):
    assert g.aws_provider(plan).get("version_constraint"), "No AWS provider version constraint in configuration"
    assert tf.lock_tracked(subject), "Expected committed .terraform.lock.hcl for reproducible provider selection"
