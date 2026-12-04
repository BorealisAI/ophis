Ophis 0.7.0, on Python 3.14.7
=============================

**A runtime harness for Python: a language model inside the interpreter, and
the tools around it.**

Ophis is a fork of CPython 3.14.7 whose runtime contains a small language
model, running inside the Python process.  Around the model it builds a
*runtime harness*: the arrangement that lets a model take part in a running
program, called by the interpreter itself at the point where the program needs
a value or an operation has just failed.  Everything else is Python 3.14.7.

The model it comes with is Gemma-4-12B, the only one Ophis has been tried
with.  It is a replaceable part: see `Using another model`_.

The harness comes with these tools:

* ``posit "<intent>" given <context>``, an expression that asks for a value
  described in words;
* live healing, which gives a failing operation the value it should have
  produced, so the program continues;
* smart errors, which explain an uncaught exception in plain language from the
  live frames;
* the workbench, where a failing program parks and a person or an agent
  outside it inspects it and releases it;
* sealing, a switch that stops every ``posit`` from asking the model.

`What-if engineering`_ · `Why inside the runtime`_ · `A posit`_ · `What else it does`_ · `Every tool and its switch`_ · `Using another model`_ · `Install`_ · `Licence`_


What-if engineering
-------------------

Ophis is an experiment.  The question is: *what if a language model were part of a language's runtime, as ordinary
as the garbage collector?*  The way to find out was to build it and look.

**Ophis makes no claim of being usable.**  It is here to be read and played
with, and for nothing that matters.  It makes no claim of correctness, reliability,
safety or speed.  The model is small, it is slow next to ordinary code, and it
is often wrong.  The check on the code it writes is not a sandbox.  Do not
attach Ophis to a real application, and do not run code you do not trust with
it.

The examples below are real: each one was run, and what it printed is quoted.
They were also chosen because they worked.  Close variants of them fail.  A
search over plain numbers, without a description of how each trial went, got
stuck on most runs.  A request to rewrite dates in a standard format failed
every time, because the model reached for a library that the check forbids.

What Ophis offers is a glimpse.  Small language models are getting better, and
they can be made more precise or specialised for one task.  As that happens,
uses like the ones below could mature into something usable.  They are not
there today, and nothing here says when or whether they will be.

Ophis is not endorsed by, or affiliated with, the Python Software Foundation.


Why inside the runtime
----------------------

A model can already help with a running program from outside it: an agent
reads the logs and the source, or drives a debugger.  Ophis asks what changes
when the model is on the inside, called by the interpreter itself at the point
where the program needs a value or an operation has just failed.

The **runtime harness** is the name used here for the arrangement that makes
that possible.  An agent harness surrounds a model with tools, so that the
model can act on the world.  A runtime harness surrounds a *running program*,
so that a model can take part in its execution.  It has four parts:

* two places where the interpreter calls out: the ``posit`` expression, where
  the program asks, and the resolve hook, where an operation has failed;
* sensors, which gather live state and turn it into text for the model;
* gates, which check what the model answers before the program sees it;
* the code that writes the prompts and runs the model.

Whoever answers is on the other side of the harness: the embedded model, or
an outside operator through the workbench.  The harness is the same for both.

The fair comparison is with the strongest setup outside the process, an agent
with the repository, the logs and a debugger it can drive.  Much is the same.
The model reads text in every setup, and a debugger also gives it the locals
of every frame on the stack, the source and the types of live objects.  What
differs is below.  The table is argued from how the mechanisms work; it is not
a measurement.

.. list-table::
   :header-rows: 1
   :widths: 34 16 25 25

   * -
     - Logs and source
     - An agent driving a debugger
     - Inside the runtime
   * - The operands of the operation that failed, including temporaries that
       no name holds
     - no
     - no: a debugger shows named variables, not the value stack
     - yes
   * - Put a value where the failed operation's result would go, and continue
       in the middle of the expression
     - no
     - no: a jump restarts a whole statement and repeats its side effects
     - yes, in any frame
   * - Know whether anything on the stack would catch the failure
     - no
     - partly, and only after the exception is raised
     - yes, before the model is asked
   * - Run code the model wrote against the live names
     - no
     - yes, but the result stays in the debugger
     - yes, and the result becomes the program's value
   * - Check the answer against the annotation, on the real value, before the
       program sees it
     - no
     - no
     - yes
   * - List every place the program asks the model, without running it, and
       switch them all off with one setting
     - no
     - no
     - yes
   * - Cost while nothing fails
     - none
     - a callback on lines or calls
     - one check, on the failing path only
   * - From "the runtime knows something" to "the model has it"
     - ship the logs, then call the model
     - the debug protocol, then call the model
     - a function call in the same process
   * - Where the program's data goes
     - out of the process, to wherever the model runs
     - out of the process, to wherever the model runs
     - nowhere: it stays in the process

