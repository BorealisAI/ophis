Ophis 0.7.0, on Python 3.14.7
=============================

**A working prototype of a Python runtime with a local language model built
in, and the runtime harness that connects them.**

Ophis explores a question: *what if a language model were part of a
language's runtime, as ordinary as the garbage collector?*  Ordinary in the
sense of always being there.  A garbage collector does not change what a
program means; a model that supplies a value does.

The question rests on a bet: small language models that run locally will
become more capable, more specialised and easier to tailor to one program.  If
they do, asking one for a value could become an ordinary capability of a
runtime.  Ophis builds the machinery now, so that the question can be explored
with something that runs.

Ophis is a fork of CPython 3.14.7 that implements the idea end to end:
grammar, interpreter hooks, an inference engine linked into the process, the
checks on its answers, and tests.  A small model runs inside the Python
process, and around it sits a **runtime harness**: the arrangement that lets a
model take part in a running program, called by the interpreter itself at the
point where the program needs a value or an operation has just failed (see
`The runtime harness`_).  Everything else is Python 3.14.7.

**The mechanisms work today, and they can be tested without a model.**  Ophis
can ask for a value in words and check the answer against an annotation,
continue in the middle of an expression past a failed operation with a value
the model proposes, and explain an exception from the live state of the
program.

**How useful that is depends on three things: the model, the context it is
given, and the runtime's own rules for checking and recovery.**  None of the
three guarantees a correct result today.  The model supplied, Gemma-4-12B, is
small and often wrong, and it is a replaceable part (see `Using another
model`_).  The rules have gaps of their own, which this README names where
they apply.

**Ophis makes no claim of being usable for real work.**  It is a research
prototype, for runtime researchers and curious Python developers to explore in
small programs that can be thrown away.  It makes no claim of correctness,
reliability, safety or speed.  Do not attach it to a real application, and do
not run code you do not trust with it: the check on the code the model writes
is not a sandbox.

The runtime harness comes with these tools:

* ``posit "<intent>" given <context>``, an expression that asks for a value
  described in words;
* live healing, which continues past a failing operation with a value the
  model proposes;
* smart errors, which explain an uncaught exception in plain language from the
  live frames;
* the workbench, a debugging tool: a failing program parks, and a person or an
  agent outside it inspects it and releases it;
* sealing, a switch that stops every ``posit`` from asking the model.

`What-if engineering`_ · `A posit`_ · `What else it does`_ · `The runtime harness`_ · `Why inside the runtime`_ · `Every tool and its switch`_ · `Using another model`_ · `Install`_ · `Licence`_


What-if engineering
-------------------

The way to answer a what-if question about a runtime is to build the runtime
and look.  This is what was found so far, said plainly.

The examples below are real: each one was run, and what it printed is quoted.
They were also chosen because they worked.  Close variants of them fail.  A
search over plain numbers, without a description of how each trial went, got
stuck on most runs.  A request to rewrite dates in a standard format failed
every time: the model reached for a library, and the check on its code forbids
imports.  That failure belongs to the whole arrangement, the model, the prompt
and the check together, and not to the model alone.

**The examples demonstrate where a local model can take part in execution.
They do not establish when its answers should be trusted.**

* ``posit`` shows that a request in words can produce a checked value at run
  time.  It does not show that the value is correct.
* Live healing shows that execution can continue with a proposed value.  It
  does not show that continuing was the right thing to do.
* Smart errors show an explanation drawn from the live state of the program.
  They do not show that the diagnosis is reliable.
* The workbench is a debugging tool for inspecting and steering all of the
  above.  No model is involved in it.

What remains unproven:

* whether a checked answer is a correct one.  The annotation checks the type
  of a value, not its sense;
* whether ``posit`` earns its place as syntax, when a library call could do
  part of what it does;
* whether another model, or one trained for a single task, does better.  One
  model has been tried;
