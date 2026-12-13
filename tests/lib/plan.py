"""Queries on terraform show -json. Addresses, rather than labels, identify resources."""
import re
from dataclasses import dataclass

INDEX = re.compile(r'\[(?:"(?:\\.|[^"\\])*"|\d+)\]')
CIDR = "203.0.113.7/32"


def changes(plan, kind=None):
    return [r for r in plan.get("resource_changes", []) if r["mode"] == "managed"
            and (kind is None or r["type"] == kind)]


def instance(plan):
    items = changes(plan, "aws_instance")
    assert len(items) == 1, "Expected one EC2 instance for the app, found %s" % addresses(items)
    return items[0]


def changed_fields(change):
    before, after = change.get("before") or {}, change.get("after") or {}
    return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))


def replaces(change):
    return bool({"create", "delete"} & set(change["actions"]))


def addresses(rows):
    return [r["address"] for r in rows]


def values(resource):
    return resource["change"].get("after") or {}


def module(plan, address=""):
    node = plan["configuration"]["root_module"]
    for name in re.findall(r'(?:^|\.)module\.([\w-]+)', INDEX.sub("", address)):
        node = node["module_calls"][name]["module"]
    return node


def config(plan, resource):
    address = resource["address"]
    return next((r for r in module(plan, address).get("resources", [])
                 if (r["mode"], r["type"], r["name"]) ==
                 (resource["mode"], resource["type"], resource["name"])), {})


def provisioners(node):
    found = [r["address"] for r in node.get("resources", []) if r.get("provisioners")]
    for name, call in node.get("module_calls", {}).items():
        found.extend("module.%s.%s" % (name, r) for r in provisioners(call["module"]))
    return found


def expression_refs(expr):
    if isinstance(expr, list):
        return [ref for item in expr for ref in expression_refs(item)]
    if not isinstance(expr, dict) or "constant_value" in expr:
        return []
    if "references" in expr:
        return expr["references"]
    return [ref for item in expr.values() for ref in expression_refs(item)]


def refs(plan, resource, field):
    return expression_refs(config(plan, resource).get("expressions", {}).get(field, {}))


def lineage(plan, scope, ref):
    """Follow child inputs and exported outputs across module boundaries."""
    if scope and ref.startswith("var."):
        parent, _, name = scope.rpartition("module.")
        parent = parent.rstrip(".")
        call = module(plan, parent)["module_calls"][INDEX.sub("", name)]
        expr = call.get("expressions", {}).get(ref.split(".")[1], {})
        return origins(plan, parent, expression_refs(expr))
    if ref.startswith("module."):
        match = re.fullmatch(r'module\.([\w-]+)(\[(?:"(?:\\.|[^"\\])*"|\d+)\])?\.([\w-]+)', ref)
        if match:
            name, index, output = match.groups()
            child = ".".join(filter(None, (scope, "module." + name + (index or ""))))
            expr = module(plan, child).get("outputs", {}).get(output, {}).get("expression", {})
            return origins(plan, child, expression_refs(expr))
    return [".".join(filter(None, (scope, ref)))]


def origins(plan, scope, references):
    return [origin for ref in references for origin in lineage(plan, scope, ref)]


def field_origins(plan, resource, field):
    return origins(plan, resource.get("module_address", ""), refs(plan, resource, field))


def targets(plan, resource, references):
    full = set(origins(plan, resource.get("module_address", ""), references))
    # Terraform emits both a specific traversal and its containing resource.
    specific = {ref for ref in full if not any(other.startswith((ref + ".", ref + "["))
                                               for other in full)}
    def matches(address, ref):
        if ref == address or ref.startswith(address + "."):
            return True
        base = INDEX.sub("", address)
        return "[" not in ref and (ref == base or ref.startswith(base + "."))
    return [r for r in plan.get("resource_changes", []) if any(matches(r["address"], ref) for ref in specific)]


def links(plan, resource, field, kind):
    linked = targets(plan, resource, refs(plan, resource, field))
    raw = values(resource).get(field)
    known = raw if isinstance(raw, list) else [raw]
    return [r for r in changes(plan, kind) if r in linked or
            (values(r).get("id") and values(r)["id"] in known)]


def subnets(plan):
    return links(plan, instance(plan), "subnet_id", "aws_subnet")


def gateways(plan):
    vpcs = [v for s in subnets(plan) for v in links(plan, s, "vpc_id", "aws_vpc")]
    attached = [g for g in changes(plan, "aws_internet_gateway")
                if any(v in vpcs for v in links(plan, g, "vpc_id", "aws_vpc"))]
    for attachment in changes(plan, "aws_internet_gateway_attachment"):
        if any(v in vpcs for v in links(plan, attachment, "vpc_id", "aws_vpc")):
            attached.extend(links(plan, attachment, "internet_gateway_id", "aws_internet_gateway"))
    return attached


