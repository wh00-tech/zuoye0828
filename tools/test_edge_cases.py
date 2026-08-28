"""边界用例回归：验证补丁 v1.1 的四项修复 + 各规则的正反例。

不依赖 pytest，直接 python 运行。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from code_reviewer import rules  # noqa: F401,E402
from code_reviewer.config.loader import load_config  # noqa: E402
from code_reviewer.engine import orchestrator  # noqa: E402

PASS = FAIL = 0


def check(label: str, source: str, rule: str, expect_lines: list[int],
          scenario: str = "general") -> None:
    """断言指定规则命中的行号集合。"""
    global PASS, FAIL
    config = load_config(scenario)
    review = orchestrator.review_source(source, f"<{label}>", config, scenario)
    got = sorted(i.line for i in review.issues if i.rule == rule)
    if got == sorted(expect_lines):
        PASS += 1
        print(f"  PASS  {label:46} {rule} @ {got or '无'}")
    else:
        FAIL += 1
        others = [(i.rule, i.line) for i in review.issues if i.rule != rule]
        print(f"  FAIL  {label:46} {rule} 期望 {expect_lines} 实得 {got}"
              f"{'  其他: ' + str(others) if others else ''}")


def section(title: str) -> None:
    print(f"\n{title}")
    print("-" * 74)


# ============ 补丁 1：assign-in-condition 括号语义栈 ============
section("补丁 1 — assign-in-condition（括号语义栈，14 组）")
R = "assign-in-condition"
check("裸赋值 if a = 1",              "if a = 1:\n    pass\n", R, [1])
check("带括号 if (a = 1)",            "if (a = 1):\n    pass\n", R, [1])
check("双层括号 if ((a = 1))",        "if ((a = 1)):\n    pass\n", R, [1])
check("while (a = 1)",               "while (a = 1):\n    pass\n", R, [1])
check("elif (b = 2)",                "if a:\n    pass\nelif (b = 2):\n    pass\n", R, [3])
check("组内kwarg+组外赋值混合",        "if (a and foo(x=1)) or (b = 2):\n    pass\n", R, [1])
check("合法 kwarg if foo(x=1)",       "if foo(x=1):\n    pass\n", R, [])
check("括号包裹的调用 if (foo(x=1))",  "if (foo(x=1)):\n    pass\n", R, [])
check("深层嵌套 kwarg",               "if (len(sorted([1],reverse=True))==1):\n    pass\n", R, [])
check("lambda 默认值",                "if (lambda x=1: x)(2):\n    pass\n", R, [])
check("海象运算符",                   "if (n := 10) > 5:\n    pass\n", R, [])
check("字符串内含等号",               'if d["k=v"]:\n    pass\n', R, [])
check("链式调用下标",                 "if obj.m(a=1)[0]:\n    pass\n", R, [])
check("三元表达式中的 if",             "x = 1 if a == 2 else 3\n", R, [])

# ============ 补丁 2：字符串类型注解 ============
section("补丁 2 — 字符串注解不误报 unused-import")
U = "unused-import"
check("引号注解 List[str]",
      'from typing import List\ndef g(d: "List[str]") -> None: pass\n', U, [])
check("引号返回注解",
      'from typing import List\ndef g(d: int) -> "List[int]": return []\n', U, [])
check("嵌套引号注解 List[\"Bar\"]",
      'from typing import List\nfrom m import Bar\n'
      'def g(d: List["Bar"]) -> None: pass\n', U, [])
check("future annotations 不影响",
      'from __future__ import annotations\nfrom typing import List\n'
      'def g(d: List[str]) -> None: pass\n', U, [])
check("TYPE_CHECKING + 引号注解",
      'from typing import TYPE_CHECKING\n'
      'if TYPE_CHECKING:\n    from models import User\n'
      'def h(u: "User") -> None: pass\n', U, [])
check("cast 字符串类型",
      'from typing import cast\nfrom models import User\n'
      'x = cast("User", None)\n', U, [])
check("变量注解 AnnAssign",
      'from typing import Dict\nd: Dict[str, int] = {}\nprint(d)\n', U, [])
check("真正未使用的 import 仍要报",
      "import os\nimport sys\nprint(sys.argv)\n", U, [1])
check("__all__ 重导出豁免",
      'import os\n__all__ = ["os"]\n', U, [])

# ============ undefined-variable ============
section("undefined-variable（红线规则）")
D = "undefined-variable"
check("直接引用未定义",              "def f():\n    return zzz\n", D, [2])
check("前向引用模块级函数",           "def a():\n    return b()\ndef b():\n    return 1\n", D, [])
check("except as 绑定",              "try:\n    pass\nexcept ValueError as e:\n    print(e)\n", D, [])
check("with as 绑定",                "with open('f') as fh:\n    print(fh)\n", D, [])
check("推导式变量",                  "print([i*2 for i in range(3)])\n", D, [])
check("元组解包",                    "a, b = 1, 2\nprint(a, b)\n", D, [])
check("星号解包",                    "a, *rest = [1,2,3]\nprint(a, rest)\n", D, [])
check("全部内建函数",                "print(len(sum([1])), round(1.5), set(), open)\n", D, [])
check("global 声明",                 "def f():\n    global g\n    g = 1\n", D, [])
check("nonlocal 声明",               "def o():\n    x = 1\n    def i():\n        nonlocal x\n        x = 2\n    i()\n    return x\n", D, [])
check("类属性作用域",                "class C:\n    x = 1\n    def m(self):\n        return self.x\n", D, [])
check("exec 触发动态降级",           "def f():\n    exec('a=1')\n    return a\n", D, [])
check("import * 触发降级",           "from os import *\nprint(getcwd())\n", D, [])
check("装饰器引用",                  "import functools\n@functools.cache\ndef f(): return 1\n", D, [])
check("参数默认值引用外层",           "X = 1\ndef f(a=X):\n    return a\n", D, [])
check("f-string 内引用",             "n = 1\nprint(f'{n}')\n", D, [])
check("walrus 绑定后使用",           "if (m := 10) > 5:\n    print(m)\n", D, [])
check("match 捕获",                  "def f(x):\n    match x:\n        case [a, b]:\n            return a + b\n    return 0\n", D, [])

# ============ unused-variable ============
section("unused-variable")
V = "unused-variable"
check("函数内未使用",                "def f():\n    t = 1\n    return 2\n", V, [2])
check("模块级不报",                  "t = 1\n", V, [])
check("下划线前缀豁免",              "def f():\n    _t = 1\n    return 2\n", V, [])
check("参数不报",                    "def f(unused_arg):\n    return 1\n", V, [])
check("for 目标不报",                "def f():\n    for i in range(3):\n        pass\n    return 1\n", V, [])
check("augassign 视为已读",          "def f():\n    x = 1\n    x += 1\n    return x\n", V, [])
check("解包成员不报",                "def f():\n    a, b = 1, 2\n    return a\n", V, [])
check("闭包捕获视为已读",            "def o():\n    v = 1\n    def i():\n        return v\n    return i\n", V, [])

# ============ bare-except / prefer-orjson ============
section("bare-except / prefer-orjson")
check("裸 except", "try:\n    pass\nexcept:\n    pass\n", "bare-except", [3])
check("嵌套裸 except",
      "try:\n    try:\n        pass\n    except:\n        pass\nexcept ValueError:\n    pass\n",
      "bare-except", [4])
check("指定类型不报", "try:\n    pass\nexcept OSError:\n    pass\n", "bare-except", [])
P = "prefer-orjson"
check("import json", "import json\nprint(json)\n", P, [1])
check("json.loads 调用", "import json\nprint(json.loads('{}'))\n", P, [1, 2])
check("别名 import json as j", "import json as j\nprint(j.dumps({}))\n", P, [1, 2])
check("from json import loads", "from json import loads\nprint(loads('{}'))\n", P, [1])
check("orjson 不报", "import orjson\nprint(orjson.dumps({}))\n", P, [])
check("同名非 json 模块不报", "import simplejson\nprint(simplejson.loads('{}'))\n", P, [])

# ============ 语法错误三规则的互斥 ============
section("语法错误规则互斥（优先级压制）")
check("条件赋值只出 assign-in-condition",
      "if a = 1:\n    pass\n", "syntax-error", [])
check("括号缺失只出 unbalanced-bracket",
      "def f():\n    return foo(1\n", "syntax-error", [])
check("括号缺失命中 unbalanced-bracket",
      "def f():\n    return foo(1\n", "unbalanced-bracket", [2])
check("缩进错误走 syntax-error",
      "def f():\nreturn 1\n", "syntax-error", [2])

# ============ 场景规则双向 ============
section("场景规则（general / grading / data_cleaning）")
S = "scenario-rule"
GRADING_SRC = ('def calculate_result(a, b):\n    """计算批改结果"""\n'
               '    return 1\n')
check("通用场景不报", GRADING_SRC, S, [], scenario="general")
check("批改场景检出", GRADING_SRC, S, [1], scenario="grading")
check("已含 grade_ 前缀豁免",
      'def grade_it(a):\n    """批改"""\n    return 1\n', S, [], scenario="grading")
check("词根豁免 calculate_score",
      'def calculate_score(s):\n    """计算平均分"""\n    return 1\n',
      S, [], scenario="grading")
check("新场景零代码 data_cleaning",
      'def handle_raw(df):\n    """清洗数据并过滤异常值"""\n    return df\n',
      S, [1], scenario="data_cleaning")
check("data_cleaning 词根豁免 do_clean",
      'def do_clean(df):\n    """清洗数据"""\n    return df\n',
      S, [], scenario="data_cleaning")
check("data_cleaning 下批改函数不报",
      'def calculate_result(a):\n    """计算批改结果"""\n    return 1\n',
      S, [], scenario="data_cleaning")

# ============ 健壮性 ============
section("健壮性（不崩溃）")
for label, src in [
    ("空文件", ""),
    ("只有注释", "# nothing\n"),
    ("只有 docstring", '"""doc"""\n'),
    ("超长单行", "x = " + " + ".join(["1"] * 500) + "\nprint(x)\n"),
    ("中文标识符", "变量 = 1\nprint(变量)\n"),
    ("多重未闭合", "foo(bar([1, {2:\n"),
    ("BOM 与空行", "\n\n\n"),
]:
    try:
        cfg = load_config("general")
        orchestrator.review_source(src, f"<{label}>", cfg, "general")
        PASS += 1
        print(f"  PASS  {label:46} 未崩溃")
    except Exception as exc:                      # noqa: BLE001
        FAIL += 1
        print(f"  FAIL  {label:46} {type(exc).__name__}: {exc}")

print("\n" + "=" * 74)
print(f"边界用例: {PASS} 通过 / {FAIL} 失败 / 共 {PASS + FAIL}")
print("=" * 74)
sys.exit(1 if FAIL else 0)
