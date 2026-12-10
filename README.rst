Ophis 0.7.0, on Python 3.14.7
=============================

**A working prototype of a Python runtime with a local language model built
in, and the runtime harness that connects them.**

Ophis explores a question: *what if a language model were part of a
language's runtime?*  Not a service the program calls over a network, and not
an assistant beside the editor: a part of the runtime, available to every
process, that the program and the interpreter can both turn to.

A program asks the model with a ``posit``:

.. code-block:: python

   shelves = {"physics": [], "chemistry": [], "biology": []}

   for title in titles:
       field: Literal["physics", "chemistry", "biology"] = posit "the field this paper belongs to" given title
       shelves[field].append(title)

A title can be any text.  The answer has to be one of three values written in
the program, and the next line uses it as an ordinary key.  Given three titles,
one from each field, it put each on its shelf (`A posit`_ has the whole
program).

Ophis treats that as a new primitive, which it calls **volition**: a point
where a program states what it wants, the intent, and a check the answer must
pass, the contract, and leaves the how to the runtime.  The word is about what
the program asks for, not about the model.  A program is still mostly
*prescribed* code, where the programmer decides how.  Volition is for the
parts a programmer has left open, and even there the types, the structure and
the contracts stay written down.

Ophis is what-if engineering, and a work in progress.  It is a fork of CPython
3.14.7 with a small language model running inside the Python process.  Around
the model sits a **runtime harness**: the arrangement that lets a model take
part in a running program, called by the interpreter itself at the point where
the program needs a value or an operation has just failed (see `The runtime
harness`_).  The mechanics work today, end to end, and they are tested without
a model.  That shows a runtime of this kind can be built.

Whether it is useful rests on a bet: that small language models that run
locally will become more capable, more specialised and easier to tailor to one
program.  The model supplied today, Gemma-4-12B, is small and often wrong, and
it is a replaceable part (see `Doc/ophis/models.md`_).

**Ophis makes no claim of being usable for real work.**  It is a research
prototype, to explore in small programs that can be thrown away.  A ``posit``
runs code that the model wrote, and the check on that code is not a sandbox,
so do not run Ophis on anything you cannot afford to lose.

The runtime harness comes with four tools, ``posit``, live healing, smart
errors and sealing, and a debugging workbench.  `The tools`_ shows each one
with a whole program and what it printed.

.. contents:: In this README
   :depth: 2
   :backlinks: none


What-if engineering
-------------------

The way to answer a what-if question about a runtime is to build the runtime
and look.

The examples below are real: each one was run, and what it printed is quoted.
They were also chosen because they worked.  Close variants of them fail, and
those failures are part of what was found.

**The examples demonstrate where a local model can take part in execution.
They do not establish when its answers should be trusted.**

**What building it showed**

About the mechanics, which the tests cover without a model:

* The mechanics can be built: the syntax, the interpreter hooks, a model in
  the process and the checks on its answers.  The tests use stand-in models,
  so they exercise the mechanics without depending on what a model answers;
  the tests that need the real model are off unless asked for.
* Several of the hard questions belong to the runtime, not to the model: how
  it decides that nothing will catch a failure, how much of an annotation it
  checks, and what a replayed answer is matched against.  A better model
  settles none of these.

Observed with the model supplied, in small trials on the programs of this
README and a few like them.  These are counts of runs, not measurements:

* Usefulness depends on three things, not one: the model, the context it is
  given, and the runtime's own rules for checking and recovery.
* In the toy search of this README, feedback in words improved what was
  observed.  A search over plain numbers, without a description of how each
  trial went, got stuck on most runs.  With each outcome described in words,
  it converged on six runs out of eight.
* What the model is shown changed the outcome.  Asked for a function that
  returns a record, and told only the name of the record's class, the model
  guessed the names of the fields on every run.  Shown one example of the
  record, it was right on every run.  A contract that names a class now also
  tells the model how the class is built, and with that alone it was right on
  four runs out of four.