**Why a small model, and a local one.**  A language feature cannot depend on a
service.  A ``posit`` in a loop, or a hook on every uncaught failure, has to
work with no network, at no price per call, and with no local variables (or
the secrets among them) sent anywhere.  The model's weights are one pinned
file with a checksum, so the model a program meets tomorrow is the one it met
today.  For all of that the model has to live beside the program on the same
machine, and so it has to be small: this one is a 7.1 GB file and wants 16 GB
of memory.

The price is capability.  A small model is far less able than the large ones
behind a service, and that is the main reason nothing here is usable today.
The asks the runtime makes are narrow, though: one value, of a known type,
from a little context.  That is the kind of task where a small model, made
more precise or specialised, has the best chance of becoming good enough.


A ``posit``
-----------

.. code-block:: python

   def train(learning_rate):
       """The experiment: train a model at this learning rate and say how it went."""
       if learning_rate > 0.03:
           return "loss went to infinity"
       if learning_rate < 0.002:
           return "loss was still falling slowly when training ended"
       return "converged"

   trials = [(1.0, train(1.0)), (0.00001, train(0.00001))]

   while trials[-1][1] != "converged" and len(trials) < 10:
       # The annotation is the contract: the answer must be a number.
       rate: float = posit "the next learning rate to try, given how the earlier trials went" given trials
       trials.append((rate, train(rate)))

   for rate, outcome in trials:
       print(rate, outcome)

The ``posit`` picks the next point to try in a search, from the trials so far
and how each one went, described in words.  It sees only ``trials``, not the
experiment.  On three runs out of four it printed::

   1.0 loss went to infinity
   1e-05 loss was still falling slowly when training ended
   0.001 loss was still falling slowly when training ended
   0.01 converged

and on the fourth it took one more trial (``0.0005``, then ``0.002``).  An
answer that does not fit the annotation is rejected and the ``posit`` raises
an exception; there is no fallback value.


What else it does
-----------------

**Live healing.**  With ``-X ophis_live_heal``, an operation that fails and
would end the program is given to the model, which can supply the value the
operation should have produced.  The source is not changed.

.. code-block:: python

   capitals = {"France": "Paris", "Japan": "Tokyo", "Kenya": "Nairobi"}

   for country in ["Japan", "Italy"]:
       print(country, "->", capitals[country])    # "Italy" is not in the table

Python stops with ``KeyError: 'Italy'``.  Run as ``ophis -X ophis_live_heal
app.py``, it printed ``Japan -> Tokyo`` and ``Italy -> Rome``.

**Smart errors.**  With ``-X ophis_smart_errors``, an uncaught exception is
printed as usual and then explained in plain language.  The model reads the
live frames of the traceback (the local variables, the call stack and the
source) to do it.

.. code-block:: python

   def average(scores):
       return sum(scores) / len(scores)

   results = {"ada": [9, 7, 10], "grace": []}
   for name, scores in results.items():
       print(name, average(scores))

Run as ``ophis -X ophis_smart_errors app.py``, the ``ZeroDivisionError``
traceback was followed by::

   --- ophis smart-error ---
   The crash occurred because the program attempted to calculate an average
   from an empty list.

   Specifically, in the `average` function, the code performs the operation
   `sum(scores) / len(scores)`. Because the list `scores` is empty (`[]`), its
   length is `0`, leading to a `ZeroDivisionError`.

**The workbench.**  With ``-X ophis_workbench``, a failing operation that
nothing would catch does not end the program.  The program *parks*: it
connects to an operator outside it, a person or an agent, who can read the
live frames, evaluate expressions in them, replace functions, and release the
program with a value for the operation that failed.  No model is involved.

