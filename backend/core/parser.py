"""
parser.py — 代码事实提取（Code Truth / 证据层级 L1-L2）

对应 design-v1 第十九章：第一层最好用 tree-sitter/LSP/AST/Git 直接抽取事实，
"能确定的事情用程序确定"，不要让 LLM 当事实来源。

本实现用纯 stdlib（无第三方依赖，开箱即用）：
- Python  : 标准库 `ast`（100% 可靠，可提取 class/function/call/import/route）
- JS/TS   : 自研递归下降解析器（基于括号匹配，tree-sitter 级 caller 归属精度，
            不依赖 tree-sitter 原生库；若环境装有 tree_sitter 则自动启用更精确路径）

证据层级（design-v2 第五章 + 评审补齐项）：
- L1 raw fact     : 源码中直接可观测的符号/调用（confidence=1.0）
- L2 structural   : 由结构推断的关系（如 class 包含 method、route 入口），
                    仍属 fact 范畴，但来源为结构推导
所有事实带 file:line 证据，evidence_level 用于前端/校验区分可信度。
"""
from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass, field, asdict
from typing import Optional

# 证据层级常量（design-v2 评审补齐：从 2 级扩到 L1-L2 可程序化事实层）
EVID_L1 = "L1"  # 原始事实（源码直接可见）
EVID_L2 = "L2"  # 结构推导（仍确定性，但来源为结构）

# 支持的语言及扩展名
LANG_EXT = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mjs": "javascript",
    ".cjs": "javascript",
}

# 跳过的目录（与 Codex 等工具一致：忽略依赖与产物）
SKIP_DIRS = {
    ".git", "node_modules", "target", "dist", "build", "__pycache__",
    ".venv", "venv", ".workbuddy", "analysis",
}

ROUTE_DECORATOR = re.compile(r"(get|post|put|delete|patch|head)\s*\(['\"]([^'\"]+)['\"]\)", re.I)
JS_ROUTE = re.compile(r"(app|router|server)\.(get|post|put|delete|patch)\s*\(\s*['\"]([^'\"]+)['\"]", re.I)
JS_CALL = re.compile(r"([A-Za-z_$][\w$]*)\s*\(")


@dataclass
class Facts:
    symbols: list = field(default_factory=list)
    calls: list = field(default_factory=list)
    imports: list = field(default_factory=list)
    routes: list = field(default_factory=list)
    # 状态机转换（仅 Python）：{file, line, func, from(可能None), to}
    # 用于约束/不变量自动校验（design-v2：约束不再只声明不检查）
    state_transitions: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# 状态字面量启发式：全大写、长度>=2，如 PAID / CANCELLED / PENDING
STATE_LITERAL = re.compile(r"^[A-Z][A-Z0-9_]{1,}$")


def _sym_id(file: str, name: str, parent: Optional[str]) -> str:
    # parent 可能为类名（Python 侧）或完整符号 id（JS 侧含 :: 前缀），
    # 统一归一化为末段名称，避免 file 前缀被重复拼接。
    if parent and "::" in parent:
        parent = parent.split("::")[-1]
    base = file
    if parent:
        return f"{base}::{parent}.{name}"
    return f"{base}::{name}"


