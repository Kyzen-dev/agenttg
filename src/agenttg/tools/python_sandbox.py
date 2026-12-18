"""run_python tool: sandboxed Python via Pyodide (WASM) in a Node subprocess."""
from __future__ import annotations

import ast
import asyncio
import json
import os
import shutil
import tempfile
from pathlib import Path

from langchain_core.tools import BaseTool, tool

ROOT = Path(__file__).resolve().parents[3]
RUNNER = ROOT / "scripts" / "pyodide_runner.mjs"
MAX_CODE_CHARS = 20000

SAFE_MODULES = frozenset({
    "math", "statistics", "datetime", "json", "re", "collections", "itertools",
    "functools", "decimal", "fractions", "random", "string", "textwrap", "operator",
    "heapq", "bisect", "numbers", "typing", "unicodedata",
})
FORBIDDEN_NAMES = frozenset({
    "eval", "exec", "compile", "open", "input", "breakpoint", "exit", "quit",
    "globals", "locals", "vars", "getattr", "setattr", "delattr", "help",
})


def validate_python_code(code: str) -> str | None:
    text = (code or "").strip()
    if not text:
        return "کد خالی است."
    if len(text) > MAX_CODE_CHARS:
        return "کد بیش از حد طولانی است (حداکثر ۲۰۰۰۰ کاراکتر)."
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return f"خطای نگارش کد (خط {exc.lineno}): {exc.msg}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in SAFE_MODULES:
                    return f"ماژول «{root}» در sandbox مجاز نیست."
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if node.level or root not in SAFE_MODULES:
                return f"ماژول «{node.module or ''}» در sandbox مجاز نیست."
        elif isinstance(node, ast.Name):
            if node.id.startswith("__") or node.id in FORBIDDEN_NAMES:
                return f"استفاده از «{node.id}» در sandbox مجاز نیست."
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                return "دسترسی به ویژگی‌های داخلی (__...) در sandbox مجاز نیست."
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in FORBIDDEN_NAMES:
                return f"فراخوانی «{func.id}» در sandbox مجاز نیست."
    return None


async def run_pyodide(code: str, timeout: float = 20.0) -> dict:
    node = shutil.which("node")
    if not node:
        return {"ok": False, "error": "Node.js برای اجرای sandbox نصب نیست."}
    if not RUNNER.exists():
        return {"ok": False, "error": "runner مربوط به Pyodide پیدا نشد."}
    tmpdir = tempfile.mkdtemp(prefix="agenttg_py_")
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    env.update({"TEMP": tmpdir, "TMP": tmpdir})
    try:
        try:
            proc = await asyncio.create_subprocess_exec(
                node,
                str(RUNNER),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=tmpdir,
                env=env,
            )
        except Exception as exc:
            return {"ok": False, "error": f"اجرای sandbox ممکن نشد ({type(exc).__name__})."}
        payload = json.dumps({"code": code}).encode("utf-8")
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(payload), timeout=timeout)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return {"ok": False, "error": f"اجرای کد بیش از {int(timeout)} ثانیه طول کشید و متوقف شد."}
        out = stdout.decode("utf-8", "replace").strip()
        err = stderr.decode("utf-8", "replace").strip()
        line = out.splitlines()[-1] if out else ""
        try:
            result = json.loads(line)
            if isinstance(result, dict):
                return result
        except Exception:
            pass
        return {"ok": False, "error": (err or out or "پاسخ نامعتبر از sandbox")[:1000]}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def python_tools(*, runner=run_pyodide, timeout: float = 20.0) -> list[BaseTool]:
    @tool
    async def run_python(code: str) -> str:
        """اجرای کد پایتون ساده در sandbox ایزوله (Pyodide/WASM؛ بدون فایل‌سیستم/شبکه). فقط ماژول‌های امن مثل math/json/re/datetime مجازند."""
        problem = validate_python_code(code)
        if problem:
            return f"⚠️ {problem}"
        try:
            result = await runner(code, timeout=timeout)
        except Exception:
            return "⚠️ اجرای کد در sandbox با خطا مواجه شد."
        if not isinstance(result, dict):
            return "⚠️ پاسخ نامعتبر از sandbox."
        stdout = str(result.get("stdout", "") or "").strip()
        error = str(result.get("error", "") or "").strip()
        if error:
            return f"❌ خطای اجرای کد:\n{error[:1500]}"
        if not stdout:
            return "✅ کد بدون خروجی اجرا شد."
        return f"✅ خروجی:\n{stdout[:4000]}"

    return [run_python]
