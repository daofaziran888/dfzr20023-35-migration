"""业务路由汇总：所有模块共用一套资源路由，外加跨模块API路由。"""
from __future__ import annotations

from app.routers import resource
from app.routers import cross_module
from app.routers import handover

ROUTERS = [resource, cross_module, handover]

# Export resource router for backward compatibility
router = resource.router