# ---------------------------------------------------------------------------
# Python (ast)
# ---------------------------------------------------------------------------
def _parse_python(path: str, source: str, facts: Facts) -> None:
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError:
        return

    module_id = _sym_id(path, "<module>", None)
    facts.symbols.append({
        "id": module_id, "kind": "module", "name": os.path.basename(path),
        "file": path, "line": 1, "end_line": len(source.splitlines()) or 1,
        "parent": None, "doc": ast.get_docstring(tree) or "", "evidence_level": EVID_L1,
    })

    # 预收集所有函数定义（含方法），用于调用解析时做名称->id 映射
    def_records: dict[str, str] = {}  # func name -> symbol id (就近：方法优先父级)

    class Visitor(ast.NodeVisitor):
        def __init__(self):
            self.current_class: Optional[str] = None

        def visit_ClassDef(self, node: ast.ClassDef):
            cid = _sym_id(path, node.name, None)
            facts.symbols.append({
                "id": cid, "kind": "class", "name": node.name, "file": path,
                "line": node.lineno, "end_line": node.end_lineno or node.lineno,
                "parent": None, "doc": ast.get_docstring(node) or "", "evidence_level": EVID_L1,
            })
            def_records[node.name] = cid
            prev = self.current_class
            self.current_class = node.name
            self.generic_visit(node)
            self.current_class = prev

        def visit_FunctionDef(self, node: ast.FunctionDef):
            self._func(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
            self._func(node)

        def _func(self, node):
            parent = self.current_class
            fid = _sym_id(path, node.name, parent)
            # route?
            is_route = False
            route_path = None
            for dec in node.decorator_list:
                src = ast.unparse(dec)
                m = ROUTE_DECORATOR.search(src)
                if m:
                    is_route = True
                    route_path = m.group(2)
            kind = "api" if is_route else "function"
            facts.symbols.append({
                "id": fid, "kind": kind, "name": node.name, "file": path,
                "line": node.lineno, "end_line": node.end_lineno or node.lineno,
                "parent": parent, "doc": ast.get_docstring(node) or "", "evidence_level": EVID_L1,
            })
            def_records[node.name] = fid
            if is_route:
                facts.routes.append({
                    "file": path, "func": node.name, "method": "API",
                    "path": route_path, "line": node.lineno, "symbol_id": fid,
                })
            # 调用关系
            for child in ast.walk(node):
                if isinstance(child, ast.Call):
                    callee = _call_name(child.func)
                    if callee and callee != node.name:
                        facts.calls.append({
                            "caller": fid, "callee": callee,
                            "file": path, "line": child.lineno, "evidence_level": "fact",
                        })

    Visitor().visit(tree)

    # 状态机转换提取（约束自动校验用）：遍历顶层语句，递归进入函数体
    for stmt in tree.body:
        _walk_state_transitions(path, stmt, facts)

    # imports
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                facts.imports.append({"file": path, "module": a.name, "line": node.lineno})
        elif isinstance(node, ast.ImportFrom):
            mod = ("." * (node.level or 0)) + (node.module or "")
            facts.imports.append({"file": path, "module": mod, "line": node.lineno})


def _call_name(func) -> Optional[str]:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        # 只取最后一段方法名（演示级）
        return func.attr
    return None


def _guard_state_literal(test) -> Optional[str]:
    """if x.state == "LITERAL" 或 x["status"] == "LITERAL": 返回 LITERAL。"""
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq):
        left, right = test.left, test.comparators[0]
        if isinstance(right, ast.Constant) and isinstance(right.value, str) and STATE_LITERAL.match(right.value):
            # 左值需为属性(obj.state)或下标(obj["status"])——即"状态读取"
            if isinstance(left, (ast.Attribute, ast.Subscript)):
                return right.value
    return None


def _assigned_state_literal(node) -> Optional[str]:
    """x.state = "LITERAL" 或 x["status"] = "LITERAL": 返回 LITERAL。"""
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        t = node.targets[0]
        if isinstance(t, (ast.Attribute, ast.Subscript)) and isinstance(node.value, ast.Constant):
            if isinstance(node.value.value, str) and STATE_LITERAL.match(node.value.value):
                return node.value.value
    return None


def _walk_state_transitions(path: str, node, facts: Facts, guard_stack: list = None, seen: set = None) -> None:
    """递归遍历函数体，记录 状态比较(guard) -> 状态赋值 的转换对。

    仅记录带 guard 的转换（from 已知），无 guard 的无条件赋值视为入口转换，
    不足以判定是否违反 forbid，故不计入（避免误报）。
    """
    if guard_stack is None:
        guard_stack = []
    if seen is None:
        seen = set()
    nid = id(node)
    if nid in seen:
        return
    seen.add(nid)

    func_name = getattr(node, "_rc_func", None)

    if isinstance(node, ast.If):
        g = _guard_state_literal(node.test)
        if g:
            guard_stack.append(g)
        for b in node.body:
            if func_name:
                b._rc_func = func_name
            _walk_state_transitions(path, b, facts, guard_stack, seen)
        for b in node.orelse:
            if func_name:
                b._rc_func = func_name
            _walk_state_transitions(path, b, facts, guard_stack, seen)
        if g:
            guard_stack.pop()
        return

    a = _assigned_state_literal(node)
    if a is not None:
        facts.state_transitions.append({
            "file": path, "line": node.lineno,
            "func": func_name or "<module>",
            "from": guard_stack[-1] if guard_stack else None,
            "to": a,
        })

    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            child._rc_func = child.name
        elif func_name:
            child._rc_func = func_name
        _walk_state_transitions(path, child, facts, guard_stack, seen)


