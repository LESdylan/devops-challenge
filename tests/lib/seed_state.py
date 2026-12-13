"""Construct an offline prior state from provider-planned values and their schema."""
import hashlib
import uuid

from lib import plan as graph

PREFIX = dict(aws_vpc="vpc", aws_subnet="subnet", aws_internet_gateway="igw",
              aws_route_table="rtb", aws_route_table_association="rtbassoc",
              aws_security_group="sg", aws_security_group_rule="sgr",
              aws_vpc_security_group_ingress_rule="sgr", aws_vpc_security_group_egress_rule="sgr",
              aws_instance="i", aws_network_interface="eni", aws_ebs_volume="vol",
              aws_eip="eipalloc", aws_eip_association="eipassoc")
SINGLE = {"root_block_device", "metadata_options", "cpu_options", "credit_specification",
          "capacity_reservation_specification", "enclave_options", "maintenance_options",
          "private_dns_name_options", "primary_network_interface"}
EC2 = dict(delete_on_termination=True, device_name="/dev/sda1", iops=3000, throughput=125,
           volume_size=8, volume_type="gp3", public_ip="203.0.113.5", private_ip="10.0.1.10",
           instance_state="running", core_count=1, threads_per_core=2, cpu_core_count=1,
           cpu_threads_per_core=2, http_endpoint="enabled", http_tokens="optional",
           http_protocol_ipv6="disabled", http_put_response_hop_limit=1,
           instance_metadata_tags="disabled", capacity_reservation_preference="open",
           cpu_credits="standard", auto_recovery="default", hostname_type="ip-name")


def identifier(resource, prefix):
    digits = hashlib.sha256(resource["address"].encode()).hexdigest()[:17]
    return prefix + "-" + digits


def fallback(resource, key, typ):
    kind = resource["type"]
    if kind == "terraform_data" and key == "id":
        return str(uuid.uuid5(uuid.NAMESPACE_URL, resource["address"]))
    if key == "id":
        return identifier(resource, PREFIX.get(kind, "test"))
    if key == "arn":
        return "arn:aws:ec2:us-east-1:123456789012:%s/%s" % (
            kind[4:].replace("_", "-"), fallback(resource, "id", "string"))
    if kind == "aws_instance":
        if key in ("volume_id", "primary_network_interface_id", "network_interface_id"):
            return identifier(resource, "vol" if key == "volume_id" else "eni")
        if key in EC2:
            return EC2[key]
    return {"string": "", "bool": False, "number": 0, "dynamic": None}.get(typ)


def leaf_type_matches(field, resource):
    if field == "gateway_id":
        return resource["type"] == "aws_internet_gateway"
    return field.rstrip("s") == resource["type"].replace("aws_", "") + "_id"


def dynamic_type(value):
    if isinstance(value, dict):
        return ["object", {k: dynamic_type(v) for k, v in value.items()}]
    if isinstance(value, list):
        return ["tuple", [dynamic_type(v) for v in value]]
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (float, int)):
        return "number"
    return "string" if isinstance(value, str) else "dynamic"