def routes(plan):
    """Yield the default route resource and its table for matching internet gateways."""
    igws = gateways(plan)
    for table in changes(plan, "aws_route_table"):
        attached = links(plan, table, "route", "aws_internet_gateway")
        rules = values(table).get("route") or []
        masks = table["change"].get("after_unknown", {}).get("route") or []
        for i, rule in enumerate(rules):
            if rule.get("cidr_block") != "0.0.0.0/0":
                continue
            gateway = rule.get("gateway_id")
            if gateway and any(values(g).get("id") == gateway for g in igws):
                yield table, table
            elif (isinstance(masks, list) and i < len(masks) and masks[i].get("gateway_id")
                  and attached and all(g in igws for g in attached)):
                yield table, table
    for route in changes(plan, "aws_route"):
        if values(route).get("destination_cidr_block") == "0.0.0.0/0" and any(
            g in igws for g in links(plan, route, "gateway_id", "aws_internet_gateway")
        ):
            for table in links(plan, route, "route_table_id", "aws_route_table"):
                yield route, table


def associations(plan):
    tables = [t for _, t in routes(plan)]
    return [a for a in changes(plan, "aws_route_table_association")
            if any(s in subnets(plan) for s in links(plan, a, "subnet_id", "aws_subnet"))
            and any(t in tables for t in links(plan, a, "route_table_id", "aws_route_table"))]


def dependencies(plan, resource):
    pending, seen = [resource], set()
    while pending:
        r = pending.pop()
        if r["address"] in seen:
            continue
        seen.add(r["address"])
        cfg = config(plan, r)
        references = list(cfg.get("depends_on", []))
        for field in cfg.get("expressions", {}):
            references.extend(refs(plan, r, field))
        pending.extend(targets(plan, r, references))
    return seen - {resource["address"]}


def public_ip(plan):
    app = instance(plan)
    explicit = values(app).get("associate_public_ip_address")
    if explicit or (explicit is None and any(values(s).get("map_public_ip_on_launch") for s in subnets(plan))):
        return True
    return any(app in links(plan, e, "instance" if e["type"] == "aws_eip" else "instance_id",
                            "aws_instance") for kind in ("aws_eip", "aws_eip_association")
               for e in changes(plan, kind))


@dataclass
class Rule:
    protocol: str
    start: int
    end: int
    sources: list
    references: list

    def tcp(self, port):
        return self.protocol in ("tcp", "6") and self.start == self.end == port


def rule(data, references):
    sources = []
    for key in ("cidr_blocks", "ipv6_cidr_blocks", "prefix_list_ids", "security_groups",
                "cidr_ipv4", "cidr_ipv6", "prefix_list_id", "referenced_security_group_id",
                "source_security_group_id", "self"):
        value = data.get(key)
        if value:
            sources.extend(value if isinstance(value, list) else [value])
    return Rule(str(data.get("ip_protocol", data.get("protocol"))), data.get("from_port"),
                data.get("to_port"), sources, references)


def ingress(plan):
    app = instance(plan)
    groups = links(plan, app, "vpc_security_group_ids", "aws_security_group")
    groups.extend(g for g in links(plan, app, "security_groups", "aws_security_group") if g not in groups)
    rules = [rule(item, field_origins(plan, group, "ingress")) for group in groups
             for item in values(group).get("ingress") or []]
    for kind in ("aws_security_group_rule", "aws_vpc_security_group_ingress_rule"):
        for r in changes(plan, kind):
            data = values(r)
            if data.get("type", "ingress") != "ingress":
                continue
            if any(g in groups for g in links(plan, r, "security_group_id", "aws_security_group")):
                rules.append(rule(data, field_origins(plan, r, "cidr_blocks") + field_origins(plan, r, "cidr_ipv4")))
    return rules


def variables(plan):
    return module(plan).get("variables", {})


def ssh_variable(plan):
    rules = [r for r in ingress(plan) if r.tcp(22)]
    inputs = plan.get("variables", {})
    candidates = {ref[4:] for r in rules for ref in r.references if ref.startswith("var.")
                  and inputs.get(ref[4:], {}).get("value") in r.sources}
    if not candidates:
        # Locals are opaque in configuration JSON. t21 verifies this input by changing it.
        candidates = {k for k, item in inputs.items() if item.get("value") == CIDR}
    assert len(candidates) == 1, "Expected one SSH CIDR input supplying port 22, found %s" % candidates
    return candidates.pop()


def port_output(plan, port):
    return any(str(o.get("value")) == str(port)
               for o in plan["planned_values"].get("outputs", {}).values())


def equal_output(plan, value):
    return value is not None and any(o.get("value") == value
                                     for o in plan["planned_values"].get("outputs", {}).values())


def ip_output(plan):
    target = instance(plan)["address"] + ".public_ip"
    return any(target in origins(plan, "", expression_refs(o.get("expression", {})))
               for o in module(plan).get("outputs", {}).values())


def aws_provider(plan):
    providers = plan["configuration"]["provider_config"]
    return providers.get(config(plan, instance(plan)).get("provider_config_key"), {})


def provider_flags(plan):
    expr = aws_provider(plan).get("expressions", {})
    return {k: expr.get(k, {}).get("constant_value") for k in (
        "skip_credentials_validation", "skip_requesting_account_id", "skip_region_validation")}


def payload(plan):
    data = values(instance(plan))
    for key in ("user_data", "user_data_base64"):
        if data.get(key):
            return key, data[key]
    raise AssertionError("Expected rendered EC2 user_data for first boot, found neither attribute")
