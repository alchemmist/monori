# Copyright (c) 2026
"""Resolve Python cast aliases and lexical shadowing for the type safety gate."""

from __future__ import annotations

import ast


def python_cast_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    """
    Resolve direct and module-qualified names that definitely refer to typing.cast.
    """
    direct: set[str] = set()
    modules: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in {"typing", "typing_extensions"}:
                    modules.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module in {"typing", "typing_extensions"}:
            for alias in node.names:
                if alias.name == "cast":
                    direct.add(alias.asname or alias.name)
    return direct, modules


def python_cast_form(call: ast.Call, direct: set[str], modules: set[str]) -> str | None:
    """
    Return the resolved cast form for a Python call, if it is typing.cast.
    """
    function = call.func
    if isinstance(function, ast.Name) and function.id in direct:
        return function.id
    if (
        isinstance(function, ast.Attribute)
        and function.attr == "cast"
        and isinstance(function.value, ast.Name)
        and function.value.id in modules
    ):
        return f"{function.value.id}.cast"
    return None


def parent_nodes(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    """
    Index AST parents for lexical binding checks.
    """
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def function_scope(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> ast.AST | None:
    """
    Return the nearest function-like scope containing a node.
    """
    current = parents.get(node)
    while current is not None:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return current
        current = parents.get(current)
    return None


def name_is_shadowed(
    tree: ast.Module,
    call: ast.Call,
    name: str,
    parents: dict[ast.AST, ast.AST],
) -> bool:
    """
    Check whether a local or later module binding replaces an imported cast name.
    """
    scope = function_scope(call, parents)
    for node in ast.walk(scope or tree):
        if not isinstance(node, ast.Name) or not isinstance(node.ctx, ast.Store):
            continue
        if node.id != name or function_scope(node, parents) is not scope:
            continue
        if scope is not None or (node.lineno, node.col_offset) < (call.lineno, call.col_offset):
            return True
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        arguments = [*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs]
        arguments.extend(
            argument for argument in (scope.args.vararg, scope.args.kwarg) if argument is not None
        )
        return any(argument.arg == name for argument in arguments)
    return False