* what a better model would not fix by itself.  The state of a program does
  not always say whether a missing value should be guessed, refused or fetched
  from somewhere else, and continuing after a failure does not undo what the
  program did before it.

* which of the runtime's own rules are right: how it decides that nothing
  will catch a failure, what a replayed answer is matched against, and how
  much of an annotation it should check.  A better model settles none of
  these.

The tests use stand-in models, so they exercise the mechanisms without
depending on what a model answers.  The tests that need the real model are
off unless asked for.  The examples with the real model are chosen runs that
succeeded, and show nothing about reliability.

Nothing here says when, or whether, the bet pays off.

Ophis is not endorsed by, or affiliated with, the Python Software Foundation.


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
       # The annotation is the contract.  It checks the type of the answer (an
       # int passes as a float), not whether the rate is a good one.
       rate: float = posit "the next learning rate to try, given how the earlier trials went" given trials
       trials.append((rate, train(rate)))

   for rate, outcome in trials:
       print(rate, outcome)

The ``posit`` picks the next point to try in a search, from the trials so far
and how each one went, described in words.  It sees only ``trials``, not the
experiment.  That describes the prompt.  The code the model writes can use
other names that are in scope: ``given`` is not a limit on what it can reach.
On three runs out of four it printed::

   1.0 loss went to infinity
   1e-05 loss was still falling slowly when training ended
   0.001 loss was still falling slowly when training ended
   0.01 converged

and on the fourth it took one more trial (``0.0005``, then ``0.002``).  The
experiment is a toy, and four runs show how the mechanism behaves, not how
good the search is.

**A rejected answer.**  An answer that does not fit the annotation is
rejected, and the model is asked again.  After three attempts the ``posit``
raises an exception; there is no fallback value.  With a stand-in model that
always answers ``"about three"`` where ``count: int`` wants a number (see
`Using another model`_), the program ended with::

   ophis.substrate.volition.VolitionError: posit 'how many words there are'
   at <module> unresolved after 3 attempt(s): value 'about three' failed
   contract for posit 'how many words there are'

The check covers common types, containers, unions and literals.  It is not
the whole of Python's typing: the arguments of a ``Callable``, for one, are
not checked.  ``float`` accepts an ``int``, but ``True`` is never accepted as
a number.  An annotation that cannot be checked at all, such as one written
as a string, is an error at the ``posit``, raised before the model is asked.
``Doc/library/ophis.rst`` has the exact rules.

**Why syntax, and not a function.**  Much of this could be a library call.
What the syntax adds is that each ``posit`` is a place in the source that a
tool can find without running the program, and that the annotation of the
assignment is the contract, with no second declaration.  Those places are what
sealing switches off and what replay answers from a record.  A library could
offer part of this with a decorator or a naming rule.  Whether syntax is worth
what it costs is one of the open questions.


What else it does
-----------------

**Live healing.**  With ``-X ophis_live_heal``, a failure that Ophis judges
nothing will catch is given to the model, which can propose a value to stand
in for the result of the operation.  Execution continues with it, from the
middle of the expression, and what ran earlier in the expression is not run
again.  The source is not changed.

Only selected failures can be continued: an undefined name, a missing
attribute, a failing subscript, and a ``TypeError`` from an operator or from a
call of a built-in.  It depends on the exception as well as the operation:
``1 + "a"`` can be continued, ``1 / 0`` cannot.  ``Doc/library/ophis.rst`` has
the list.

.. code-block:: python

   capitals = {"France": "Paris", "Japan": "Tokyo", "Kenya": "Nairobi"}

   for country in ["Japan", "Italy"]:
       print(country, "->", capitals[country])    # "Italy" is not in the table

Python stops with ``KeyError: 'Italy'``.  Run as ``ophis -X ophis_live_heal
app.py``, it printed ``Japan -> Tokyo`` and ``Italy -> Rome``.

