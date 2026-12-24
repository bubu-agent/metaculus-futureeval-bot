"""Paket riset bot Metaculus FutureEval.

- providers   : sumber bukti (market publik gratis; AskNews/native/finansial
                butuh kunci dan di-skip bila tidak ada)
- orchestrator: fan-out paralel + rakit bundle riset
- agent       : bounded research loop (search/fetch/Python sandbox)
"""

from . import agent, orchestrator, providers  # noqa: F401
