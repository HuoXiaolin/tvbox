"""Script entry point, run only inside a disposable, account-free container."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from walk import explore


def load_python(path):
    spec = importlib.util.spec_from_file_location("source", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["source"] = module
    spec.loader.exec_module(module)
    spider = module.Spider()
    return lambda method, *args: getattr(spider, method)(*args)


def load_js(proc):
    def invoke(method, *args):
        proc.stdin.write(json.dumps([method, args]) + "\n")
        proc.stdin.flush()
        while True:
            line = proc.stdout.readline(4*1024*1024)
            if not line:
                raise EOFError
            if line.startswith("TVBOX_REPLY="):
                return json.loads(line.split("=", 1)[1])
    return invoke


def emit(result):
    print("\nTVBOX_TRIAL=" + json.dumps(result, ensure_ascii=True), flush=True)


def progress(samples):
    # A late timeout must not discard two already complete examples.
    if len(samples) >= 2:
        emit({"examples": samples})


def main(path):
    node = None
    try:
        flags = json.loads((path.parent.parent/"player-flags.json").read_text("utf8"))
        if path.suffix == ".js":
            node = subprocess.Popen(["node", "js_trial.mjs", str(path)], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, text=True, encoding="utf8")
            invoke = load_js(node)
        else:
            invoke = load_python(path)
        emit(explore(invoke, progress, flags=flags))
    except Exception:
        emit({"reason": "runtimeError"})
    finally:
        if node is not None:
            node.terminate()
            node.wait(timeout=2)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