* A refused answer has to be explained.  At first a refused answer was
  followed by the same question, and the model could repeat its mistake three
  times.  The next attempt is now told the code that was refused and why.
  Over ten test programs run four times each, that took the runs with the
  right result from 24 of 40 to 27.  One more program went from an error on
  all four runs to two right results out of three.  No program did worse.  It
  does nothing for a wrong answer that the contract accepts.
* Continuing past a failure did best where the value was in the program's own
  data: a reading that arrived as text was added correctly on three runs out
  of three.
* The check on the code the model writes shapes what works.  A request to
  rewrite dates in a standard format failed every time: the model reached for
  a library, and the check forbids imports.  That failure belongs to the
  whole arrangement, the model, the prompt and the check together.

**What is still open**

* which contracts give useful assurance for which tasks.  Passing a contract
  does not make an answer correct: the examples show one that passes and is
  wrong;
* whether ``posit`` earns its place as syntax, when a library call could do
  part of what it does;
* whether another model, or one trained for a single task, does better.  One
  model has been tried;
* what a better model would not fix.  The state of a program does not always
  say whether a missing value should be supplied, refused or fetched from
  somewhere else, and continuing after a failure does not undo what the
  program did before it;
* whether leaving the open-ended parts of a program to the runtime holds up
  beyond toy cases.

**What comes next**

The bet can be tested.  If the work continues, the next step is a small, fixed
set of tasks, run on several models, recording how often the answer was right,
wrong or refused, and what it cost in time and memory.  A newer or more
specialised model doing better on the same set would count for the bet, and
better models not moving the result would count against it.  A plain library
call doing as well on the same tasks would count against something else: the
syntax and the place in the interpreter.  This has not been done yet.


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

Ophis puts the model inside the runtime through three separate choices, and
each can be accepted or refused without the others:

1. **The interpreter calls out.**  The hooks hand over what a debugger built
   on CPython's standard tracing interface does not: the operands of the
   failed operation, and the means to continue in the middle of an expression
   with a supplied value.
2. **The model is local.**  With the model supplied, asking it needs no
   network and has no price per call, and Ophis sends none of the program's
   values off the machine.
3. **The model is in the same process.**  What the runtime knows reaches the
   model through a function call.

Capability is the first price: a model small enough to live beside a program
is far less able than the large ones behind a service.  The others are
memory (this model wants 16 GB), time on every ask, and an inference engine
linked into the interpreter.  `Doc/ophis/design.md`_ argues each choice,
compares the hooks with logs and with a debugger, and names the prior work in
Common Lisp and Smalltalk.


The tools
---------

Each tool is the runtime harness put to one use.  The table gives one example
of each.  The sections after it take the tools one at a time, each with a
whole program and what it printed.  The workbench comes last: it is a
debugging tool, there to inspect and steer what the others do.

.. list-table::
   :header-rows: 1
   :widths: 14 40 46

   * - Tool
     - What it does
     - In one example
   * - ``posit``
     - An expression that asks the model for a value.  The program says in
       words what it wants and which values to show the model.  The model
       answers with Python code, which Ophis checks and runs.  The annotation
       says what type the result must have.
     - ``field: Literal["physics", "chemistry", "biology"] = posit "the field this paper belongs to" given title``
       put each of three papers on the right shelf.
   * - Live healing
     - When an operation fails and nothing will catch the failure, the model
       proposes a value to use in its place, and the program continues.
     - ``read("north") + read("south")`` fails, because one sensor reports
       text.  The model proposed ``25.6``, and neither sensor was read twice.
   * - Smart errors
     - After an uncaught exception, the model explains it in plain language,
       from the live values of the program.
     - After a ``ZeroDivisionError``: "The crash occurred because the program
       attempted to calculate an average from an empty list."
   * - Sealing
     - A switch that stops every ``posit`` from asking the model.
     - With ``OPHIS_SEALED=1``, the ``posit`` of the first row raises
       ``SealedVolitionError`` and the model is not asked.
   * - The workbench
     - A debugging tool, with no model.  A failing program waits instead of
       ending, and a person or an agent outside it inspects it and lets it
       continue.
     - ``prices["kiwi"]`` fails.  The program waits, a person reads its
       variables and answers ``4``, and the program prints its total, ``9``.


