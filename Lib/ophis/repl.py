# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Talk to a live process: run it, ask it what happened, approve its patches."""
from __future__ import annotations

import argparse
import importlib
from dataclasses import dataclass

from ophis.brains.base import Brain, ProposePatch
from ophis.substrate.mutation import PatchError, PatchStore
from ophis.substrate.sensing import Sensor
from ophis.supervisor import SuperviseReport, supervise

HELP = """commands:
  run              run the app under supervision (patches need your y/n)
  stats            call counts and recent exceptions
  why              the brain narrates the current runtime state
  ask <question>   ask the brain about the runtime state
  history          patch history
  rollback <id>    roll back a patch
  quit             leave"""


@dataclass
class ReplContext:
    module: object
    entry: str
    brain: Brain
    sensor: Sensor
    store: PatchStore
    last_report: SuperviseReport | None


def _confirm(action: ProposePatch) -> bool:
    print(f"\nproposed patch for {action.qualname} ({action.rationale}):\n{action.new_source}")
    return input("apply? [y/N] ").strip().lower() == "y"


def _context_text(ctx: ReplContext) -> str:
    text = ctx.sensor.context()
    if ctx.last_report and ctx.last_report.error:
        text += f"\nLast run error: {ctx.last_report.error}"
    return text


def dispatch(cmd: str, ctx: ReplContext, confirm=None) -> str:
    cmd = cmd.strip()
    if cmd == "run":
        ctx.sensor.start()
        try:
            ctx.last_report = supervise(
                getattr(ctx.module, ctx.entry), ctx.brain,
                app_root=ctx.module.__name__.split(".")[0],
                store=ctx.store, confirm=confirm,
            )
        finally:
            ctx.sensor.stop()
        r = ctx.last_report
        return (f"result={r.result!r} healed={r.healed} error={r.error}"
                f" patches={r.patch_ids}")
    if cmd == "stats":
        return ctx.sensor.context()
    if cmd == "why":
        return ctx.brain.narrate(_context_text(ctx))
    if cmd.startswith("ask "):
        return ctx.brain.narrate(f"{_context_text(ctx)}\n\nQuestion: {cmd[4:]}")
    if cmd == "history":
        lines = [f"  #{r.patch_id} {r.qualname} applied={r.applied}" for r in ctx.store.history()]
        return "patches:\n" + ("\n".join(lines) if lines else "  (none)")
    if cmd == "rollback" or cmd.startswith("rollback "):
        try:
            arg = cmd.split()[1]
            ctx.store.rollback(int(arg))
        except IndexError:
            return "usage: rollback <id>"
        except ValueError:
            return f"cannot rollback: {arg!r} is not a valid patch id"
        except PatchError as e:
            return f"cannot rollback: {e}"
        return f"rolled back patch {arg}"
    return HELP


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", help="import path of the app, e.g. lab.apps.pipeline")
    parser.add_argument("--entry", default="main")
    parser.add_argument("--brain", choices=["rule", "llm"], default="llm")
    parser.add_argument("--model", default=None)
    args = parser.parse_args()

    if args.brain == "rule":
        from ophis.brains.rule import RuleBrain

        brain: Brain = RuleBrain()
    else:
        from ophis.brains.llm import LLMBrain
        from ophis.brains.model import LocalModel, default_model_path

        print("Loading model into this process...")
        brain = LLMBrain(LocalModel(args.model or default_model_path()))

    ctx = ReplContext(
        module=importlib.import_module(args.module), entry=args.entry, brain=brain,
        sensor=Sensor(app_root=args.module.split(".")[0]), store=PatchStore(),
        last_report=None,
    )
    print(HELP)
    while True:
        try:
            cmd = input("ophis> ")
        except (EOFError, KeyboardInterrupt):
            break
        if cmd.strip() == "quit":
            break
        print(dispatch(cmd, ctx, confirm=_confirm))


if __name__ == "__main__":
    main()
