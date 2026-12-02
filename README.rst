Ophis 0.7.0, on Python 3.14.7
=============================

Ophis is a fork of CPython 3.14.7 whose runtime contains a small language
model, Gemma-4-12B, running inside the Python process.  It adds a
``posit "<intent>" given <context>`` expression, which asks the model for a
value described in words, and a hook that lets the model resolve a failing
operation in place, so the program continues.  Everything else is Python
3.14.7.

.. code-block:: python

   names = ["Ada Lovelace", "Grace Hopper", "Alan Turing"]

   # The annotation is the contract: the answer must be a list of strings.
   surnames: list[str] = posit "the family name of each person" given names

   print(surnames)

It is engineering research into what is possible, not a product.  The model
can be wrong, and the check on the code it writes is not a sandbox.  Do not
attach Ophis to a real application, and do not run code you do not trust with
it.

Ophis is not endorsed by, or affiliated with, the Python Software Foundation.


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
