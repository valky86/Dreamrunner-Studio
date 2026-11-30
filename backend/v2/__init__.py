"""Dreamrunner v2 通路（实验性，不介入现有 Director 行为）。

模块边界：
- contract.py  : 宪法加载 / 用户约束提取 / resolve() / provenance / 指令渲染
- prompts.py   : v2 的 Pass1 / Pass2 prompt（无裸权威词，全部挂 rule_id）
- pipeline.py  : S1→S6 编排，复用项目既有的检索、LLM、store、ComfyUI 客户端

现有 backend/*.py 不被修改，也不 import 本包；只有 test/v2 与显式调用方使用。
"""
__all__ = ["contract", "prompts", "pipeline"]
