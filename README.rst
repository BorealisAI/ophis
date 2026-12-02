Ophis 0.7.0, on Python 3.14.7
=============================

Ophis is a fork of CPython 3.14.7 whose runtime contains a small language
model, Gemma-4-12B, running inside the Python process.  It adds a
``posit "<intent>" given <context>`` expression, which asks the model for a
value described in words, and a hook that lets the model resolve a failing
operation in place, so the program continues.  Everything else is Python
3.14.7.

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

It is engineering research into what is possible, not a product.  The model
can be wrong, and the check on the code it writes is not a sandbox.  Do not
attach Ophis to a real application, and do not run code you do not trust with
it.

Ophis is not endorsed by, or affiliated with, the Python Software Foundation.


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

**The workbench.**  A process that is parked at a breakpoint or at a failure
can be answered by an operator outside it.  **Sealing.**  With
``OPHIS_SEALED=1`` no ``posit`` asks the model, for running where that must not
happen.  Both are described in ``Doc/using/ophis.rst``.

What the model prints differs from run to run.  The outputs above are what one
machine printed.


Install
-------

Ophis is built from source on your machine.  It needs a Mac with Apple
silicon, 12 GB of free disk and, to run the model, 16 GB of memory; nothing
else has been tested.  One command builds it and puts it, with its model, in
``~/.ophis``.  It never uses ``sudo`` and never asks a question::

   curl -fsSL https://Areontar.github.io/ophis/install.sh | sh

From a checkout, ``Tools/ophis/install.sh`` does the same.  To remove it,
run ``~/.ophis/bin/ophis-uninstall --yes``.

The page at https://Areontar.github.io/ophis/ covers installing, configuring,
using it with uv, and removing it.  Coding agents should read
https://Areontar.github.io/ophis/install.md, or ``site/install.md`` in a
checkout.


Where things are
----------------

``Doc/using/ophis.rst``
   What is supported, installing, the model, configuration and deployment.

``Doc/library/ophis.rst``
   The ``ophis`` package: ``posit``, healing, the workbench.

``Lib/ophis`` and ``Lib/test/test_ophis``
   The package and its tests (``./python.exe -m test test_ophis``).

``Tools/ophis``
   The build, install and uninstall scripts.

``site``
   The public page.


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
* Documentation, install tooling and the public page.

The file ``NOTICE`` has the full summary.  The branch ``v3.14.7-ophis`` starts
at CPython's tag ``v3.14.7``, so ``git diff v3.14.7`` shows every change.


Licence
-------

Copyright (c) 2026-present, Royal Bank of Canada.

Ophis is free software under the GNU Lesser General Public License, version 3
only (``LGPL-3.0-only``).  The text is in ``COPYING.LESSER``, with the GNU
General Public License it builds on in ``COPYING``.  It comes with no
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
