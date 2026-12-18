import { loadPyodide } from "pyodide";
import fs from "node:fs";

const raw = fs.readFileSync(0, "utf-8") || "{}";
let code = "";
try {
  const input = JSON.parse(raw);
  code = String(input.code || "");
} catch (err) {
  console.log(JSON.stringify({ ok: false, stdout: "", stderr: "", error: "ورودی نامعتبر" }));
  process.exit(0);
}

let py;
try {
  py = await loadPyodide();
} catch (err) {
  console.log(JSON.stringify({
    ok: false, stdout: "", stderr: "",
    error: "بارگذاری Pyodide ناموفق بود: " + (err && err.message ? err.message : String(err)),
  }));
  process.exit(0);
}

// Defense in depth: restrict imports even if Python-side validation is bypassed.
try {
  py.runPython(`
import builtins

_SAFE_MODULES = {
    "math", "statistics", "datetime", "json", "re", "collections", "itertools",
    "functools", "decimal", "fractions", "random", "string", "textwrap", "operator",
    "heapq", "bisect", "numbers", "typing", "unicodedata",
}
_real_import = builtins.__import__


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0:
        raise ImportError("import نسبی مجاز نیست")
    root = str(name).split(".")[0]
    if root not in _SAFE_MODULES:
        raise ImportError("ماژول مجاز نیست: " + str(name))
    return _real_import(name, globals, locals, fromlist, level)


builtins.__import__ = _safe_import
`);
} catch (err) {
  console.log(JSON.stringify({
    ok: false, stdout: "", stderr: "",
    error: "راه‌اندازی محدودیت sandbox ناموفق بود: " + (err && err.message ? err.message : String(err)),
  }));
  process.exit(0);
}

let stdout = "";
let stderr = "";
py.setStdout({ batched: (line) => { stdout += line + "\n"; } });
py.setStderr({ batched: (line) => { stderr += line + "\n"; } });

let error = "";
try {
  const result = await py.runPythonAsync(code);
  if (result !== undefined && result !== null) {
    const text = String(result);
    if (text && text !== "None") {
      stdout += text + "\n";
    }
  }
} catch (err) {
  error = err && err.message ? String(err.message) : String(err);
}

console.log(JSON.stringify({ ok: !error, stdout, stderr, error }));
process.exit(0);
