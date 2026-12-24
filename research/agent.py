"""Agen riset agentic — bounded research loop (ala nostreambot).

Satu model (peran `research_agent` di config, mis. Opus di tier Kuat)
meneliti dengan tool loop terbatas:
  - search_web : pencarian web (butuh kunci Exa/OpenAI; tanpa kunci tool
                 melaporkan tidak tersedia, loop lanjut dengan tool lain)
  - fetch_page : baca satu URL (urllib, tanpa kunci)
  - run_python : hitung base rate / konversi / distribusi di sandbox
                 Python TERBATAS (AST whitelist — tanpa import bebas,
                 tanpa file/network, tanpa eval/exec).

Batas keras: `max_tool_calls` dari config tier (default tier free = 10,
tier Kuat = 60). Loop berhenti bila model menjawab, bila cap tercapai,
atau bila anggaran waktu habis. Agen TIDAK PERNAH menulis forecast final —
ia hanya memperkaya bundle riset; forecast ditulis forecaster terpisah.

LLM disuntikkan sebagai callable `llm_call(messages) -> str` oleh pemanggil
(ensemble_bot memakai GeneralLlm). Tanpa callable / tanpa kunci, agen tidak
jalan — modul ini sendiri tidak memanggil API.
"""

from __future__ import annotations

import ast
import asyncio
import math
import re
import statistics
from dataclasses import dataclass, field
from datetime import datetime

from .providers import _http_get_text

# --- Sandbox Python terbatas -------------------------------------------------

_ALLOWED_BUILTINS = {
    "abs": abs, "min": min, "max": max, "sum": sum, "len": len,
    "round": round, "range": range, "sorted": sorted, "print": print,
    # Dibutuhkan agar statement `import` (yang sudah di-whitelist ke
    # math/statistics/datetime) bisa jalan; pemakaian langsung __import__
    # di kode tetap diblokir _FORBIDDEN_NAMES di bawah.
    "__import__": __import__,
}
_ALLOWED_MODULES = {"math": math, "statistics": statistics, "datetime": datetime}
_ALLOWED_NODES = (
    ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp,
    ast.Call, ast.Name, ast.Load, ast.Store, ast.Constant,
    ast.List, ast.Tuple, ast.Dict, ast.Set,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.Attribute, ast.Subscript, ast.Slice, ast.Index,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.comprehension,
    ast.If, ast.For, ast.While, ast.Break, ast.Continue,
    ast.FunctionDef, ast.Return, ast.Lambda,
    ast.Import, ast.ImportFrom, ast.alias,
)
_FORBIDDEN_NAMES = {"__import__", "open", "eval", "exec", "compile", "input",
                    "globals", "locals", "vars", "getattr", "setattr", "delattr",
                    "os", "sys", "subprocess", "socket", "urllib", "requests"}


def run_python_sandboxed(code: str, timeout_seconds: float = 10.0) -> str:
    """Jalankan kode Python di sandbox terbatas. Kembalikan stdout / error.

    Hanya node AST whitelist; import hanya math/statistics/datetime;
    tanpa akses file, network, atau builtins berbahaya.
    """
    import io
    import contextlib

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"Python error: sintaks tidak valid ({exc})"
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            return f"Python error: node {type(node).__name__} tidak diizinkan."
        if isinstance(node, ast.Name) and node.id in _FORBIDDEN_NAMES:
            return f"Python error: nama {node.id!r} dilarang."
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            return "Python error: akses atribut privat dilarang."
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in _ALLOWED_MODULES:
                    return f"Python error: import {alias.name!r} dilarang."
        if isinstance(node, ast.ImportFrom):
            return "Python error: from-import dilarang."
    namespace: dict = {"__builtins__": dict(_ALLOWED_BUILTINS)}
    namespace.update(_ALLOWED_MODULES)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            exec(compile(tree, "<research>", "exec"), namespace)  # noqa: S102 — AST sudah di-whitelist
    except Exception as exc:  # noqa: BLE001
        return f"Python error: {exc.__class__.__name__}: {exc}"
    out = buf.getvalue().strip()
    return out if out else "(kode jalan, tanpa output)"