Rome is what the model proposed, and here it is what most people would say.
Nothing checked that it is what this program meant: the table might have been
a deliberate list of three countries.  The example shows the continuation, not
a repair.  Whatever the program did before the failure is not undone.

The judgement that nothing will catch a failure is a rule of thumb with a
known gap.  It sees that a ``try`` has an ``except`` clause, a bare
``except:`` included, but it does not compare exception types.  A ``KeyError``
inside a ``try`` whose only handler is ``except ValueError:`` is therefore
left alone, although nothing will catch it.  The rule errs on the side of not
healing.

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

This failure is an easy one to explain.  The example shows where the
explanation comes from, not how good it would be on a hard one.

**The workbench.**  With ``-X ophis_workbench``, a failure that Ophis judges
nothing will catch (by the same rule of thumb) does not end the program.  The program *parks*: it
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

The operator's side is a separate program that listens on a Unix socket.
Ophis does not ship one; ``Tools/ophis/README.md`` has a whole one, about
twenty lines long.  With that tool running in one terminal and ``ophis -X
ophis_workbench app.py`` in another, in the same directory, the tool printed::

   parked: failure in total line 6
   item is 'kiwi'
   amount is 3

The operator then released the program with ``4``, the price of a kiwi, and
the program printed ``9``.  The value came from the operator, who looked it
up; nothing guessed it.  With no tool listening, the program stops with
``KeyError: 'kiwi'`` as Python does.

**Sealing.**  With ``OPHIS_SEALED=1`` no ``posit`` asks the model, for running
where that must not happen.  It limits when a program may take a new decision
from a model; it does not make the rest fit for real work.  It is described in
``Doc/using/ophis.rst``.

**Replay.**  A program can record the answers its ``posit`` expressions got and
run again from the record, without the model.  Replay returns the recorded
answers in order, matched by the enclosing function and the words of the
intent.  It does not check that the context is the same as when the answer was
recorded, and it does not check the answer against the annotation again.

What the model prints differs from run to run.  The outputs above are what one
machine printed.


The runtime harness
-------------------

**Runtime harness** is the name used here for the arrangement that connects a
model to a running program.  An agent harness surrounds a model with tools, so
that the model can act on the world.  A runtime harness surrounds a *running
program*, so that a model can take part in its execution.  It has four parts:

* two places where the interpreter calls out: the ``posit`` expression, where
  the program asks, and the resolve hook, where an operation has failed;
* sensors, which gather live state and turn it into text for the model;
* gates, which check what the model answers before the program sees it;
* the code that writes the prompts and runs the model.

Whoever answers is on the other side of the harness: the embedded model, or
an outside operator through the workbench.  The harness is the same for both.
Every tool in this README is the harness put to one use.


Why inside the runtime
----------------------

A model can already help with a running program from outside it: an agent
reads the logs and the source, or drives a debugger.  Ophis asks what changes
when the model is on the inside.  It makes three separate choices to find out,
and each can be accepted or refused without the others.

**1. The interpreter calls out.**  The runtime harness starts from two points
where the interpreter itself calls out, and the table says what those two
points provide.  It compares them with
two setups that leave the interpreter unchanged: reading the logs and the
source, and driving a debugger built on CPython's standard tracing interface,
as ``pdb`` is.  It is argued from how the mechanisms work; it is not a
measurement.

.. list-table::
   :header-rows: 1
   :widths: 34 16 25 25

   * -
     - Logs and source
     - A debugger on unchanged CPython
     - The Ophis hooks
   * - The operands of the operation that failed, including temporaries that
       no name holds
     - no
     - no: it shows named variables, not the value stack
     - yes
   * - Put a value where the failed operation's result would go, and continue
       in the middle of the expression
     - no
     - no: a jump restarts a whole statement and repeats its side effects
     - yes, at the failures the hook covers
   * - Look for a handler on the stack before attempting recovery
     - no
     - partly, and only after the exception is raised
     - yes, before anyone is asked, by a rule of thumb with a known gap (see
       live healing above)
   * - Run code against the live names
     - no
     - yes, but the result stays in the debugger
     - yes, and the result becomes the program's value
   * - Cost of the failure hook while nothing fails
     - none
     - a callback on lines or calls
     - one check, on the failing path only

