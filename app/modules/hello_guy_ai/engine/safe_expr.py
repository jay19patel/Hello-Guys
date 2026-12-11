"""Safe AST-based expression evaluator for automation trigger conditions (no eval/exec)."""

import ast
import operator
from typing import Any

from app.modules.hello_guy_ai.exceptions import SafeExpressionError

_CMP_OPS: dict[type[ast.cmpop], Any] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}


class SafeExpressionEvaluator:
    """Evaluates boolean trigger guard expressions strictly via whitelisted AST nodes."""

    def validate(self, expression: str) -> None:
        """Validate AST syntax and allowed operators without evaluating values."""
        clean = expression.strip()
        if not clean:
            return
        try:
            tree = ast.parse(clean, mode="eval")
        except SyntaxError as exc:
            raise SafeExpressionError(f"Invalid trigger condition syntax: {exc}") from exc
        self._validate_node(tree.body)

    def _validate_node(self, node: ast.AST) -> None:
        if isinstance(node, (ast.Constant, ast.Name)):
            return
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise SafeExpressionError("Private attribute access is forbidden.")
            self._validate_node(node.value)
            return
        if isinstance(node, ast.Subscript):
            self._validate_node(node.value)
            self._validate_node(node.slice)
            return
        if isinstance(node, (ast.List, ast.Tuple)):
            for el in node.elts:
                self._validate_node(el)
            return
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            self._validate_node(node.operand)
            return
        if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
            for val in node.values:
                self._validate_node(val)
            return
        if isinstance(node, ast.Compare):
            self._validate_node(node.left)
            for op, comp in zip(node.ops, node.comparators, strict=True):
                if type(op) not in _CMP_OPS:
                    raise SafeExpressionError(
                        f"Unsupported comparison operator: {type(op).__name__}"
                    )
                self._validate_node(comp)
            return
        raise SafeExpressionError(f"Disallowed AST expression node: {type(node).__name__}")

    def evaluate(self, expression: str, context: dict[str, Any]) -> bool:
        clean = expression.strip()
        if not clean:
            return True
        self.validate(clean)
        tree = ast.parse(clean, mode="eval")
        return bool(self._eval_node(tree.body, context))

    def _eval_node(self, node: ast.AST, ctx: dict[str, Any]) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in {"True", "False", "None"}:
                return {"True": True, "False": False, "None": None}[node.id]
            return ctx.get(node.id)
        if isinstance(node, ast.Attribute):
            target = self._eval_node(node.value, ctx)
            if node.attr.startswith("_"):
                raise SafeExpressionError("Private attribute access is forbidden.")
            if isinstance(target, dict):
                return target.get(node.attr)
            return getattr(target, node.attr, None)
        if isinstance(node, ast.Subscript):
            target = self._eval_node(node.value, ctx)
            key = self._eval_node(node.slice, ctx)
            if isinstance(target, dict):
                return target.get(key)
            raise SafeExpressionError("Subscript only permitted on dictionaries.")
        if isinstance(node, (ast.List, ast.Tuple)):
            return [self._eval_node(el, ctx) for el in node.elts]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not bool(self._eval_node(node.operand, ctx))
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                return all(bool(self._eval_node(v, ctx)) for v in node.values)
            if isinstance(node.op, ast.Or):
                return any(bool(self._eval_node(v, ctx)) for v in node.values)
            raise SafeExpressionError("Unsupported boolean operator.")
        if isinstance(node, ast.Compare):
            left = self._eval_node(node.left, ctx)
            for op, comp in zip(node.ops, node.comparators, strict=True):
                fn = _CMP_OPS.get(type(op))
                if fn is None:
                    raise SafeExpressionError(
                        f"Unsupported comparison operator: {type(op).__name__}"
                    )
                right = self._eval_node(comp, ctx)
                try:
                    passed = bool(fn(left, right))
                except TypeError:
                    return False
                if not passed:
                    return False
                left = right
            return True
        raise SafeExpressionError(f"Disallowed AST expression node: {type(node).__name__}")
