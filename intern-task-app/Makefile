NAME    := intern-task-app
IMAGE   ?= $(NAME):local
TOOLBOX ?= intern-task-app-toolbox
CLUSTER ?= intern-task-e2e
CACHE   := intern-task-app-cache
export IMAGE CLUSTER
TB = docker run --rm -v "$(CURDIR):/work" -w /work -v $(CACHE):/root/.cache $(TOOLBOX)
TBD = docker run --rm -v "$(CURDIR):/work" -w /work -v $(CACHE):/root/.cache \
      -v /var/run/docker.sock:/var/run/docker.sock $(TOOLBOX)

.PHONY: all $(NAME) clean fclean re verify toolbox lint image e2e drill measure
.NOTPARALLEL:

all: $(NAME)

$(NAME):
	docker build -q -t $(IMAGE) . > /dev/null

verify: export KEEP = 1
verify: lint image e2e drill
	kind delete cluster --name $(CLUSTER)

toolbox:
	docker build -q -t $(TOOLBOX) - < test/toolbox.Dockerfile > /dev/null

lint: toolbox
	$(TB) hadolint Dockerfile test/toolbox.Dockerfile
	$(TB) shellcheck test/*.sh
	$(TB) kubeconform -strict -summary -kubernetes-version 1.37.0 k8s/
	$(TB) kube-linter lint --config test/kube-linter.yaml k8s/
	$(TB) trivy config --quiet --exit-code 1 --severity HIGH,CRITICAL --skip-dirs test .
	$(TB) conftest test --combine -p test/policy Dockerfile k8s/deployment.yaml k8s/service.yaml

image: toolbox $(NAME)
	$(TBD) container-structure-test test --image $(IMAGE) --config test/structure.yaml
	test/image-check.sh $(IMAGE)
	$(TBD) trivy image --quiet --exit-code 1 --scanners vuln --severity HIGH,CRITICAL \
	  --ignore-unfixed --ignorefile test/trivyignore.yaml $(IMAGE)

e2e: image
	test/e2e.sh

drill:
	HANG=15 test/drill.sh
	HANG=60 EXPECT_RESTART=1 test/drill.sh
	test/pull-policy.sh

measure:
	test/measure.sh

clean:
	kind delete cluster --name $(CLUSTER)

fclean: clean
	docker image rm -f $(IMAGE) $(TOOLBOX)
	docker volume rm -f $(CACHE)

re: fclean all