These come from the hooks and not from the model.  The workbench hands the
same things to an operator outside the process, with no model at all.

Continuing a failed operation with a supplied value is not a new idea.  Common
Lisp's condition system lets a handler resume at the point of failure through
a restart such as ``use-value``, and Smalltalk has resumable exceptions.  What
Ophis tries is who supplies the value.

**2. The model is local.**  This experiment requires that a ``posit`` in a
loop, or a hook on every uncaught failure, work with no network, at no price
per call, and with no local variables (or the secrets among them) sent
anywhere.  That is a requirement of the experiment and not a law: a runtime
could make the same calls to a service.  The model's weights are one pinned
file with a checksum, so the model a program meets tomorrow is the one it met
today.  That fixes the model and not its answers, which still differ from run
to run; replay is the tool for that.  A model that lives beside the program
has to be small: this one is a 7.1 GB file and wants 16 GB of memory.

**3. The model is in the same process.**  With the model in the process, what
the runtime knows reaches the model through a function call, and the program's
data never leaves the process.  A model in another process on the same machine
would keep the data on the machine too, with a protocol between the two.  In
the process is the arrangement tried here; whether it is the best one is open.

**The price is capability.**  A small model is far less able than the large
ones behind a service, and that limits how useful anything here is today.  The
asks the runtime makes are small in form: one value, of a known type, from a
little context.  Small in form is not the same as easy.  A single number can
take real knowledge to get right, and a wrong value can have the right type.
The bet is that models made more precise, or specialised for asks of this
kind, become good enough for some of them.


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
     - continues past a failing operation with a value the model proposes
     - ``-X ophis_live_heal`` or ``OPHIS_LIVE_HEAL=1``
     - Live healing
   * - Smart errors
     - explains an uncaught exception in plain language
     - ``-X ophis_smart_errors`` or ``OPHIS_SMART_ERRORS=1``
     - Smart errors
   * - Persisting a fix
     - with live healing, logs a proposed rewrite of the failing function for
       review and leaves the source alone; ``ophis -m ophis.heal.review``
       shows the proposals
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

This prints ``3``, and Gemma is never loaded.  ``posit`` and live healing need
only ``chat``.  Smart errors ask more of the object: a ``step`` method that
can answer with a call to a tool.  ``Lib/ophis/harness/model.py`` shows what
it takes and returns.  The
answers are still checked by the same gates whichever model gives them.


Install
-------

Ophis is built from source on your machine.  It needs a Mac with Apple
silicon, 12 GB of free disk and, to run the model, 16 GB of memory; nothing
else has been tested.  One command builds it and puts it, with its model, in
``~/.ophis``.  It never uses ``sudo`` and never asks a question::

   curl -fsSL https://raw.githubusercontent.com/OWNER/ophis/ophis-0.7.0/Tools/ophis/bootstrap.sh | sh

From a checkout, ``Tools/ophis/install.sh`` does the same.  To remove it,
run ``~/.ophis/bin/ophis-uninstall --yes``.

To look around without the 7 GB model, add ``-s -- --no-model`` after ``sh``.
The workbench works without the model, and so does a model of your own.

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
  and that can supply a value to stand in for the operation's result.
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
them from the Hugging Face repository unsloth/gemma-4-12b-it-GGUF, which is
Unsloth's conversion to GGUF of Google's google/gemma-4-12B-it.  Both state
the Apache License, Version 2.0.  The engine that runs the model, llama.cpp,
is compiled in when Ophis is built and is under the MIT licence;
``LICENSE-THIRD-PARTY`` has its notices.