.. code-block:: python

   # app.py
   prices = {"apple": 3, "pear": 2}

   def total(basket):
       amount = 0
       for item in basket:
           amount += prices[item]        # "kiwi" has no price
       return amount

   print(total(["apple", "kiwi", "pear"]))

The operator's side is a separate program that listens on a Unix socket.  Ophis
does not ship one; this is a whole one:

.. code-block:: python

   # tool.py
   import json, os, socket

   os.makedirs(".ophis", mode=0o700, exist_ok=True)
   server = socket.socket(socket.AF_UNIX)
   server.bind(".ophis/workbench.sock")
   os.chmod(".ophis/workbench.sock", 0o600)
   server.listen()
   conn, _ = server.accept()                 # the program connects when it parks
   channel = conn.makefile("rw")

   def ask(op, **args):
       channel.write(json.dumps({"id": 1, "op": op, "args": args}) + "\n")
       channel.flush()
       return json.loads(channel.readline())["result"]

   hello = json.loads(channel.readline())
   print("parked:", hello["kind"], "in", hello["qualname"], "line", hello["line"])
   print("item is", ask("evaluate", frame_index=0, expr="item")["value"])
   print("amount is", ask("evaluate", frame_index=0, expr="amount")["value"])
   ask("finish", action="resolve", value="4")    # a kiwi costs 4; carry on
   os.unlink(".ophis/workbench.sock")

Start ``ophis tool.py`` in one terminal and ``ophis -X ophis_workbench
app.py`` in another, in the same directory.  The tool printed::

   parked: failure in total line 6
   item is 'kiwi'
   amount is 3

and the program, released with ``4`` for the missing price, printed ``9``.
With no tool listening, the program stops with ``KeyError: 'kiwi'`` as Python
does.

**Sealing.**  With ``OPHIS_SEALED=1`` no ``posit`` asks the model, for running
where that must not happen.  It is described in ``Doc/using/ophis.rst``.

What the model prints differs from run to run.  The outputs above are what one
machine printed.


Every tool and its switch
-------------------------

Each tool is off until it is asked for, except ``posit``, which is part of the
language.  A ``-X`` option goes on the command line, as in
``ophis -X ophis_live_heal app.py``; a variable goes in the environment.  The
last column names the section of ``Doc/library/ophis.rst`` that describes the
tool in full.

.. list-table::
   :header-rows: 1
   :widths: 18 34 30 18

   * - Tool
     - What it does
     - How to turn it on
     - Reference
   * - ``posit``
     - asks for a value described in words, checked against the annotation
     - nothing to turn on: write ``posit "<intent>" given <context>``
     - Resolving a ``posit`` expression
   * - Live healing
     - gives a failing operation the value it should have produced, so the
       program continues
     - ``-X ophis_live_heal`` or ``OPHIS_LIVE_HEAL=1``
     - Live healing
   * - Smart errors
     - explains an uncaught exception in plain language
     - ``-X ophis_smart_errors`` or ``OPHIS_SMART_ERRORS=1``
     - Smart errors
   * - Persisting a fix
     - writes a fix that was checked back to the source file, keeping a backup;
       ``ophis -m ophis.heal.review`` lists, shows and reverts them
     - ``-X ophis_persist`` or ``OPHIS_PERSIST=1``
     - Persisting a heal
   * - The workbench
     - parks a failing program so that a person or an agent outside it can
       inspect it and release it
     - ``-X ophis_workbench``, ``OPHIS_WORKBENCH=1`` or
       ``ophis -m ophis.workbench run app.py``;
       ``-X ophis_disable_workbench`` rules it out
     - The workbench
   * - Sealing
     - stops every ``posit`` from asking the model
     - ``OPHIS_SEALED=1``
     - Sealing
   * - Replay
     - answers each ``posit`` from a recorded answer, without the model
     - in code, with ``ProvenanceLog(replay=True)``
     - Provenance and replay
   * - Your own brain
     - puts your code in place of the model for ``posit``
     - ``OPHIS_BRAIN=module:callable``
     - The default brain and ``OPHIS_BRAIN``
   * - Another model
     - loads another model file, or uses a model object of yours
     - ``OPHIS_MODEL=PATH`` or ``ophis.runtime.use_model``
     - Models
   * - The supervised session
     - runs an application under supervision, interactively
     - ``ophis -m ophis.repl MODULE``
     - Command lines
   * - Health check
     - reports on the installation without loading the model
     - ``ophis -m ophis.doctor``
     - Command lines
   * - Model set-up
     - downloads and checks the model weights, once per installation
     - ``ophis -m ophis.setup``
     - Command lines


