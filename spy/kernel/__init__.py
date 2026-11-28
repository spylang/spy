"""
The Jupyter kernel of SPy.

`python -m spy.kernel` starts the kernel (see kernel.py); the "SPy" kernelspec
(see kernelspec/kernel.json) makes `jupyter` list it. The protocol-independent
logic lives in session.py, so that it can be tested without ipykernel.
"""