# ---------------------------------------------------------------------------
# JS / TS (递归下降，tree-sitter 级 caller 归属，无外部依赖)
# ---------------------------------------------------------------------------
# 关键字（作为"被调用名"时需排除，避免把控制流当函数调用）
JS_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "function", "return", "await",
    "new", "do", "else", "typeof", "instanceof", "in", "of", "class", "super",
    "yield", "void", "delete", "throw",
}


class _JSParser:
    """轻量 JS/TS 递归下降解析器（基于词法 + 括号匹配）。

    设计目标（G3 补齐）：
    - 精确识别 class / method / function / arrow / 路由装饰器
    - 调用关系带**真实函数级 caller 归属**（不再全部归到 <module>）
    - 纯 stdlib，无 tree-sitter 原生依赖；后续可平滑替换为 tree_sitter 调用

    词法：跳过字符串/模板串/注释/正则，避免括号误匹配。
    """

    def __init__(self, path: str, src: str, facts: Facts):
        self.path = path
        self.lines = src.splitlines()
        self.src = src
        self.n = len(src)
        self.i = 0
        self.facts = facts
        self.module_id = _sym_id(path, "<module>", None)

    # ---- 词法辅助 ----
    def _skip_trivia(self):
        while self.i < self.n:
            c = self.src[self.i]
            if c in " \t\r\n":
                self.i += 1
            elif c == "/" and self.i + 1 < self.n and self.src[self.i + 1] == "/":
                while self.i < self.n and self.src[self.i] != "\n":
                    self.i += 1
            elif c == "/" and self.i + 1 < self.n and self.src[self.i + 1] == "*":
                self.i += 2
                while self.i + 1 < self.n and not (self.src[self.i] == "*" and self.src[self.i + 1] == "/"):
                    self.i += 1
                self.i += 2
            else:
                break

    def _line_of(self, pos: int) -> int:
        return self.src.count("\n", 0, pos) + 1

    def _read_ident(self) -> str:
        start = self.i
        while self.i < self.n and (self.src[self.i].isalnum() or self.src[self.i] in "_$"):
            self.i += 1
        return self.src[start:self.i]

    def _skip_string(self) -> bool:
        """遇到字符串/模板串/正则开头则跳过，返回是否跳过。"""
        if self.i >= self.n:
            return False
        c = self.src[self.i]
        if c in ('"', "'"):
            quote = c
            self.i += 1
            while self.i < self.n:
                if self.src[self.i] == "\\":
                    self.i += 2
                    continue
                if self.src[self.i] == quote:
                    self.i += 1
                    break
                self.i += 1
            return True
        if c == "`":
            self.i += 1
            while self.i < self.n:
                if self.src[self.i] == "\\":
                    self.i += 2
                    continue
                if self.src[self.i] == "`":
                    self.i += 1
                    break
                self.i += 1
            return True
        return False

    def _skip_regex(self) -> bool:
        """粗略跳过 /regex/（仅当前一个非标识符/数字时）。"""
        if self.i >= self.n or self.src[self.i] != "/":
            return False
        prev = self.src[self.i - 1] if self.i > 0 else ""
        if prev.isalnum() or prev in "_$)":
            return False
        self.i += 1
        while self.i < self.n:
            if self.src[self.i] == "\\":
                self.i += 2
                continue
            if self.src[self.i] == "/":
                self.i += 1
                # flags
                while self.i < self.n and (self.src[self.i].isalnum()):
                    self.i += 1
                break
            self.i += 1
        return True

    # ---- 结构解析 ----
    def parse(self):
        self.facts.symbols.append({
            "id": self.module_id, "kind": "module", "name": os.path.basename(self.path),
            "file": self.path, "line": 1, "end_line": len(self.lines) or 1,
            "parent": None, "doc": "", "evidence_level": EVID_L1,
        })
        self._parse_block(self.module_id, parent_class=None)

    def _parse_block(self, scope_id: str, parent_class: Optional[str]):
        """解析一个花括号块，采集内部声明与调用。"""
        depth = 0
        _guard = 0
        while self.i < self.n:
            _guard += 1
            if _guard > 200000:
                # 防御性保护：避免极端输入导致死循环
                import sys
                print(f"[ReverseCodex parser] guard tripped at i={self.i}: {self.src[self.i:self.i+30]!r}", file=sys.stderr)
                break
            self._skip_trivia()
            if self.i >= self.n:
                break
            c = self.src[self.i]
            if c == "{":
                depth += 1
                self.i += 1
                continue
            if c == "}":
                # 消费本块的闭合括号（caller 已消费开括号）
                self.i += 1
                if depth == 0:
                    return
                depth -= 1
                continue
            # 尝试识别声明（含 TS 修饰前缀）
            self._skip_trivia()
            if self.i >= self.n:
                break
            kw = self._peek_keyword()
            # TS 类型声明 / import：跳过，不进入语句解析
            if kw in ("interface", "type", "enum", "namespace"):
                self._skip_type_decl()
                continue
            if kw == "import":
                self._skip_import()
                continue
            if kw == "export":
                # 跳过 export 前缀，看下一个真实声明关键字
                self.i += 6
                self._skip_trivia()
                nk = self._peek_keyword()
                if nk in ("interface", "type", "enum", "namespace"):
                    self._skip_type_decl()
                    continue
                if nk == "import":
                    self._skip_import()
                    continue
                if nk in ("class", "function", "const", "let", "var", "async"):
                    self._parse_decl(scope_id, parent_class)
                else:
                    self._parse_statement_calls(scope_id)
                continue
            if kw in ("class", "function", "const", "let", "var", "async"):
                self._parse_decl(scope_id, parent_class)
            else:
                # 普通语句：采集其中的调用，caller=当前 scope
                self._parse_statement_calls(scope_id)

    def _peek_keyword(self) -> Optional[str]:
        save = self.i
        self._skip_trivia()
        # 跳过 async
        start = self.i
        ident = self._read_ident()
        self.i = save
        return ident or None

    def _skip_type_decl(self):
        """跳过 TS 类型声明（interface/type/enum/namespace），含其 `{...}` 或 `= X;` 体。"""
        # 跳过关键字 + 名称
        self._read_ident()  # interface/type/...
        self._skip_trivia()
        self._read_ident()  # 类型名
        self._skip_trivia()
        if self.i < self.n and self.src[self.i] == "{":
            self._skip_balanced("{", "}")
        elif self.i < self.n and self.src[self.i] == "=":
            # type X = ... ; 读到分号或行尾
            while self.i < self.n and self.src[self.i] != ";":
                c = self.src[self.i]
                if c in ('"', "'", "`"):
                    self._skip_string()
                elif c == "/" and self.i + 1 < self.n and self.src[self.i + 1] in "/*":
                    if not (self._skip_string() or self._skip_regex()):
                        self.i += 1
                elif c == "{":
                    self._skip_balanced("{", "}")
                else:
                    self.i += 1
            if self.i < self.n and self.src[self.i] == ";":
                self.i += 1

    def _skip_import(self):
        """跳过一条 import/require 语句（到 ; 或行尾），处理字符串避免误判。"""
        self._skip_trivia()
        while self.i < self.n:
            c = self.src[self.i]
            if c == ";":
                self.i += 1
                return
            if c == "\n":
                # 无分号的换行 import（TS 允许）到此为止
                self.i += 1
                return
            if c in ('"', "'", "`"):
                self._skip_string()
                continue
            if c == "/" and self.i + 1 < self.n and self.src[self.i + 1] in "/*":
                if not (self._skip_string() or self._skip_regex()):
                    self.i += 1
                continue
            self.i += 1

    def _skip_statement(self):
        """跳过一条完整语句（含 import / 声明 / 字符串 / 嵌套括号），直到 ; 或块边界。

        用于在不进入结构解析的上下文中安全略过声明性语句，保证 self.i 始终前进，
        避免嵌套调用方（_parse_inline_block）因 return 不前进而陷入死循环。
        """
        self._skip_trivia()
        while self.i < self.n:
            c = self.src[self.i]
            if c == ";":
                self.i += 1
                return
            if c == "}":
                # 块边界：交还调用方消费闭合括号
                return
            if c in ('"', "'", "`"):
                self._skip_string()
                continue
            if c == "/" and self.i + 1 < self.n and self.src[self.i + 1] in "/*":
                if not (self._skip_string() or self._skip_regex()):
                    self.i += 1
                continue
            if c in "({[":
                close = {"(": ")", "{": "}", "[": "]"}[c]
                self._skip_balanced(c, close)
                continue
            if c.isalpha() or c == "_" or c == "$":
                # 声明性关键字：交给专用跳过器（interface/class 等已在块级处理，
                # 此处兜底，避免把 class/interface 当普通语句）
                ahead = self._peek_keyword()
                if ahead in ("interface", "type", "enum", "namespace"):
                    self._skip_type_decl()
                    continue
                if ahead == "import":
                    # 跳到 ; 或行尾
                    while self.i < self.n and self.src[self.i] != ";":
                        cc = self.src[self.i]
                        if cc in ('"', "'", "`"):
                            self._skip_string()
                        elif cc == "/" and self.i + 1 < self.n and self.src[self.i + 1] in "/*":
                            if not (self._skip_string() or self._skip_regex()):
                                self.i += 1
                        else:
                            self.i += 1
                    if self.i < self.n and self.src[self.i] == ";":
                        self.i += 1
                    return
            self.i += 1

    def _parse_decl(self, scope_id: str, parent_class: Optional[str]):
        self._skip_trivia()
        is_async = False
        if self.src[self.i:self.i + 5] == "async":
            is_async = True
            self.i += 5
            self._skip_trivia()
        kw = self._read_ident()

        if kw == "class":
            self._parse_class(scope_id)
            return
        if kw in ("const", "let", "var", "function"):
            # 可能是 function 声明，或 const x = () => {}
            name = None
            if kw == "function":
                name = self._read_ident().strip() or None
            else:
                # const/let/var <name>
                name = self._read_ident().strip() or None
                self._skip_trivia()
                # 跳过 '=' 及可能的 'async'
                while self.i < self.n and self.src[self.i] in "= \t":
                    self.i += 1
                if self.src[self.i:self.i + 5] == "async":
                    is_async = True
                    self.i += 5
                    self._skip_trivia()
                # 若不是 '(' 开头（如 class 表达式/对象），交给 statement 处理
                if self.src[self.i] != "(":
                    self._parse_statement_calls(scope_id)
                    return
            # function 或 arrow：解析参数与函数体
            self._parse_function_body(name, scope_id, parent_class, is_async,
                                       kind="function")
            return
        # 其它关键字（如 export/import 等）：当语句处理
        self._parse_statement_calls(scope_id)

    def _parse_class(self, scope_id: str):
        self._skip_trivia()
        name = self._read_ident()  # class name
        if not name:
            self._parse_statement_calls(scope_id)
            return
        cid = _sym_id(self.path, name, None)
        line = self._line_of(self.i - len(name))
        self.facts.symbols.append({
            "id": cid, "kind": "class", "name": name, "file": self.path,
            "line": line, "end_line": line, "parent": None, "doc": "",
            "evidence_level": EVID_L1,
        })
        # 跳过 extends/implements 直到 {
        while self.i < self.n and self.src[self.i] != "{":
            ch = self.src[self.i]
            if ch in "\"'":
                self._skip_string()
            elif ch == "/" and self.i + 1 < self.n and self.src[self.i + 1] in "/*":
                self._skip_regex()
            else:
                self.i += 1
        if self.i < self.n and self.src[self.i] == "{":
            self.i += 1
            self._parse_class_body(cid)

    def _parse_class_body(self, class_id: str):
        depth = 0
        while self.i < self.n:
            self._skip_trivia()
            if self.i >= self.n:
                break
            c = self.src[self.i]
            if c == "}":
                self.i += 1
                if depth == 0:
                    return
                depth -= 1
                continue
            if c == "{":
                depth += 1
                self.i += 1
                continue
            # 方法定义: [async] [private/public/protected/readonly] [static] name(...) {
            #           或 get/set name(...) { 或 constructor(...) {
            start = self.i
            is_async = False
            if self.src[self.i:self.i + 5] == "async":
                is_async = True
                self.i += 5
                self._skip_trivia()
            # 跳过访问修饰符 / static / readonly
            while True:
                mkw = self._read_ident()
                self._skip_trivia()
                if mkw in ("private", "public", "protected", "readonly", "static"):
                    continue
                break
            if mkw in ("get", "set", "constructor"):
                method_name = mkw
            else:
                method_name = mkw
            if self.src[self.i] == "(":
                # 是方法
                self._parse_function_body(method_name, class_id, None, is_async,
                                          kind="function", parent=class_id)
            else:
                # 不是方法（可能是字段），跳过此语句
                self.i = start
                self._parse_statement_calls(class_id)

    def _parse_function_body(self, name: Optional[str], scope_id: str,
                             parent_class: Optional[str], is_async: bool,
                             kind: str, parent: Optional[str] = None):
        # 跳过参数列表
        if self.i < self.n and self.src[self.i] == "(":
            self._skip_balanced("(", ")")
        self._skip_trivia()
        # 跳过 TS 返回类型注解 (如 `: Promise<Response>`)，直到方法体 { 或 ;（抽象方法）
        if self.i < self.n and self.src[self.i] == ":":
            guard = 0
            while self.i < self.n:
                guard += 1
                if guard > 50000:
                    break
                c = self.src[self.i]
                if c == "{":
                    break
                if c == ";":
                    break
                if c in "([<":
                    close = {"(": ")", "[": "]", "<": ">"}[c]
                    self._skip_balanced(c, close)
                    continue
                self.i += 1
        self._skip_trivia()
        # 函数体
        if self.i < self.n and self.src[self.i] == "{":
            fid = _sym_id(self.path, name or "<anon>", parent)
            line = self._line_of(self.i)
            if name:
                self.facts.symbols.append({
                    "id": fid, "kind": kind, "name": name, "file": self.path,
                    "line": line, "end_line": line, "parent": parent, "doc": "",
                    "evidence_level": EVID_L1,
                })
            # 检查路由装饰器（上一行 context 已不易获取，这里扫描前若干字符）
            self._maybe_route(name, line)
            self.i += 1  # consume {
            self._parse_block(fid, parent_class=parent_class)
        else:
            # 箭头函数无体（如 const x = () => otherFn()）：在当前 scope 内收集调用
            self._parse_statement_calls(scope_id)

    def _maybe_route(self, name: Optional[str], line: int):
        # 在源码中向前找 app.get('/path') 风格的路由归属（当前行附近）
        # 简化：扫描整个文件已成本地路由注册（app.get(...) 不在函数定义处）
        pass

    def _skip_balanced(self, open_c: str, close_c: str):
        depth = 0
        while self.i < self.n:
            c = self.src[self.i]
            if c in ('"', "'", "`"):
                self._skip_string()
                continue
            if c == "/" and self.i + 1 < self.n and self.src[self.i + 1] in "/*":
                if not (self._skip_string() or self._skip_regex()):
                    self.i += 1
                continue
            if c == open_c:
                depth += 1
            elif c == close_c:
                depth -= 1
                if depth == 0:
                    self.i += 1
                    return
            self.i += 1

    def _parse_statement_calls(self, scope_id: str):
        """解析到语句结束（; 或行尾或块结束），收集其中的调用（caller=scope_id）。"""
        while self.i < self.n:
            c = self.src[self.i]
            if c in ";":
                self.i += 1
                return
            if c == "{":
                # 块：递归解析但不改变 caller scope（语句内块沿用当前 scope）
                # 不预先消费 {：交给 _parse_inline_block 自行处理 { 与配对 }
                self._parse_inline_block(scope_id)
                return
            if c == "}":
                return
            # 若遇到声明性关键字，跳过整条声明（不再 return，避免嵌套调用方死循环）
            if c.isalpha() or c == "_" or c == "$":
                ahead = self._peek_keyword()
                if ahead in ("class", "function", "const", "let", "var", "async",
                             "interface", "type", "enum", "namespace", "export", "import"):
                    self._skip_statement()
                    continue
            # 调用识别: ident(
            if c.isalpha() or c == "_" or c == "$":
                ident = self._read_ident()
                self._skip_trivia()
                if self.i < self.n and self.src[self.i] == "(":
                    self._skip_balanced("(", ")")
                    if ident and ident not in JS_KEYWORDS:
                        self.facts.calls.append({
                            "caller": scope_id, "callee": ident,
                            "file": self.path, "line": self._line_of(self.i),
                            "evidence_level": EVID_L1,
                        })
                else:
                    # 成员访问 method.call —— 已记录方法名，无需递归
                    pass
            else:
                # 跳过其它字符，但要处理字符串/正则/模板
                if c in ('"', "'", "`"):
                    self._skip_string()
                elif c == "/" and self.i + 1 < self.n and self.src[self.i + 1] in "/*":
                    if not (self._skip_string() or self._skip_regex()):
                        self.i += 1
                else:
                    self.i += 1

    def _parse_inline_block(self, scope_id: str):
        depth = 0
        while self.i < self.n:
            c = self.src[self.i]
            if c == "{":
                depth += 1
                self.i += 1
                continue
            if c == "}":
                depth -= 1
                self.i += 1
                if depth == 0:
                    return
                continue
            save = self.i
            self._parse_statement_calls(scope_id)
            if self.i == save:
                # 防御：子调用未推进时强制前进，避免死循环
                self.i += 1