A ``posit``
~~~~~~~~~~~

A ``posit`` is an expression that asks the model for a value.  This is the
whole program behind the example at the top:

.. code-block:: python

   from typing import Literal

   titles = [
       "Catalytic hydrogenation of alkenes on palladium surfaces",
       "Gene expression in zebrafish embryos during early development",
       "A measurement of the mass of the top quark",
   ]
   shelves = {"physics": [], "chemistry": [], "biology": []}

   for title in titles:
       field: Literal["physics", "chemistry", "biology"] = posit "the field this paper belongs to" given title
       shelves[field].append(title)

   for name, papers in shelves.items():
       print(name, papers)

The line with the ``posit`` has three parts:

* the **intent**, ``"the field this paper belongs to"``: a string that says in
  words what value is wanted;
* the **context**, ``given title``: the values to show the model.  It can be
  several values separated by commas, or left out;
* the **type check**, ``Literal["physics", "chemistry", "biology"]``: the
  annotation of the assignment.  Ophis checks the answer against it at run
  time; here it must be one of the three words.  The annotation is called the
  *contract* from here on.

When the line runs, Ophis gives the model the intent and the context.  The
model answers with a short piece of Python that computes the value.  Ophis
checks that code, runs it, and checks the result against the contract.  The
result becomes the value of the expression, as if the program had computed it
itself.  On five runs out of five this printed::

   physics ['A measurement of the mass of the top quark']
   chemistry ['Catalytic hydrogenation of alkenes on palladium surfaces']
   biology ['Gene expression in zebrafish embryos during early development']

The contract and the code fit together.  The three answers the contract allows
are the three keys of ``shelves``, so the lookup on the next line cannot fail.

In the code this request is called a *volition*, which is why the errors a
``posit`` raises have names such as ``VolitionError``.

**A rejected answer, and a wrong one that passes.**  An answer that does not
fit the contract is rejected.  The model is asked again, and told the code
that was refused and why.  After three attempts the ``posit`` raises an
exception; there is no fallback value.  With a stand-in model that always
answers ``"about three"`` where ``count: int`` wants a number (see
`Doc/ophis/models.md`_), the program ended with::

   ophis.substrate.volition.VolitionError: posit 'how many words there are'
   at <module> unresolved after 3 attempt(s): value 'about three' failed
   contract for posit 'how many words there are'

With a stand-in that always answers ``2``, the same program, which has three
words, printed ``2``: a wrong answer of the right type passes.  A contract can
be narrower than a type.  The annotation may be a function of your own that
says yes or no to the answer, as in ``count: at_least_zero = posit ...``,
which rejected an answer of ``-2``.  That narrows what is accepted; it does
not make an accepted answer right.

The check covers common types, containers, unions and literals.  It is not
the whole of Python's typing: the arguments of a ``Callable``, for one, are
not checked.  ``float`` accepts an ``int``, but ``True`` is never accepted as
a number.  An annotation that cannot be checked at all, such as one written
as a string, is an error at the ``posit``, raised before the model is asked.
``Doc/library/ophis.rst`` has the exact rules.

**A posit that returns a function.**  The value asked for can be a function,
and this is where the idea does the most work.  Three instruments report the
same kind of measurement in three shapes.  The program below says what a
reading is and what makes one acceptable.  It has no code for any instrument:

.. code-block:: python

   from dataclasses import dataclass

   @dataclass
   class Reading:
       sample: str         # the sample's label, such as "A1"
       celsius: float
       valid: bool

   def acceptable(reading):
       """Prescribed: what every reading must be, whoever wrote the code that made it."""
       return (isinstance(reading, Reading)
               and isinstance(reading.sample, str) and reading.sample != ""
               and isinstance(reading.celsius, float) and 0.0 <= reading.celsius <= 50.0
               and isinstance(reading.valid, bool))

   example = Reading(sample="A1", celsius=21.5, valid=True)
   adapters = {}

   def to_reading(record):
       shape = tuple(sorted(record))                 # prescribed: recognise the shape of the record
       if shape not in adapters:

           def reads_this_record(adapter):           # the contract: try the adapter on the record in hand
               return acceptable(adapter(record))

           adapter: reads_this_record = posit "a function that turns a record of this shape into a Reading like the example, with the temperature in degrees Celsius" given record, example
           adapters[shape] = adapter
       reading = adapters[shape](record)
       if not acceptable(reading):                   # prescribed: every later reading is checked too
           raise ValueError(f"not an acceptable reading: {reading!r} from {record!r}")
       return reading

   # The same kind of measurement, as three instruments report it.
   incoming = [
       {"sample": "A1", "celsius": 21.5, "valid": True},
       {"id": "B7", "temp_f": 68.0, "qc": "pass"},
       {"well": {"plate": "C", "number": 3}, "reading": "295.15 K", "flag": "rejected"},
       {"id": "B8", "temp_f": 77.0, "qc": "pass"},
   ]
   readings = [to_reading(record) for record in incoming]
   for reading in readings:
       print(reading)

   valid = [r.celsius for r in readings if r.valid]           # prescribed: the rest of the analysis
   print("mean of the valid readings:", round(sum(valid) / len(valid), 2))

On five runs out of five this printed::

   Reading(sample='A1', celsius=21.5, valid=True)
   Reading(sample='B7', celsius=20.0, valid=True)
   Reading(sample='C3', celsius=22.0, valid=False)
   Reading(sample='B8', celsius=25.0, valid=True)
   mean of the valid readings: 22.17

The model wrote a different function for each instrument.  On one run, the
ones for the second and the third were:

.. code-block:: python

   def to_reading(rec):
       celsius = (rec['temp_f'] - 32) * 5 / 9
       return Reading(
           sample=rec['id'],
           celsius=celsius,
           valid=rec['qc'] == 'pass'
       )

   def to_reading(record):
       temp_str = record['reading'].split(' ')[0]
       kelvin = float(temp_str)
       celsius = kelvin - 273.15
       well = record['well']
       sample = f"{well['plate']}{well['number']}"
       is_valid = record['flag'] == 'accepted'
       return Reading(sample=sample, celsius=round(celsius, 1), valid=is_valid)

Then the program was given two instruments that nothing in it mentions:

.. code-block:: python

   print(to_reading({"probe": "D-12", "kelvin": 293.15, "status": "OK"}))
   print(to_reading({"SampleID": "E4", "Temp": "19,5 °C", "Rejected": "yes"}))

On the same five runs it printed::

   Reading(sample='D-12', celsius=20.0, valid=True)
   Reading(sample='E4', celsius=19.5, valid=False)

This is the way of writing a program that Ophis is built to explore.  What a
reading is, what makes one acceptable, recognising a shape, keeping an adapter
and taking the mean are prescribed.  The adapter for a shape is a volition:
the runtime writes it the first time the shape arrives, and from then on it
runs as ordinary code, without the model.  Each of these adapters could be
written by hand once its instrument is known.  Nobody had to, including for
the two that arrived after the program was written.

The contract is a function of the program's own, ``reads_this_record``.  It
tries the adapter on the record in hand and accepts it only if the result is
an acceptable reading.  For these records, the range on the temperature is
what catches a unit that was not converted: 68.0 and 295.15 are outside it.
A reading of 40 degrees Fahrenheit, left as it is, would pass.  When an
adapter is refused, the model is asked again and told why.  In an earlier version of this program, the first adapter for
the third instrument joined the plate letter to the well number without
converting the number.  The contract raised ``TypeError``, the model was told
so, and its second adapter was right.