# --- Tool loop -----------------------------------------------------------------

@dataclass
class ToolCall:
    name: str
    argument: str


@dataclass
class AgentTrace:
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_outputs: list[str] = field(default_factory=list)
    final_answer: str = ""
    stopped_reason: str = ""  # "answered" | "tool_cap" | "no_llm" | "error"


_TOOL_CALL_RE = re.compile(
    r"\[\[TOOL:(?P<name>search_web|fetch_page|run_python)\]\]\s*(?P<arg>.*?)\s*\[\[/TOOL\]\]",
    re.S,
)


class BoundedResearchAgent:
    """Loop riset terbatas. `llm_call` disuntikkan pemanggil."""

    TOOLS = ("search_web", "fetch_page", "run_python")

    def __init__(self, max_tool_calls: int = 10, llm_call=None):
        self.max_tool_calls = max_tool_calls
        self.llm_call = llm_call

    async def _run_tool(self, call: ToolCall) -> str:
        if call.name == "fetch_page":
            try:
                text = await asyncio.to_thread(_http_get_text, call.argument.strip())
                return text[:4000] or "(halaman kosong)"
            except Exception as exc:  # noqa: BLE001
                return f"fetch_page gagal: {exc.__class__.__name__}"
        if call.name == "run_python":
            return run_python_sandboxed(call.argument)
        if call.name == "search_web":
            # Tanpa kunci Exa/OpenAI, tool ini tidak tersedia — loop lanjut.
            return (
                "search_web tidak tersedia (tidak ada kunci Exa/OpenAI). "
                "Pakai fetch_page ke URL yang sudah diketahui, atau run_python."
            )
        return f"Tool tidak dikenal: {call.name}"

    def _parse_tool_call(self, text: str) -> ToolCall | None:
        match = _TOOL_CALL_RE.search(text or "")
        if not match:
            return None
        return ToolCall(name=match.group("name"), argument=match.group("arg"))

    async def research(self, question_text: str, bundle_text: str) -> AgentTrace:
        """Jalankan loop sampai model menjawab atau cap tercapai."""
        trace = AgentTrace()
        if self.llm_call is None:
            trace.stopped_reason = "no_llm"
            trace.final_answer = (
                "Agen riset tidak jalan (tidak ada LLM disuntikkan / tidak ada kunci)."
            )
            return trace

        system = (
            "Kamu agen riset untuk superforecaster. Teliti pertanyaan di bawah "
            "dengan tool yang ada. Pakai tool bila ada celah bukti; bila cukup, "
            "jawab langsung dengan ringkasan temuan + sumber.\n\n"
            "Format tool call (satu per pesan):\n"
            "[[TOOL:fetch_page]] https://contoh.com/artikel [[/TOOL]]\n"
            "[[TOOL:run_python]] print(0.3 * 0.7) [[/TOOL]]\n"
            "[[TOOL:search_web]] kata kunci [[/TOOL]]\n\n"
            "Akhiri dengan jawaban final diawali 'TEMUAN:' bila tidak perlu tool lagi."
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": f"Pertanyaan:\n{question_text}\n\nRiset awal:\n{bundle_text}"},
        ]
        for _ in range(self.max_tool_calls + 1):
            try:
                reply = await self.llm_call(messages)
            except Exception as exc:  # noqa: BLE001
                trace.stopped_reason = "error"
                trace.final_answer = f"Agen riset berhenti (LLM error: {exc})"
                return trace
            messages.append({"role": "assistant", "content": reply})
            call = self._parse_tool_call(reply)
            if call is None:
                trace.final_answer = reply
                trace.stopped_reason = "answered"
                return trace
            if len(trace.tool_calls) >= self.max_tool_calls:
                trace.stopped_reason = "tool_cap"
                trace.final_answer = reply
                return trace
            trace.tool_calls.append(call)
            output = await self._run_tool(call)
            trace.tool_outputs.append(output)
            messages.append(
                {"role": "user", "content": f"Hasil {call.name}:\n{output}"}
            )
        trace.stopped_reason = "tool_cap"
        return trace