Using another model
-------------------

Ophis comes with Gemma-4-12B and has been tried with nothing else.  The model
is a replaceable part all the same, in two ways.

**Another model file.**  ``OPHIS_MODEL``, or ``-X ophis_model=PATH``, names a
file in GGUF format to load in place of the default.  The prompts stay in
Gemma's format, so this suits another Gemma file, a smaller one for example.

**Another model altogether.**  ``ophis.runtime.use_model`` sets the model that
the whole runtime uses.  For ``posit``, the object needs one method, ``chat``:
it takes a chat transcript and returns text that holds one fenced block of
Python.  The model below is a stand-in that always gives the same answer; a
real one would call your model there.

.. code-block:: python

   import ophis.runtime


   class MyModel:
       name = "my-model"

       def chat(self, messages, max_tokens=1024, temperature=0.4):
           # `messages` is a list of {"role": ..., "content": ...}.
           return "```python\nlen(words)\n```"


   ophis.runtime.use_model(MyModel())

   words = ["a", "b", "c"]
   count: int = posit "how many words there are" given words
   print(count)

This prints ``3``, and Gemma is never loaded.  Live healing and smart errors
ask more of the object: a ``step`` method that can answer with a call to a
tool.  ``Lib/ophis/harness/model.py`` shows what it takes and returns.  The
answers are still checked by the same gates whichever model gives them.


Install
-------

Ophis is built from source on your machine.  It needs a Mac with Apple
silicon, 12 GB of free disk and, to run the model, 16 GB of memory; nothing
else has been tested.  One command builds it and puts it, with its model, in
``~/.ophis``.  It never uses ``sudo`` and never asks a question::

   curl -fsSL https://raw.githubusercontent.com/Areontar/ophis/ophis-0.7.0/Tools/ophis/bootstrap.sh | sh

From a checkout, ``Tools/ophis/install.sh`` does the same.  To remove it,
run ``~/.ophis/bin/ophis-uninstall --yes``.

``Tools/ophis/INSTALL.md`` is the install step by step, written so that a
coding agent can follow it too.  ``Doc/using/ophis.rst`` covers configuring,
using Ophis with uv, checking an installation and removing it.


Where things are
----------------

``Doc/using/ophis.rst``
   What is supported, installing, the model, configuration and deployment.

``Doc/library/ophis.rst``
   The ``ophis`` package: ``posit``, healing, the workbench.

``Lib/ophis`` and ``Lib/test/test_ophis``
   The package and its tests (``./python.exe -m test test_ophis``).

``Tools/ophis``
   The build, install and uninstall scripts, and ``INSTALL.md``, the install
   step by step.


Changes from CPython
--------------------

* The ``posit`` expression, a soft keyword, in the grammar and the parser.
* A hook in the evaluation loop that is called when certain operations fail
  and that can supply the value the operation should have produced.
* Start-up options and two build options that control these.
* A version identity that names Ophis: ``python -V`` prints
  ``Python 3.14.7 (Ophis 0.7.0)``.
* An extension module that runs a language model inside the process, and the
  standard-library package ``ophis`` that uses it.
* Documentation and install tooling.

The file ``NOTICE`` has the full summary.  The branch ``v3.14.7-ophis`` starts
at CPython's tag ``v3.14.7``, so ``git diff v3.14.7`` shows every change.


Licence
-------

Copyright (c) 2026-present, Royal Bank of Canada.

Ophis is free software under the GNU Lesser General Public License, version 3
only (``LGPL-3.0-only``).  The text is in ``LICENSE``, with the GNU General
Public License it builds on in ``LICENSE.GPL``.  It comes with no
warranty.

Python, on which Ophis is built, is copyright the Python Software Foundation
and is used under the Python Software Foundation License Version 2.  That
licence and Python's copyright notices are kept whole in ``LICENSE-PYTHON``
and go on applying to the parts that come from Python.  ``NOTICE`` says which
terms cover what.

A program written in Ophis, or one that imports the ``ophis`` package, is not
by that fact covered by Ophis's licence.

The model's weights are not part of this repository.  The installer downloads
Gemma from where Google publishes it, under Google's own terms.
