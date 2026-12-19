# The app goes first: the module embeds its files, and the boot test compares against its image.
NAME := devops-challenge
APP  := intern-task-app
TF   := intern-task-terraform

.PHONY: all $(NAME) clean fclean re lint verify
.NOTPARALLEL:

all: $(NAME)

$(NAME):
	$(MAKE) -C $(APP) all
	$(MAKE) -C $(TF) all

lint:
	$(MAKE) -C $(APP) lint
	$(MAKE) -C $(TF) lint

verify:
	$(MAKE) -C $(APP) verify
	$(MAKE) -C $(TF) verify

clean:
	$(MAKE) -C $(APP) clean
	$(MAKE) -C $(TF) clean

# Terraform first: its fclean refuses while AWS resources exist, and that stops the app's too.
fclean:
	$(MAKE) -C $(TF) fclean
	$(MAKE) -C $(APP) fclean

re: fclean all

app-%:
	$(MAKE) -C $(APP) $*

tf-%:
	$(MAKE) -C $(TF) $*

aws-%:
	$(MAKE) -C $(TF) $@
