"""tests 包：让 pytest 能把 tests 当作包导入（如 tests.fakes、tests.test_auth）。

公共夹具在 conftest.py（pytest 自动发现，无需 import），
不打真实网络的假 LLM 在 fakes.py；test_*.py 按周次/模块组织。
"""
