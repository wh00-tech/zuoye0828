"""规则包。import 本包即完成全部规则注册。

新增规则只需在此追加一行 import，调度核心无需改动。
"""
from . import assign_in_condition  # noqa: F401
from . import bare_except  # noqa: F401
from . import prefer_orjson  # noqa: F401
from . import scenario_rule  # noqa: F401
from . import syntax_error  # noqa: F401
from . import unbalanced_bracket  # noqa: F401
from . import undefined_variable  # noqa: F401
from . import unused_import  # noqa: F401
from . import unused_variable  # noqa: F401
from .scenario import naming_prefix  # noqa: F401
from .scenario import require_try_except  # noqa: F401
