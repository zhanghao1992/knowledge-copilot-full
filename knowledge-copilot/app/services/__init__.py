"""services 层：业务规则，不 import FastAPI（不认识 Request/Response）。

本周数据存在进程内存里，重启即丢——这正是第 3 周要引入数据库的原因。
真实项目这一层会换成 repository + 数据库，但路由（HTTP 层）不用改，
这就是 week2 文档里「分层」的价值。
"""
