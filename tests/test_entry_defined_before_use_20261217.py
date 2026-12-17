"""入口（ログイン前の画面）から使う関数は、入口より前で定義されていること。

アプリは上から順に実行され、入口は会員判定の途中で st.stop() する。
入口より後ろで定義した関数を入口から呼ぶと、本番で NameError になる
（2026-12-17、レシー撮るの登録なし体験で _step_label が未定義）。
AppTest が動かない環境でも検出できるよう、構文木で調べる。
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _top_level_defs(tree):
    defs = {}
    for node in tree.body:
        names = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)]
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [(a.asname or a.name).split(".")[0] for a in node.names]
        for name in names:
            defs.setdefault(name, []).append(node)
    return defs


def _late_names(tree, roots, call_line):
    defs = _top_level_defs(tree)
    seen, late = set(), []

    def visit(name, chain):
        if name in seen or name not in defs:
            return
        seen.add(name)
        if min(n.lineno for n in defs[name]) > call_line:
            late.append(" -> ".join(chain))
        for node in defs[name]:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                local = {a.arg for a in node.args.args + node.args.kwonlyargs}
                for n in ast.walk(node):
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in local:
                        visit(n.id, chain + [n.id])

    for root in roots:
        visit(root, [root])
    return late


def test_reshitoru_entry_uses_only_names_defined_before_it():
    src = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    call_line = next(
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "render_free_entry"
    )
    assert _late_names(tree, ["render_free_entry"], call_line) == []


def test_un_entry_uses_only_names_defined_before_it():
    src = (ROOT / "un_cashflow.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    block = next(
        n
        for n in tree.body
        if isinstance(n, ast.If)
        and ast.unparse(n.test)
        == "not st.session_state['user_email'] or not st.session_state['access_token']"
    )
    roots = sorted(
        {n.id for n in ast.walk(block) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    )
    assert _late_names(tree, roots, block.lineno) == []
