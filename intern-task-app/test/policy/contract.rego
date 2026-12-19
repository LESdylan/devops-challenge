# The Dockerfile's ENV PORT and USER are the source; the manifests have to agree with them.
package main

import rego.v1

docker := [f.contents | some f in input; endswith(f.path, "Dockerfile")][0]

deploy := [f.contents | some f in input; f.contents.kind == "Deployment"][0]

service := [f.contents | some f in input; f.contents.kind == "Service"][0]

final := max({i.Stage | some i in docker})

image_env contains [k, v] if {
	some i in docker
	i.Cmd == "env"
	i.Stage == final
	some n in numbers.range(0, (count(i.Value) / 3) - 1)
	k := i.Value[n * 3]
	v := i.Value[(n * 3) + 1]
}

ports := {v | some [k, v] in image_env; k == "PORT"}

port := to_number(p) if {
	count(ports) == 1
	some p in ports
}

users := [i.Value[0] | some i in docker; i.Cmd == "user"; i.Stage == final]

container := deploy.spec.template.spec.containers[0]

http := [p | some p in object.get(container, "ports", []); p.name == "http"]

resolves(ref) if ref == "http"

resolves(ref) if ref == port

deny contains msg if {
	count(ports) != 1
	msg := sprintf("Dockerfile: want one ENV PORT in the final stage, found %v", [ports])
}

deny contains msg if {
	some i in docker
	i.Cmd == "expose"
	i.Stage == final
	some e in i.Value
	not e in {"${PORT}", "$PORT", sprintf("%v", [port]), sprintf("%v/tcp", [port])}
	msg := sprintf("Dockerfile: EXPOSE %v, but ENV PORT is %v", [e, port])
}

deny contains msg if {
	count(deploy.spec.template.spec.containers) != 1
	msg := "deployment: want exactly one container"
}

deny contains msg if {
	count(http) != 1
	msg := "deployment: want one container port named http"
}

deny contains msg if {
	got := http[0].containerPort
	got != port
	msg := sprintf("deployment: containerPort %v, but the image listens on PORT=%v", [got, port])
}

deny contains msg if {
	some e in object.get(container, "env", [])
	e.name == "PORT"
	msg := "deployment: env PORT overrides the image; set it in the Dockerfile only"
}

deny contains msg if {
	some probe in {"readinessProbe", "livenessProbe"}
	p := object.get(container, probe, {})
	path := object.get(p, ["httpGet", "path"], null)
	ref := object.get(p, ["httpGet", "port"], null)
	not httpget_healthz(path, ref)
	msg := sprintf("deployment: %s wants httpGet /healthz on http, got %v %v", [probe, path, ref])
}

httpget_healthz(path, ref) if {
	path == "/healthz"
	resolves(ref)
}

# Missing fields read as null so that a deleted line fails the rule instead of skipping it.
deny contains msg if {
	got := object.get(container, "imagePullPolicy", null)
	got != "Never"
	msg := sprintf("deployment: imagePullPolicy %v; the image only exists on the kind node", [got])
}

deny contains msg if {
	got := object.get(container, "image", null)
	got != "intern-task-app:local"
	msg := sprintf("deployment: image %v, but the README loads intern-task-app:local", [got])
}

deny contains msg if {
	some [field, got] in [
		["deployment name", object.get(deploy, ["metadata", "name"], null)],
		["service name", object.get(service, ["metadata", "name"], null)],
		["selector", object.get(deploy, ["spec", "selector", "matchLabels", "app"], null)],
		["pod label", object.get(deploy, ["spec", "template", "metadata", "labels", "app"], null)],
		["service selector", object.get(service, ["spec", "selector", "app"], null)],
	]
	got != "intern-task-app"
	msg := sprintf("%s is %v, want intern-task-app", [field, got])
}

deny contains msg if {
	svc := [p | some p in service.spec.ports; p.port == 80]
	count(svc) != 1
	msg := "service: want one port 80"
}

deny contains msg if {
	some p in service.spec.ports
	p.port == 80
	not resolves(p.targetPort)
	msg := sprintf("service: port 80 targetPort %v does not reach PORT=%v", [p.targetPort, port])
}

deny contains msg if {
	count(users) == 0
	msg := "Dockerfile: no USER in the final stage"
}

deny contains msg if {
	[uid, gid] := split(users[count(users) - 1], ":")
	pod := object.get(deploy.spec.template.spec, "securityContext", {})
	got := [object.get(pod, "runAsUser", null), object.get(pod, "runAsGroup", null)]
	got != [to_number(uid), to_number(gid)]
	msg := sprintf("deployment: runAsUser, runAsGroup %v; Dockerfile USER %v:%v", [got, uid, gid])
}
