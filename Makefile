# **************************************************************************** #
#                                                                              #
#    devops-challenge                                                          #
#                                                                              #
#    make            run every suite against our solution                      #
#    make fast       static checks and tool self-tests, no daemon needed       #
#    make mutate     break the solution on purpose, the tests must notice      #
#    make compare    grade other submissions with the same tests               #
#    make trace      every requirement and review point, against the reports   #
#    make assess     the challenge's own two workflows, step by step (Linux)   #
#    make field      the challenge's checks on every submission (CI only)      #
#                                                                              #
# **************************************************************************** #

NAME        := devops-challenge

# ------------------------------- configuration ------------------------------ #

SUBJECT_ROOT ?= $(CURDIR)
SUBJECT_NAME ?= ours
# The six strongest by a static pass over all 166, the one a maintainer
# reviewed (69) and the one a maintainer approved (5).
PRS          ?= 102 124 93 156 150 166 69 5
UPSTREAM     := https://github.com/atomityhq/devops-challenge.git

KIND_VERSION        := v0.33.0
KUBECONFORM_VERSION := v0.8.0
ACTIONLINT_VERSION  := 1.7.12
export TF_VERSION   ?= 1.12.0

CACHE_DIR   := $(CURDIR)/.cache
REPORT_DIR  := $(CURDIR)/.report
BIN_DIR     := $(CACHE_DIR)/bin
VENV        := $(CURDIR)/.venv
PYTHON      := $(VENV)/bin/python
PYTEST      := $(PYTHON) -m pytest

OS          := $(shell uname -s | tr A-Z a-z)
ARCH        := $(shell uname -m | sed -e s/x86_64/amd64/ -e s/aarch64/arm64/)

export PATH := $(BIN_DIR):$(PATH)
export CACHE_DIR REPORT_DIR SUBJECT_ROOT SUBJECT_NAME

SLUG        := $(shell echo $(SUBJECT_NAME) | tr A-Z a-z | tr -c a-z0-9 - | sed 's/-*$$//')
JUNIT        = --junitxml=$(REPORT_DIR)/$(SLUG)/$(1).xml -o junit_suite_name=$(1)

# ---------------------------------- suites ---------------------------------- #

all: test

test: static image cluster terraform

fast: static selftest

static: $(VENV) $(BIN_DIR)/actionlint $(BIN_DIR)/kubeconform
	$(PYTEST) -m static $(call JUNIT,static)

image: $(VENV)
	$(PYTEST) -m docker $(call JUNIT,image)

cluster: $(VENV) $(BIN_DIR)/kind
	$(PYTEST) -m k8s $(call JUNIT,cluster)

terraform: $(VENV)
	$(PYTEST) -m terraform $(call JUNIT,terraform)

vm: $(VENV)
	$(PYTEST) -m vm $(call JUNIT,vm)

# ----------------------- are the tests themselves right? -------------------- #

selftest: $(VENV)
	$(PYTEST) -c /dev/null -q tools

mutate: $(VENV)
	$(PYTHON) tools/mutate/run.py $(MUTANTS)

# Everyone is graded on the platform the challenge's own CI uses. It matters:
# a lock file with hashes for one platform passes there and fails elsewhere.
compare: export TF_PLATFORM ?= linux/amd64
compare: $(VENV) $(BIN_DIR)/kind
	$(PYTHON) tools/compare/run.py --upstream $(UPSTREAM) $(PRS)

report: $(VENV)
	$(PYTHON) tools/compare/report.py

# The maintainers' own two workflows, step by step. For an ubuntu runner.
assess: $(VENV)
	$(PYTHON) tools/assess/run.py $(SUBJECT_ROOT)

# The same checks on every upstream submission. Deletes images as it goes: CI only.
field: $(VENV) $(BIN_DIR)/kubeconform
	$(PYTHON) tools/assess/field.py run $(FIELD)

# Every demand of the READMEs and of the maintainers' review, against the reports.
trace: $(VENV)
	$(PYTHON) tools/trace/matrix.py --subject $(SLUG) $(TRACE)

# The state file the module's own replacement test starts from.
fixture: $(VENV)
	$(PYTHON) tools/fixture/seed.py

# ---------------------------------- tooling --------------------------------- #

tools: $(VENV) $(BIN_DIR)/kind $(BIN_DIR)/actionlint $(BIN_DIR)/kubeconform

$(VENV): tests/requirements.txt
	python3 -m venv $(VENV)
	$(PYTHON) -m pip install --quiet --upgrade pip
	$(PYTHON) -m pip install --quiet -r tests/requirements.txt
	@touch $(VENV)

$(BIN_DIR)/kind:
	@mkdir -p $(BIN_DIR)
	curl -fsSL -o $@ https://kind.sigs.k8s.io/dl/$(KIND_VERSION)/kind-$(OS)-$(ARCH)
	@chmod +x $@

$(BIN_DIR)/kubeconform:
	@mkdir -p $(BIN_DIR)
	curl -fsSL https://github.com/yannh/kubeconform/releases/download/$(KUBECONFORM_VERSION)/kubeconform-$(OS)-$(ARCH).tar.gz \
		| tar -xz -C $(BIN_DIR) kubeconform

$(BIN_DIR)/actionlint:
	@mkdir -p $(BIN_DIR)
	curl -fsSL https://github.com/rhysd/actionlint/releases/download/v$(ACTIONLINT_VERSION)/actionlint_$(ACTIONLINT_VERSION)_$(OS)_$(ARCH).tar.gz \
		| tar -xz -C $(BIN_DIR) actionlint

# --------------------------------- cleaning --------------------------------- #

clean:
	@rm -rf $(REPORT_DIR) .pytest_cache
	@find . -name __pycache__ -type d -prune -exec rm -rf {} +
	@-docker ps -aq --filter label=itt.owner=tests | xargs -r docker rm -f >/dev/null 2>&1
	@-[ -x $(BIN_DIR)/kind ] && $(BIN_DIR)/kind get clusters 2>/dev/null | grep '^itt-' \
		| xargs -r -n1 $(BIN_DIR)/kind delete cluster --name >/dev/null 2>&1

fclean: clean
	@rm -rf $(CACHE_DIR) $(VENV)
	@-docker images -q --filter label=itt.owner=tests | xargs -r docker rmi -f >/dev/null 2>&1

re: fclean all

.PHONY: all test fast static selftest image cluster terraform vm mutate compare \
        report assess field trace fixture tools clean fclean re
