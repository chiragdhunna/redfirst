"""Runs in a child process: call one function many times and record what happens."""

import ast
import contextlib
import importlib
import io
import json
import sys


def main() -> None:
    job_path, out_path = sys.argv[1:3]
    with open(job_path, encoding="utf-8") as file:
        job = json.load(file)
    sys.path[:0] = job["path"]
    with open(out_path, "a", encoding="utf-8") as out:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                function = getattr(importlib.import_module(job["module"]), job["name"])
        except BaseException as error:
            out.write(json.dumps({"fatal": f"{type(error).__name__}: {error}"}) + "\n")
            return
        for source in job["calls"][job["start"] :]:
            args = ast.literal_eval(source)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    value = function(*args)
                    if hasattr(value, "__next__"):
                        value = list(value)
                record = {"value": repr(value), "args": repr(args)}
            except Exception as error:
                record = {"error": type(error).__name__, "message": str(error)[:200]}
            out.write(json.dumps(record) + "\n")
            out.flush()


if __name__ == "__main__":
    main()
