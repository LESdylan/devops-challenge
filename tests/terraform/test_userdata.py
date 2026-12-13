from lib import plan as graph, terraform as tf, userdata
from lib.terraform import case


@case("required")
def test_t50_nonroot_passwordless_sudo(user_data):
    assert userdata.nonroot_sudo(user_data), "No non-root bootstrap user with a corresponding NOPASSWD grant"


@case("required")
def test_t51_install_docker(user_data):
    assert userdata.installs_docker(user_data), "Expected Docker in cloud-init packages or a bootstrap install command"


@case("required")
def test_t52_build_real_app(user_data, subject):
    app = subject.app_dir / "app/app.py"
    assert subject.dockerfile.is_file() and app.is_file(), "Missing Dockerfile or app/app.py for payload comparison"
    assert userdata.builds(user_data, subject.dockerfile.read_bytes(), app.read_bytes()), (
        "Expected docker build with this subject's Dockerfile and app/app.py or a repository fetch")
    assert userdata.runs_built_image(user_data), (
        "The image that is built is not the one that runs. Built from the app, ran %s" % userdata.docker_runs(user_data))


@case("required")
def test_t53_enabled_container_service(user_data):
    assert userdata.service(user_data), "No enabled systemd unit with docker run, WantedBy and a restart policy"


@case("required")
def test_t54_default_deny_app_firewall(user_data, host_port):
    assert userdata.firewall(user_data, host_port), "Missing active default-deny inbound firewall allowing TCP/%d" % host_port


@case("reviewer")
def test_t55_docker_respects_firewall(user_data):
    assert userdata.protected_publish(user_data), (
        "Expected host networking, loopback publishing or DOCKER-USER filtering, saw %s" % userdata.docker_runs(user_data))


@case("reviewer")
def test_t56_container_listens_on_the_open_port(user_data, image_port, plan):
    public = [r for r in graph.ingress(plan) if "0.0.0.0/0" in r.sources]
    assert len(public) == 1 and public[0].start == public[0].end, "Expected one public port, saw %s" % public
    port = public[0].start
    assert userdata.listens_on(user_data, image_port, port), (
        "The security group opens %d but the container listens elsewhere. Dockerfile default=%d, run commands=%s"
        % (port, image_port, userdata.docker_runs(user_data)))


@case("excellence")
def test_t57_ec2_userdata_size(user_data, metrics):
    metrics.record("terraform_user_data_bytes", user_data.size, "bytes")
    assert user_data.size < 16 * 1024, "Expected EC2 user_data under 16 KiB, saw %d bytes" % user_data.size


@case("excellence")
def test_t58_bootstrap_schema_or_shellcheck(user_data, request, subject, tmp_path):
    for index, text in enumerate(user_data.documents):
        tf.validate_document(text, index, request, subject, tmp_path)