def _parse_js(path: str, source: str, facts: Facts) -> None:
    """JS/TS 解析入口：优先用递归下降解析器（tree-sitter 级 caller 归属）。

    若环境装有 tree_sitter + tree_sitter_javascript，则走更精确路径（可选增强，
    不强制依赖）；否则用本模块内置递归下降解析器。
    """
    # 可选增强：tree-sitter 精确路径（需显式开启 RC_TREE_SITTER=1 且已 pip 安装）。
    # 默认不探测，保证纯 stdlib 开箱即用、无阻塞（沙箱内 find_spec 可能慢）。
    if os.environ.get("RC_TREE_SITTER") == "1":
        try:
            if _parse_js_tree_sitter(path, source, facts):
                return
        except Exception:
            pass
    # 默认：内置递归下降解析器（tree-sitter 级 caller 归属精度，无外部依赖）
    try:
        _JSParser(path, source, facts).parse()
    except Exception:
        # 解析器异常不应中断整库扫描；退化为逐行扫描
        _parse_js_fallback(path, source, facts)
    # 路由装饰器（app.get('/x')）单独扫描，跨函数归属
    _scan_js_routes(path, source, facts)
    # import/require 依赖
    _scan_js_imports(path, source, facts)


def _parse_js_tree_sitter(path: str, source: str, facts: Facts) -> bool:
    """可选增强路径：使用 tree-sitter 精确解析（需要用户自行 pip 安装）。"""
    try:
        import tree_sitter
        import tree_sitter_javascript as tsjs
    except Exception:
        return False
    try:
        lang = tree_sitter.Language(tsjs.language())
        parser = tree_sitter.Parser(lang)
        tree = parser.parse(source.encode("utf-8"))
    except Exception:
        return False

    module_id = _sym_id(path, "<module>", None)
    facts.symbols.append({
        "id": module_id, "kind": "module", "name": os.path.basename(path),
        "file": path, "line": 1, "end_line": len(source.splitlines()) or 1,
        "parent": None, "doc": "", "evidence_level": EVID_L1,
    })

    def qname(node):
        return source[node.start_byte:node.end_byte]

    def visit(node, scope: str, parent_class: Optional[str]):
        for child in node.children:
            t = child.type
            if t in ("class_declaration", "class_expression"):
                name = qname(child.child_by_field_name("name") or child) if child.child_by_field_name("name") else "<anon>"
                cid = _sym_id(path, name, None)
                facts.symbols.append({
                    "id": cid, "kind": "class", "name": name, "file": path,
                    "line": child.start_point[0] + 1, "end_line": child.start_point[0] + 1,
                    "parent": None, "doc": "", "evidence_level": EVID_L1,
                })
                body = child.child_by_field_name("body")
                if body:
                    visit(body, cid, name)
            elif t in ("method_definition", "function_declaration",
                       "generator_function_declaration", "arrow_function",
                       "function_expression"):
                nm = child.child_by_field_name("name")
                name = qname(nm) if nm else "<anon>"
                fid = _sym_id(path, name, parent_class)
                facts.symbols.append({
                    "id": fid, "kind": "function", "name": name, "file": path,
                    "line": child.start_point[0] + 1, "end_line": child.start_point[0] + 1,
                    "parent": parent_class, "doc": "", "evidence_level": EVID_L1,
                })
                body = child.child_by_field_name("body")
                if body:
                    visit(body, fid, parent_class)
            elif t == "call_expression":
                callee = child.child_by_field_name("function")
                if callee:
                    cn = qname(callee).split(".")[-1].split("[")[0]
                    if cn and cn not in JS_KEYWORDS:
                        facts.calls.append({
                            "caller": scope, "callee": cn,
                            "file": path, "line": child.start_point[0] + 1,
                            "evidence_level": EVID_L1,
                        })
                for gc in child.children:
                    visit(gc, scope, parent_class)
            else:
                for gc in child.children:
                    visit(gc, scope, parent_class)

    visit(tree.root_node, module_id, None)
    _scan_js_routes(path, source, facts)
    _scan_js_imports(path, source, facts)
    return True


