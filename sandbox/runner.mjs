// Runs AI-written Python inside WebAssembly. Started by taskmesh/sandbox.py with
// Node's permission model on: no network, no child processes, no file writes,
// and reads limited to this folder.
import { loadPyodide } from "pyodide";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { constants } from "node:fs";

// Pyodide asks for the file-flag constants through process.binding, which the
// permission model blocks. Hand it those numbers and nothing else.
process.binding = () => ({ fs: { ...constants } });

const HARNESS = `
import ast, json, sys, types

class _StepLimit(BaseException):
    pass

def _run(payload):
    job = json.loads(payload)
    sys.setrecursionlimit(400)
    limit = job["max_steps"]

    def load(name, code):
        mod = types.ModuleType(name)
        sys.modules[name] = mod
        exec(compile(code, name + ".py", "exec"), mod.__dict__)
        return mod

    def guarded(fn):
        steps = 0
        def trace(frame, event, arg):
            nonlocal steps
            steps += 1
            if steps > limit:
                raise _StepLimit()
            return trace
        sys.settrace(trace)
        try:
            return {"value": repr(fn())[:4000]}
        except _StepLimit:
            return {"error": "StepLimit", "message": "ran too long (possible infinite loop)"}
        except BaseException as exc:
            return {"error": type(exc).__name__, "message": str(exc)[:300]}
        finally:
            sys.settrace(None)

    for name, code in job["dependencies"].items():
        load(name, code)
    out = []
    for code in job["variants"]:
        box = {}
        def start():
            box["mod"] = load(job["module"], code)
        loaded = guarded(start)
        if "error" in loaded:
            out.append([loaded] * len(job["cases"]))
            continue
        fn = getattr(box["mod"], job["module"], None)
        rows = []
        for case in job["cases"]:
            args, kwargs = ast.literal_eval(case)
            rows.append(guarded(lambda: fn(*args, **kwargs)))
        out.append(rows)
    return json.dumps(out)
`;

let input = "";
for await (const chunk of process.stdin) input += chunk;

const here = path.dirname(fileURLToPath(import.meta.url));
const silent = () => {};
const py = await loadPyodide({
  indexURL: path.join(here, "node_modules", "pyodide"),
  stdout: silent,
  stderr: silent,
  jsglobals: { Object, Array, Promise, Error, setTimeout, clearTimeout },
});
// The permission model does not cover signals to other processes, so remove them.
for (const name of ["kill", "_kill", "_debugProcess", "abort", "dlopen", "binding"]) {
  Object.defineProperty(process, name, { value: undefined, configurable: false, writable: false });
}
const ns = py.globals.get("dict")();
py.runPython(HARNESS, { globals: ns });
const result = ns.get("_run")(input);
process.stdout.write(result, () => process.exit(0));