It is an experiment in the plainest sense, and these are its limits:

* The contract tests what it tests.  The adapter for the third instrument
  above calls a reading valid when its flag is ``'accepted'``, a word it never
  saw: the one record it was written from said ``"rejected"``.  And when the
  fourth record was changed to say ``"ok"`` in place of ``"pass"``, it came
  out as not valid, because the adapter written from the second record tests
  for the word ``"pass"``.  A function written from one example knows only
  that example.
* The contract runs the adapter in order to test it, and the program then
  runs it again on the same record.  That is harmless here, because an
  adapter only computes a value.  A function that wrote a file would write it
  twice, and one that was refused would already have written it once.
* Ophis checks the code the model writes for a few habits, such as imports.
  It does not check what the function does, and it does not inspect it for
  safety.

**A posit in a loop.**  Here each answer depends on what the earlier ones led
to:

.. code-block:: python

   def toy_training_outcome(learning_rate):
       """A toy in place of a real training run: says how one would have gone."""
       if learning_rate > 0.03:
           return "loss went to infinity"
       if learning_rate < 0.002:
           return "loss was still falling slowly when training ended"
       return "converged"

   trials = [(1.0, toy_training_outcome(1.0)), (0.00001, toy_training_outcome(0.00001))]

   while trials[-1][1] != "converged" and len(trials) < 10:
       # The annotation is a runtime type check on the answer (an int passes as
       # a float).  It does not check whether the rate is a good one.
       rate: float = posit "the next learning rate to try, given how the earlier trials went" given trials
       trials.append((rate, toy_training_outcome(rate)))

   for rate, outcome in trials:
       print(rate, outcome)

The ``posit`` picks the next point to try in a search, from the trials so far
and how each one went, described in words.  It sees only ``trials``, not the
experiment.  That describes the prompt.  The code the model writes can use
other names that are in scope: ``given`` is not a limit on what it can reach.
On four runs out of eight it printed::

   1.0 loss went to infinity
   1e-05 loss was still falling slowly when training ended
   0.001 loss was still falling slowly when training ended
   0.01 converged

Two more runs converged, one in three trials and one in five.  On the other
two the search never converged: after ``0.001`` the model kept halving the
rate, the wrong way, until the limit of ten trials.  The experiment is a toy,
and eight runs show how the mechanism behaves, not how good the search is.

Much of this could be a library call.  `Doc/ophis/design.md`_ says what the
syntax adds, and why whether it is worth its cost is an open question.


Live healing
~~~~~~~~~~~~

Live healing is for an operation that fails where nothing will catch the
failure: the point at which Python prints a traceback and stops.  With
``-X ophis_live_heal``, Ophis asks the model for a value to use in place of
the operation's result, and the program continues with it.

.. code-block:: python

   # app.py
   readings = {"north": 12.5, "south": "13.1"}     # the south sensor reports text

   def read(name):
       print("reading the", name, "sensor")
       return readings[name]

   total = read("north") + read("south")
   print("total:", total)

Without the switch, both sensors are read and then the addition fails, as it
does in Python::

   $ ophis app.py
   reading the north sensor
   reading the south sensor
   Traceback (most recent call last):
     File "/Users/you/app.py", line 8, in <module>
       total = read("north") + read("south")
               ~~~~~~~~~~~~~~^~~~~~~~~~~~~~~
   TypeError: unsupported operand type(s) for +: 'float' and 'str'

With the switch, the same program finishes::

   $ ophis -X ophis_live_heal app.py
   reading the north sensor
   reading the south sensor
   total: 25.6

What happened in between, step by step:

1. Both calls of ``read`` returned, and ``12.5 + "13.1"`` failed with
   ``TypeError``, as before.
2. Ophis judged that nothing in the program would catch the error.
3. Ophis told the model what had failed (the operation and its two operands)
   and what the local variables held, and asked for one value, or a refusal.
4. The model answered ``25.6``.
5. ``25.6`` took the place of the addition, and the assignment went on from
   there.