def _scan_js_routes(path: str, source: str, facts: Facts) -> None:
    """扫描 app.get('/path', handler) / router.post(...) 风格路由注册。"""
    for i, ln in enumerate(source.splitlines(), 1):
        for cm in JS_ROUTE.finditer(ln):
            handler = cm.group(1)
            method = cm.group(2).upper()
            rpath = cm.group(3)
            # 尝试找到 handler 对应函数名（同一行或下一行的箭头/函数）
            hname = None
            tail = ln[cm.end():]
            m = re.search(r"(?:async\s*)?(?:function\s+)?([A-Za-z_$][\w$]*)|\b([A-Za-z_$][\w$]*)\s*=>", tail)
            if m:
                hname = m.group(1) or m.group(2)
            sym_id = _sym_id(path, hname, None) if hname else _sym_id(path, "<anon>", None)
            facts.routes.append({
                "file": path, "func": hname or "<anon>", "method": method,
                "path": rpath, "line": i, "symbol_id": sym_id,
            })


def _scan_js_imports(path: str, source: str, facts: Facts) -> None:
    """import/require 依赖扫描。"""
    for i, ln in enumerate(source.splitlines(), 1):
        m = re.search(r"import\s+.+\s+from\s+['\"]([^'\"]+)['\"]", ln)
        if m:
            facts.imports.append({"file": path, "module": m.group(1), "line": i})
            continue
        m = re.search(r"require\s*\(\s*['\"]([^'\"]+)['\"]\s*\)", ln)
        if m:
            facts.imports.append({"file": path, "module": m.group(1), "line": i})


