# just a helper to be used locally by contributors
#
# Note that libspy must be built (`make -C spy/libspy`) and the SPy kernel
# installed: `spy self install-kernel --sys-prefix`

all: sync build

sync:
	uv sync --group docs --locked

build:
	uv run mkdocs serve
