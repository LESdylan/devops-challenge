from uuid import uuid4

import pytest

from lib import docker, manifests

pytestmark = [pytest.mark.docker, pytest.mark.excellence]


def test_a27_edit_reuses_layers(subject, built, tmp_path, metrics):
    built()
    context = docker.copy_context(subject.app_dir, tmp_path / subject.slug)
    source = context / "app" / "app.py"
    assert source.resolve().is_relative_to(context) and source.is_file(), f"Expected editable app source at {source}"
    with docker.temporary_tag(f"intern-task-app:{subject.slug}-warm") as tag:
        warm = docker.require_build(docker.build(context, tag))
        metrics.record("build_warm_seconds", warm.seconds, "s")
    with source.open("ab") as stream:
        stream.write(f"\n# cache invalidation probe {uuid4().hex}\n".encode())
    with docker.temporary_tag(f"intern-task-app:{subject.slug}-edited") as tag:
        edited = docker.require_build(docker.build(context, tag))
        metrics.record("build_after_edit_seconds", edited.seconds, "s")
        steps = docker.executed_steps(edited.output)
        assert len(steps) <= 2, f"Expected at most two steps to rerun after editing app.py, saw {steps}"


def test_a28_image_size_over_base(built, dockerfile, image_tag):
    built()
    base = manifests.stages(dockerfile())[0]["base"]
    baseline = 0 if base == "scratch" else docker.image_size(base)
    actual = docker.image_size(image_tag)
    assert actual <= baseline + 5_000_000, (
        f"Expected at most 5 MB over {base} ({baseline} bytes), saw {actual} bytes, delta {actual - baseline}")