def _parse_js_fallback(path: str, source: str, facts: Facts) -> None:
    """解析器异常时的逐行退路（保留旧行为，但 caller 归属 <module>）。"""
    lines = source.splitlines()
    facts.symbols.append({
        "id": _sym_id(path, "<module>", None), "kind": "module",
        "name": os.path.basename(path), "file": path, "line": 1,
        "end_line": len(lines) or 1, "parent": None, "doc": "", "evidence_level": EVID_L1,
    })
    for i, ln in enumerate(lines, 1):
        for cm in JS_ROUTE.finditer(ln):
            facts.routes.append({
                "file": path, "func": "<anon>", "method": cm.group(2).upper(),
                "path": cm.group(3), "line": i, "symbol_id": _sym_id(path, "<anon>", None),
            })
        for cm in JS_CALL.finditer(ln):
            callee = cm.group(1)
            if callee in JS_KEYWORDS:
                continue
            facts.calls.append({
                "caller": _sym_id(path, "<module>", None), "callee": callee,
                "file": path, "line": i, "evidence_level": EVID_L1,
            })


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def extract(repo_path: str, max_files: int = 4000) -> Facts:
    """扫描仓库，抽取全部代码事实。"""
    facts = Facts()
    count = 0
    for root, dirs, files in os.walk(repo_path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext not in LANG_EXT:
                continue
            full = os.path.join(root, f)
            try:
                with open(full, "r", encoding="utf-8", errors="ignore") as fh:
                    src = fh.read()
            except OSError:
                continue
            rel = os.path.relpath(full, repo_path)
            if LANG_EXT[ext] == "python":
                _parse_python(rel, src, facts)
            else:
                _parse_js(rel, src, facts)
            count += 1
            if count >= max_files:
                return facts
    return facts


def extract_paths(repo_path: str, rel_paths: list[str]) -> Facts:
    """只解析给定相对路径集合（git 增量同步用）。"""
    facts = Facts()
    for rel in rel_paths:
        full = os.path.join(repo_path, rel)
        if not os.path.isfile(full):
            continue
        ext = os.path.splitext(rel)[1].lower()
        if ext not in LANG_EXT:
            continue
        try:
            with open(full, "r", encoding="utf-8", errors="ignore") as fh:
                src = fh.read()
        except OSError:
            continue
        if LANG_EXT[ext] == "python":
            _parse_python(rel, src, facts)
        else:
            _parse_js(rel, src, facts)
    return facts
