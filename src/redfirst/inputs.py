"""Typed inputs, built around the constants that appear in the code under review."""

from __future__ import annotations

import ast
import json
import random
import urllib.request

INTS = [0, 1, -1, 2, 3, 7, 10, 100, 999, -50]
FLOATS = [0.0, 1.0, -1.0, 0.5, 2.675, 99.99, 1e6]
TEXTS = ["", "a", "abc", "Hello World", "  padded  ", "a,b", "UPPER", "नमस्ते", "a-b_c", "12", "x\ny"]


class Unsupported(Exception):
    pass


def pool(annotation: str | None, constants: list, rng: random.Random, depth: int = 0) -> list:
    numbers = [c for c in constants if type(c) is int and abs(c) < 10**9]
    decimals = [c for c in constants if type(c) is float]
    words = [c for c in constants if isinstance(c, str) and 0 < len(c) < 30]
    if annotation is None:
        raise Unsupported("a parameter has no type annotation")
    node = ast.parse(annotation.strip("'\""), mode="eval").body
    return _pool(node, numbers, decimals, words, rng, depth)


def _pool(node, numbers, decimals, words, rng, depth) -> list:
    def again(item):
        return _pool(item, numbers, decimals, words, rng, depth + 1)

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return again(node.left) + again(node.right)
    if isinstance(node, ast.Constant) and node.value is None:
        return [None]
    if isinstance(node, ast.Name):
        match node.id:
            case "int":
                near = [n + d for n in numbers for d in (-1, 0, 1)]
                return list(dict.fromkeys(near + INTS))
            case "float":
                near = [float(n) + d for n in decimals + numbers for d in (-0.01, 0, 0.01)]
                return list(dict.fromkeys(near + FLOATS))
            case "bool":
                return [False, True]
            case "str":
                mixed = [f"{w}x" for w in words[:4]] + [f"x{w}y" for w in words[:4]]
                return list(dict.fromkeys(words + mixed + TEXTS))
            case "list" | "dict" | "tuple" | "set":
                raise Unsupported(f"'{node.id}' needs element types")
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and depth < 3:
        kind = node.value.id
        inner = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if kind == "Optional":
            return [None, *again(inner[0])]
        if kind in ("list", "List", "Sequence", "Iterable", "set"):
            items = again(inner[0])
            made = [[], *[[item] for item in items[:6]], [items[0]] * 2]
            made += [rng.choices(items, k=rng.choice([2, 3, 4, 6])) for _ in range(30)]
            if kind == "set":
                return [set(m) for m in made if all(not isinstance(x, list | dict) for x in m)]
            return made
        if kind in ("dict", "Dict"):
            keys, values = again(inner[0]), again(inner[1])
            return [{}] + [
                dict(zip(rng.sample(keys, k), rng.choices(values, k=k), strict=True))
                for k in [min(n, len(keys)) for n in (1, 1, 2, 2, 3, 3, 4)]
            ]
        if kind == "tuple" and not any(isinstance(i, ast.Constant) for i in inner):
            columns = [again(i) for i in inner]
            return [tuple(rng.choice(c) for c in columns) for _ in range(20)]
    raise Unsupported(f"type '{ast.unparse(node)}' is not supported")


def generate(params, constants, count: int, seed: int = 5) -> list[tuple]:
    rng = random.Random(seed)
    pools = [pool(annotation, constants, rng) for _, annotation, _ in params]
    required = sum(not optional for *_, optional in params)
    made: dict[str, tuple] = {}
    for index in range(count * 4):
        size = len(pools) if index % 4 else required
        row = tuple(
            p[index % len(p)] if index < len(p) and rng.random() < 0.5 else rng.choice(p)
            for p in pools[:size]
        )
        made.setdefault(repr(row), row)
        if len(made) >= count:
            break
    return list(made.values())


def suggest(
    change, description: str, model: str, host: str = "http://127.0.0.1:11434"
) -> list[tuple]:
    """Ask a free local model for more inputs. It can only suggest; execution decides."""
    prompt = (
        "Suggest up to 8 argument lists that could behave differently between OLD and NEW.\n"
        "Each item is a Python tuple literal with all positional arguments, such as (3, 'a').\n"
        f"PR: {description}\n\nOLD:\n{change.base_source}\n\nNEW:\n{change.head_source}"
    )
    schema = {
        "type": "object",
        "properties": {"calls": {"type": "array", "items": {"type": "string"}, "maxItems": 8}},
        "required": ["calls"],
    }
    body = {
        "model": model,
        "stream": False,
        "format": schema,
        "options": {"temperature": 0, "seed": 7, "num_ctx": 4096, "num_predict": 500},
        "messages": [{"role": "user", "content": prompt}],
    }
    request = urllib.request.Request(f"{host}/api/chat", json.dumps(body).encode())
    with urllib.request.urlopen(request, timeout=180) as response:
        content = json.loads(response.read())["message"]["content"]
    rows = []
    try:
        calls = json.loads(content)["calls"]
    except (ValueError, KeyError):
        return []
    for text in calls:
        try:
            row = ast.literal_eval(text)
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            continue
        row = row if isinstance(row, tuple) else (row,)
        if sum(not optional for *_, optional in change.params) <= len(row) <= len(change.params):
            rows.append(row)
    return rows
