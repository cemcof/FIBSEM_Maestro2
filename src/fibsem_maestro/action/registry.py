# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

from fibsem_maestro.action.action import Action
from fibsem_maestro.core.registry import Registry

ACTION_REGISTRY = Registry[type[Action]]("action")