Each sensor was read once.  Only the addition was replaced: the line was not
started again, which is what a debugger that jumps back to the line would do,
and what would read both sensors a second time.  The table still holds the
text ``"13.1"``, the source file is unchanged, and nothing was printed to say
that a value had been supplied.  If the model refuses, the program stops with
the ``TypeError`` as before.

Here the value was in the program's own data, and a reader can check it:
``12.5 + 13.1`` is ``25.6``.  Ophis did not check it.  All three runs gave
the same output.

The example shows the continuation, not a repair.  Whatever the program did
before the failure is not undone.

Only selected failures can be continued: an undefined name, a missing
attribute, a failing subscript, and a ``TypeError`` from an operator or from a
call of a built-in.  It depends on the exception as well as the operation:
``1 + "a"`` can be continued, ``1 / 0`` cannot.  ``Doc/library/ophis.rst`` has
the list.

The judgement that nothing will catch a failure is a rule of thumb with a
known gap.  It sees that a ``try`` has an ``except`` clause, a bare
``except:`` included, but it does not compare exception types.  A ``KeyError``
inside a ``try`` whose only handler is ``except ValueError:`` is therefore
left alone, although nothing will catch it.  The rule errs on the side of not
healing.


Smart errors
~~~~~~~~~~~~

With ``-X ophis_smart_errors``, an uncaught exception is printed as usual and
then explained in plain language.  The model reads the live frames of the
traceback (the local variables, the call stack and the source) to do it.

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


Sealing and replay
~~~~~~~~~~~~~~~~~~

**Sealing.**  With ``OPHIS_SEALED=1`` no ``posit`` asks the model, for running
where that must not happen.  The first example of this README, run sealed,
ends with::

   $ OPHIS_SEALED=1 ophis titles.py
   ...
   ophis.substrate.volition.SealedVolitionError: sealed: posit 'the field
   this paper belongs to' at <module> requires live volition (a brain call),
   which this sealed engine forbids -- pin a transcript via a replay
   ProvenanceLog, or install() without sealed=True / unset OPHIS_SEALED

Sealing limits when a program may take a new decision from a model; it does
not make the rest fit for real work.  It is described in
``Doc/using/ophis.rst``.

**Replay.**  A program can record the answers its ``posit`` expressions got and
run again from the record, without the model.  A program that asked the model
how many words a list of three has, and then asked again from the record inside
a sealed block, printed ``3 3``; the section "Provenance and replay" of
``Doc/library/ophis.rst`` has the pattern.  Replay returns the recorded
answers in order, matched by the enclosing function and the words of the
intent.  It does not check that the context is the same as when the answer was
recorded, and it does not check the answer against the annotation again.

What the model prints differs from run to run.  The outputs in this README are
what one machine printed.


The workbench
~~~~~~~~~~~~~

The workbench supports the tools above: it is a debugging tool, for
inspecting and steering what they do, and no model is involved in it.  With
``-X ophis_workbench``, a failure that Ophis judges nothing will catch (by the
same rule of thumb as live healing) does not end the program.  The program
*parks*: it waits, and connects to an operator outside it, a person or an
agent.  The operator can read the live frames, evaluate expressions in them,
replace functions, and release the program with a value for the operation
that failed.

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
Ophis does not ship one; `Tools/ophis/README.md`_ has a whole one, about
twenty lines long.  With that tool running in one terminal and ``ophis -X
ophis_workbench app.py`` in another, in the same directory, the tool printed::

   parked: failure in total line 7
   item is 'kiwi'
   amount is 3

The operator then released the program with ``4``, the price of a kiwi, and
the program printed ``9``.  The value came from the operator, who looked it
up; nothing guessed it.  With no tool listening, the program stops with
``KeyError: 'kiwi'`` as Python does.


Every tool and its switch
~~~~~~~~~~~~~~~~~~~~~~~~~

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


Install
-------