class Builder:
    def __init__(self, plan, schemas):
        self.plan = plan
        self.schemas = schemas["provider_schemas"]
        self.built = {}

    def reference_values(self, resource, field, key):
        refs = graph.refs(self.plan, resource, field)
        found = []
        traversals = graph.field_origins(self.plan, resource, field)
        for target in graph.targets(self.plan, resource, refs):
            if key != field and not leaf_type_matches(key, target):
                continue
            address = target["address"]
            if address not in self.built:
                continue
            names = [ref[len(address) + 1:] for ref in traversals if ref.startswith(address + ".")]
            for name in names or ["id"]:
                attrs = self.built[address]["attributes"]
                if name in attrs and attrs[name] is not None:
                    found.append(attrs[name])
        return found

    def typed(self, r, field, key, typ, value, unknown):
        if typ == "dynamic":
            return {"type": dynamic_type(value), "value": value} if value is not None else None
        if isinstance(typ, str):
            if value is not None:
                return value
            refs = self.reference_values(r, field, key)
            return refs[0] if len(refs) == 1 else fallback(r, key, typ)
        kind, inner = typ
        if kind == "object":
            return {k: self.typed(r, field, k, t, (value or {}).get(k), mask(unknown, k))
                    for k, t in inner.items()}
        if kind == "map":
            keys = set(value or {}) | (unknown.keys() if isinstance(unknown, dict) else set())
            return {k: self.typed(r, field, k, inner, mask(value, k), mask(unknown, k)) for k in sorted(keys)}
        if unknown is True and value is None:
            return self.reference_values(r, field, key)
        indices = max(len(value or []), len(unknown) if isinstance(unknown, list) else 0)
        return [self.typed(r, field, key, inner[i] if kind == "tuple" else inner,
                           mask(value, i), mask(unknown, i)) for i in range(indices)]

    def block(self, r, schema, value, unknown, field=None):
        attrs = {}
        for key, spec in schema.get("attributes", {}).items():
            val, missing = value.get(key), mask(unknown, key)
            attrs[key] = (self.typed(r, field or key, key, spec["type"], val, missing)
                          if val is not None or missing or spec.get("computed") or spec.get("required")
                          else None)
        for key, spec in schema.get("block_types", {}).items():
            attrs[key] = self.nested(r, key, spec, value.get(key), mask(unknown, key))
        return attrs

    def nested(self, r, key, spec, value, unknown):
        mode = spec["nesting_mode"]
        if mode in ("single", "group"):
            return self.block(r, spec["block"], value or {}, unknown, key) if value or unknown else None
        if mode == "map":
            return {k: self.block(r, spec["block"], v, mask(unknown, k), key) for k, v in (value or {}).items()}
        items = list(value or [])
        if isinstance(unknown, list):
            items.extend({} for _ in range(len(unknown) - len(items)))
        if unknown is True and not items and r["type"] == "aws_instance" and key in SINGLE:
            items.append({})
        return [self.block(r, spec["block"], v or {}, mask(unknown, i), key) for i, v in enumerate(items)]

    def build(self, r):
        key = "data_source_schemas" if r["mode"] == "data" else "resource_schemas"
        schemas = self.schemas.get(r["provider_name"], {}).get(key, {})
        assert r["type"] in schemas, "Provider schema missing for %s (%s)" % (r["address"], r["provider_name"])
        spec = schemas[r["type"]]
        attrs = self.block(r, spec["block"], graph.values(r), r["change"].get("after_unknown", {}))
        if r["type"] == "terraform_data" and r["change"].get("after_unknown", {}).get("output"):
            attrs["output"] = attrs.get("input")
        result = dict(schema_version=spec["version"], attributes=attrs)
        if "index" in r:
            result["index_key"] = r["index"]
        self.built[r["address"]] = result
        return result


def mask(value, key):
    if isinstance(value, dict):
        return value.get(key)
    if isinstance(value, list) and isinstance(key, int) and key < len(value):
        return value[key]
    return None


def ordered(plan):
    pending = list(plan.get("resource_changes", []))
    done = set()
    deps = {r["address"]: graph.dependencies(plan, r) for r in pending}
    while pending:
        ready = [r for r in pending if deps[r["address"]] <= done]
        assert ready, "Could not order state dependencies for %s" % graph.addresses(pending)
        for r in ready:
            yield r
            done.add(r["address"])
            pending.remove(r)


def state_resource(plan, r):
    provider = 'provider["%s"]' % r["provider_name"]
    config_key = graph.config(plan, r).get("provider_config_key", "")
    cfg = plan["configuration"]["provider_config"].get(config_key, {})
    if cfg.get("alias"):
        provider += "." + cfg["alias"]
    entry = dict(mode=r["mode"], type=r["type"], name=r["name"], provider=provider, instances=[])
    if "module_address" in r:
        entry["module"] = r["module_address"]
    return entry


def seed(plan_json, schema_json):
    builder = Builder(plan_json, schema_json)
    resources = {}
    for r in ordered(plan_json):
        key = (r.get("module_address"), r["mode"], r["type"], r["name"])
        entry = resources.setdefault(key, state_resource(plan_json, r))
        entry["instances"].append(builder.build(r))
    lineage = uuid.uuid5(uuid.NAMESPACE_URL, "|".join(sorted(builder.built)))
    return dict(version=4, terraform_version=plan_json.get("terraform_version", "1.12.0"),
                serial=1, lineage=str(lineage), outputs={}, resources=list(resources.values()))
