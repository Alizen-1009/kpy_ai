import torch
import torch_npu
print(torch.__version__, torch_npu.__version__)
assert torch.__version__.startswith('2.10.')
assert torch_npu.__version__ == '2.10.0.post4'