Ophis is built from source on your machine.  It needs a Mac with Apple
silicon, 12 GB of free disk and, to run the model, 16 GB of memory; nothing
else has been tested.  One command builds it and puts it, with its model, in
``~/.ophis``.  It never uses ``sudo`` and never asks a question::

   curl -fsSL https://raw.githubusercontent.com/BorealisAI/ophis/ophis-0.7.0/Tools/ophis/bootstrap.sh | sh

From a checkout, ``Tools/ophis/install.sh`` does the same.  To remove it,
run ``~/.ophis/bin/ophis-uninstall --yes``.

**The model weights.**  The install downloads them for you; there is nothing
to fetch by hand.  They are one 7.1 GB file, Gemma-4-12B quantized to 4 bits,
from the Hugging Face repository unsloth/gemma-4-12b-it-GGUF.  The download
resumes if it is interrupted, and the file is checked against a pinned
checksum before it is put in ``~/.ophis/python/share/ophis/models``.  The
other cases:

* **To install without the model**, add ``-s -- --no-model`` after ``sh`` in
  the command above.  The workbench works without the model, and so does a
  model of your own.
* **To fetch the model later**, run ``~/.ophis/bin/ophis -m ophis.setup``.
* **If you already have the file**, give it to the install with
  ``--model /path/to/gemma-4-12b-it-Q4_K_M.gguf``, or later to
  ``~/.ophis/bin/ophis -m ophis.setup --from FILE --link``.  Ophis links to
  the file and does not copy it.
* **On a Mac with under 16 GB of memory**, the install skips the model and
  says so.  ``--force-model`` fetches it anyway.

``~/.ophis/bin/ophis -m ophis.doctor`` reports whether the model is in place.
After the install Ophis downloads nothing on its own, and asking the model
supplied does not use the network.

`Tools/ophis/INSTALL.md`_ is the install step by step, written so that a
coding agent can follow it too.  ``Doc/using/ophis.rst`` covers configuring,
using Ophis with uv, checking an installation and removing it.


Going further
-------------

`Doc/ophis/design.md`_
   Why the model is inside the runtime: the three choices argued one by one,
   the hooks compared with logs and with a debugger, the prior work, and why
   ``posit`` is syntax.

`Doc/ophis/models.md`_
   Using another model: another model file, a model object of your own with
   one method, or your own code in place of the model.

`Tools/ophis/INSTALL.md`_
   The install step by step, with every option and every failure.

`Tools/ophis/README.md`_
   Building from a checkout, the model weights, start-up configuration, and a
   whole workbench tool.

`Doc/using/ophis.rst`_
   What is supported, installing, the model, configuration and deployment.

`Doc/library/ophis.rst`_
   The reference of the ``ophis`` package: ``posit``, healing, the workbench.

``Lib/ophis`` and ``Lib/test/test_ophis``
   The package and its tests (``./python.exe -m test test_ophis``).

.. _Doc/ophis/design.md: Doc/ophis/design.md
.. _Doc/ophis/models.md: Doc/ophis/models.md
.. _Tools/ophis/INSTALL.md: Tools/ophis/INSTALL.md
.. _Tools/ophis/README.md: Tools/ophis/README.md
.. _Doc/using/ophis.rst: Doc/using/ophis.rst
.. _Doc/library/ophis.rst: Doc/library/ophis.rst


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

These changes were written by their author, working together with an AI
coding agent.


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

Ophis is not endorsed by, or affiliated with, the Python Software Foundation.

A program written in Ophis, or one that imports the ``ophis`` package, is not
by that fact covered by Ophis's licence.

The model's weights are not part of this repository.  The installer downloads
them from the Hugging Face repository unsloth/gemma-4-12b-it-GGUF, which is
Unsloth's conversion to GGUF of Google's google/gemma-4-12B-it.  Both state
the Apache License, Version 2.0.  The engine that runs the model, llama.cpp,
is compiled in when Ophis is built and is under the MIT licence;
``LICENSE-THIRD-PARTY`` has its notices.
