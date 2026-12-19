NAME     := intern-task-terraform
TOOLBOX  := intern-task-terraform-toolbox
INSTANCE := intern-task-terraform-instance
STATE    := terraform/terraform.tfstate
TB  := $(CURDIR)/test/tb.sh
MOD := cd terraform &&
WF  := ../.github/workflows/intern-task-terraform-ci.yml
TEST_KEY := ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBo2NY6NWbvA7FpQmMd4v2pXfivep4y+0yrjLbTSrfqN test

.PHONY: all $(NAME) clean fclean re toolbox init lint plan test replace-check boot verify \
	aws-validate aws-plan aws-apply aws-check aws-replan aws-destroy aws-leftovers
.NOTPARALLEL:

all: $(NAME)

$(NAME): toolbox init

toolbox:
	docker build -q -t $(TOOLBOX) - < test/toolbox.Dockerfile > /dev/null
	docker build -q --target instance -t $(INSTANCE) - < test/toolbox.Dockerfile > /dev/null

init:
	$(MOD) $(TB) terraform init -backend=false -input=false -lockfile=readonly

lint:
	$(MOD) NET=none $(TB) terraform fmt -check -recursive
	$(MOD) NET=none $(TB) terraform validate
	$(MOD) NET=none $(TB) tflint
	$(MOD) NET=none $(TB) trivy config --quiet --cache-dir /tmp/trivy --skip-check-update --exit-code 1 .
	NET=none $(TB) shellcheck -x test/*.sh
	NET=none $(TB) actionlint $(WF)
	NET=none $(TB) zizmor --offline $(WF)

plan:
	$(MOD) NET=none $(TB) terraform plan -input=false -lock=false -refresh=false \
		-var ssh_cidr=203.0.113.7/32 -var 'ssh_public_key=$(TEST_KEY)'

test:
	$(MOD) NET=none $(TB) terraform test

replace-check:
	EXPECT=no-op test/replace-check.sh
	CHANGE=revision EXPECT=delete,create test/replace-check.sh
	! VARIANT=replace_on_change CHANGE=app EXPECT=no-op test/replace-check.sh

boot:
	test/boot.sh

verify: all lint plan test replace-check boot

aws-validate aws-plan aws-apply aws-check aws-replan aws-destroy aws-leftovers:
	test/aws.sh $(@:aws-%=%)

# Never the state: after aws-apply it is the only record of what is running.
clean:
	rm -rf terraform/.terraform terraform/*.tfplan

fclean:
	@[ ! -f $(STATE) ] || python3 -c 'import json, sys; sys.exit(bool(json.load(open(sys.argv[1]))["resources"]))' $(STATE) || \
		{ echo "$(STATE) still lists resources: run make aws-destroy first" >&2; exit 1; }
	$(MAKE) clean
	rm -f $(STATE) $(STATE).backup
	docker image rm -f $(TOOLBOX) $(INSTANCE)

re: fclean all
