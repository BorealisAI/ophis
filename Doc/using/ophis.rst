.. highlight:: sh

.. _using-ophis:

*****************************
Using the Ophis distribution
*****************************

.. note::

   This page describes the Ophis distribution of CPython, a fork of
   CPython 3.14.  Everything on it is specific to the distribution and absent
   from upstream CPython.  The rest of this manual applies to both, except
   where a passage is marked as *Ophis distribution only*.

The Ophis distribution adds to Python:

* the :keyword:`posit` expression, which asks for a value that is described in
  words (see :ref:`posit`);
* a hook that is called when certain operations fail, and that can supply a
  value to stand in for the operation's result (see :ref:`ophis-resolve`);
* the standard-library package :mod:`ophis`, which resolves both of these with
  a small language model that runs inside the Python process;
* the *workbench*, through which an operator outside the process can answer for
  a process that is parked at a breakpoint or at a failure (see
  :ref:`ophis-workbench`);
* the options and variables that control these (see :ref:`using-on-envvars`
  and :option:`-X`), and two build options (see :ref:`ophis-configure`).

.. _ophis-support:

What is supported
=================

* **One model.**  Only Gemma-4-12B (the 4-bit ``Q4_K_M`` file, 7.1 GB) is
  supported.  The catalog of models, :data:`ophis.models.CATALOG`, has that one
  entry, and the prompt format that the library writes is the one of this model.
  Other models are not supported, whatever other files the engine can load.
* **One tested platform.**  The only platform on which the distribution has
  been tested is macOS with Metal on Apple silicon.  The engine is built to use
  the GPU through Metal there.  Linux and CUDA are untested, and so is every
  other platform.  Nothing here claims that they work.
* **Memory.**  The catalog records that the model needs at least 16 GiB of
  memory, and the default context size is 16384 tokens.  The setup command
  warns when the machine has less.

The :mod:`ophis` package is research code.  The check that is made on the code
that a model writes for a :keyword:`posit` expression is not a sandbox (see
:ref:`ophis-posit`), and the project's guidance is to use the distribution
with applications that can tolerate its mistakes.  The model can be wrong.

.. _ophis-install:

Installing
==========

*Ophis distribution only.*  The installer builds the distribution from source
and puts it, with its model, in one directory, :file:`~/.ophis`.  It runs on
macOS on Apple silicon, and nowhere else: it refuses any other machine.  It
never uses :program:`sudo`, never asks a question, and writes nothing outside
its directory unless it is given ``--add-to-path``.  It does not replace or
shadow ``python3``: :file:`~/.ophis/bin` holds only ``ophis`` and
``ophis-uninstall``.

The machine needs 16 GB of memory to run the model (with less, the install
skips the model), 12 GB of free disk space (3 GB with ``--no-model``), the
Xcode command-line tools, and Homebrew's ``openssl@3`` and ``xz``.  It needs
the network to fetch the source, the model engine and the model (7.1 GB).  The
build and install take about 5 to 15 minutes, depending on the Mac;
downloading the model is extra and depends on the connection.  Afterwards the
installation uses about 1 GB without the model and about 8 GB with it.  Clone
the release, check the machine, then install::

   git clone --depth 1 --branch ophis-0.7.0 https://github.com/BorealisAI/ophis ~/.ophis/src
   ~/.ophis/src/Tools/ophis/install.sh --preflight-only
   ~/.ophis/src/Tools/ophis/install.sh

The same, through a bootstrap script that does the clone::

   curl -fsSL https://raw.githubusercontent.com/BorealisAI/ophis/ophis-0.7.0/Tools/ophis/bootstrap.sh | sh

``--preflight-only`` checks everything and changes nothing.  The install
command runs for a long time (5 to 15 minutes for the build, and longer for
the model download), so give it a long timeout or run it in the background; if
it was cut off, read :file:`~/.ophis/install.log` and run the same command
again.  The script runs six stages (preflight, build, install, model, verify
and report).  If it stops, also after an interrupt (``reason=interrupted``),
it ends with one line, ``OPHIS-INSTALL FAILED stage=<name>
reason=<short> fix="<command>"``, and exits with a status that names the stage:
10, 20, 30, 40, 50 or 60 in that order.  Run the ``fix`` command and the same
install command again: it resumes after the last finished stage.  A successful
run ends with ``OPHIS-INSTALL OK prefix=<dir> version=0.7.0 model=<installed or
skipped>`` and exits with 0.  Everything it prints is also in
:file:`~/.ophis/install.log`.

``install.sh --help`` lists the options.  The ones to know are ``--no-model``
(install without the model; fetch it later with ``~/.ophis/bin/ophis -m
ophis.setup``), ``--model FILE`` (link a GGUF file that you already have),
``--prefix DIR`` (install elsewhere; ``OPHIS_HOME`` does the same) and
``--add-to-path`` (append one tagged line to :file:`~/.zshrc`, or to the file
named by ``--shell-file``).  The installer unsets the interpreter's own
``OPHIS_*`` settings (such as :envvar:`OPHIS_MODELS_DIR` and
:envvar:`OPHIS_SEALED`) for its run and names those that were set;
``OPHIS_HOME`` is still read.  :file:`Tools/ophis/INSTALL.md` has the same
instructions step by step, written so that a coding agent can follow them.

.. _ophis-uv:

Using with uv
=============

Give `uv <https://docs.astral.sh/uv/>`_ the path to the interpreter.  The
commands below are tested::

   uv venv --python ~/.ophis/bin/ophis
   uv run --python ~/.ophis/bin/ophis app.py
   export UV_PYTHON=~/.ophis/bin/ophis

Every virtual environment made from :file:`~/.ophis` shares the model installed
there, so it is downloaded once.  ``uv python list`` does not show Ophis;
always pass the path.

.. _ophis-doctor:

Checking an installation
========================

::

   ~/.ophis/bin/ophis --version
   ~/.ophis/bin/ophis -m ophis.doctor

The first prints ``Python 3.14.7 (Ophis 0.7.0)``.  The second checks the
version, platform, memory, engine, GPU, model, workbench, ``PATH`` and
settings, one line each, as ``ok``, ``warn`` or ``fail``; the version line
also names the commit that the interpreter was built from.  It ends with
``ophis doctor: ok`` when every check is ``ok``, or with ``ophis doctor: N
warnings, no failures`` (``1 warning`` for one) when it found only warnings.  A
``warn`` is not a failure: the ``path`` check warns until
:file:`~/.ophis/bin` is on ``PATH``, so a fresh install normally ends this
way.  Each warning prints a ``fix:``.  The exit status is 0 in both cases, and
1 only when a check says ``fail``.  See
:ref:`ophis-cli` for ``--json``, ``--verify`` and ``--run``.

.. _ophis-remove:

Removing
========

See what would be removed, then remove it::

   ~/.ophis/bin/ophis-uninstall --dry-run
   ~/.ophis/bin/ophis-uninstall --yes

This removes :file:`~/.ophis` (with the source checkout in
:file:`~/.ophis/src`) and the ``PATH`` line that the installer added for it to
:file:`~/.zshrc` (``--shell-file FILE`` names another file), and nothing
else.  Without ``--yes`` it asks, and with no terminal to ask on it refuses.
Success ends with ``OPHIS-UNINSTALL OK prefix=<dir>``, and ``--dry-run`` with
``OPHIS-UNINSTALL DRY-RUN prefix=<dir>``.  A refusal ends with
``OPHIS-UNINSTALL REFUSED reason=<short>``, exits with 2 and changes nothing.
A step that fails once the removal has begun ends it with
``OPHIS-UNINSTALL FAILED reason=<short>`` and exit status 1.
Virtual environments made from the installation stop working.

``--keep-model`` first moves the model to :file:`~/.ophis-models-kept`.
``--purge`` also removes models kept outside the directory, in
:envvar:`OPHIS_MODELS_DIR` or the user's data directory, but only those with
Ophis's own ``.verified`` record beside them.  A model installed with ``--model
FILE`` loses its link; the file stays.  ``ophis-uninstall --help`` lists the
options.

.. _ophis-setup:

One-time setup of the weights
=============================

The weights of the model are not part of the distribution.  Fetch them once for
each installation of Python::

   python -m ophis.setup

The command downloads the model, checks its SHA-256 against the value in the
catalog, and only then puts the file in place.  If the download is interrupted,
run the same command again; it resumes.  If the file is already installed and
correct, the command says so and does nothing.

If you already have the file, use it instead of downloading it::

   python -m ophis.setup --from /path/to/gemma-4-12b-it-Q4_K_M.gguf --link

``--link`` makes a symbolic link instead of a copy.  ``--list`` shows what is
installed.  See :ref:`ophis-cli` for all the options.

The weights go in :file:`{sys.base_prefix}/share/ophis/models`.  Every virtual
environment that is made from the installation shares that directory, so
setup is run once for the installation and not for each environment.  If the
installation is not writable, the weights go in a directory of the user
instead.  :func:`ophis.models.models_dir` gives the full rule.  To keep the
weights somewhere else, set :envvar:`OPHIS_MODELS_DIR`; to use a single file
in place of the default, set :envvar:`OPHIS_MODEL` to its path.

A program that asks for the model before the weights are installed does not
download them.  It gets :exc:`ophis.models.ModelNotInstalled`, whose message
names the setup command.

.. _ophis-network:

The network at run time
=======================

A program never needs the network at run time.  The setup command is the
only part of the library that uses it, and only to fetch the weights.  The
model runs in the process, the prompt is written in the process, and the
workbench talks to a Unix socket on the same machine.  Nothing downloads on its
own, and nothing contacts a service when a :keyword:`posit` expression is
resolved or a failure is healed.

The exception is code that you supply.  A brain that is named in
:envvar:`OPHIS_BRAIN` is ordinary Python and may do anything, including use the
network.

What is built in
================

Three parts of the distribution are compiled in or written into it, so that
nothing has to be installed beside it.

The engine
   The extension module :mod:`!_ophis_llm` contains the engine that runs the
   model (llama.cpp, at a pinned revision), linked in statically.  It loads a
   file in GGUF format, and generates text from a prompt.  On macOS it uses the
   GPU through Metal.  The module depends only on the system's libraries and
   frameworks.  It is a private interface of the library: programs use the
   classes of :mod:`ophis.harness.model` and not the module itself.  A Python
   that was built without the engine can import :mod:`ophis`, but a request for
   the model raises :exc:`ImportError` with a message that says so.

The prompt format
   The module :mod:`!ophis.gemma` renders a conversation, and the tool
   declarations that a conversation needs, as the text that the model is
   prompted with.  It follows the chat template stored in the model file for
   the kinds of messages that the library sends.  Text that comes from the
   program, such as the intent of a posit or the value of a variable, is
   tokenized as text, so that a value that spells one of the model's special
   markers cannot forge the structure of the conversation.

The operator channel
   The workbench (see :ref:`ophis-workbench`) is part of the package and
   does not need anything installed.  The process connects out over a Unix
   socket to a tool, in the format that the library documents.  The tool
   itself is a separate program and is not part of the distribution.

Building
========

To install the distribution, use :file:`Tools/ophis/install.sh` (see
:ref:`ophis-install`): it calls the script below, installs the result under one
directory, fetches the model and checks the outcome.  To build in a source tree
without installing, use the script itself.

The script :file:`Tools/ophis/build.sh` builds the distribution.  It fetches
the engine at its pinned revision into a directory that the source tree
ignores (the commit hash is the integrity check), builds the engine's static
libraries with CMake, and runs :program:`configure` with the options in
:ref:`ophis-configure` and then :program:`make`.  CMake is needed at build time
only.  An engine that is already on disk at exactly the pinned revision can be
given with ``--engine-dir``, to build without the network.  A plain
:program:`configure` and :program:`make` without the engine still work: the
extension module is not built.

The distribution has two options of :program:`configure`,
:option:`--with-ophis-engine` and :option:`--without-ophis-workbench`.  The
script passes the first, and its own ``--without-workbench`` flag selects the
second.  See :ref:`ophis-configure`.

Deployment
==========

This section collects what to set when a program that uses the distribution is
run somewhere other than a development machine.

Sealing
-------

A sealed engine never asks the model for a :keyword:`posit`.  Set
:envvar:`OPHIS_SEALED` to ``1`` (or use :option:`-X ophis_sealed <-X>`) and
every posit that the engine resolves raises
:exc:`ophis.substrate.volition.SealedVolitionError`, except for posits that have
a recorded resolution to replay.  ``OPHIS_BRAIN=0`` has the same effect.  The
variable is honoured even when the interpreter runs with :option:`-E` or
:option:`-I`.

The switch is read when the engine is installed, which happens at the first
posit or at a call of :func:`ophis.substrate.volition.install` or
:func:`~ophis.substrate.volition.using`, and not at each posit.  A call of
``install(..., sealed=False)`` in code overrides it.  Code that runs in the
process can also install, replace or remove the resolver.  Sealing, like the
workbench off switch below, protects against the environment and the command
line.  It does not protect against code that is already running in the
process.

To pin the answers that an earlier run gave, record the resolutions in a
:class:`ophis.substrate.provenance.ProvenanceLog` and replay the log; see
:ref:`ophis-posit`.  To check that a source file contains the posits that you
expect, list them without running it with
:func:`ophis.tools.posit_sites.find_posit_sites_in_file`.

The workbench
-------------

The workbench lets an outside operator run code in the process, and so a
deployment may want it to be impossible to switch on.  There are three
independent switches, any one of which is enough.  Each is checked every time
the process is about to park.

* Set :envvar:`OPHIS_DISABLE_WORKBENCH`.  Unset, empty or only blanks, or
  ``0``, ``false``, ``no`` or ``off`` (in any case, with blanks around it
  ignored), it does not disable the workbench; any other value does.  It is
  read when the interpreter starts, even
  under :option:`-E` and :option:`-I`, and code in the process cannot undo it by
  changing :data:`os.environ`.
* Start the interpreter with :option:`-X ophis_disable_workbench <-X>`.
* Build or install Python with :option:`--without-ophis-workbench`.  The
  installed distribution then has no :mod:`!ophis.workbench` package and no
  tests for it, and importing it raises :exc:`ImportError`.

If the variable and the option disagree, the workbench is disabled.  The first
two protect against the environment, the command line and library code that
uses the workbench.  They do not protect against arbitrary code that already
runs in the process, which can replace any Python object; a build without the
workbench does not have the code to replace.

When the workbench is enabled, the process connects only to a socket whose
directory and file belong to its own user and are not writable by others, and
only to a listener that belongs to the same user.  The location of the socket
is :envvar:`OPHIS_WORKBENCH_SOCKET`.

The startup switches
--------------------

:envvar:`OPHIS_SMART_ERRORS`, :envvar:`OPHIS_LIVE_HEAL` and
:envvar:`OPHIS_WORKBENCH` install their hooks in every Python process that
inherits them, and so the environment of a service should not set them unless
that is intended.  They are ignored under :option:`-E` and :option:`-I`.  Live
healing changes the control flow of a program that fails (see
:ref:`ophis-live-heal`), and the explanation of smart errors ends the process
(see :ref:`ophis-envvars`).

Audit hooks
-----------

The distribution raises three events that :func:`sys.addaudithook` hooks can
observe (see :ref:`audit-events`):

* ``ophis.posit`` when a :keyword:`posit` has been resolved, with the intent,
  the source of the code that computed the value, and the value;
* ``ophis.workbench.connect`` before a parked process connects to the tool, with
  the path of the socket;
* ``ophis.workbench.request`` before the process carries out a request of the
  tool, with the name of the operation.

A hook that raises an exception stops the action.  For the two workbench events,
the process does not connect (it carries on as if nobody were listening), or
the request is refused with an error.  For ``ophis.posit`` the exception
propagates out of the :keyword:`posit` expression.  The value has been computed
and recorded by then, and the program does not receive it.  For example, this
hook allows no posit to complete and lets everything else pass::

   import sys

   def hook(event, args):
       if event == "ophis.posit":
           raise RuntimeError("posit is not allowed here")

   sys.addaudithook(hook)

Not supported, and not tested
=============================

* Any model other than Gemma-4-12B.
* Any platform other than macOS with Metal.  Linux and CUDA are untested.
* Windows.  The library has code for the user's data directory on Windows, but
  the distribution has not been built or run there.
* Use of the distribution to run code that is not trusted: the check on the
  code that the model writes is not a sandbox.
* A subinterpreter with the startup switches: only the main interpreter is
  activated.

.. _ophis-licence:

Licence
=======

*Ophis distribution only.*  The distribution is free software under the GNU
Lesser General Public License, version 3 only.  Its text is in the file
:file:`LICENSE` at the top of the source tree, with the GNU General
Public License that it builds on in :file:`LICENSE.GPL`.

Python, on which the distribution is built, stays under the Python Software
Foundation License Version 2 (see :ref:`history-and-license`).  That licence is
kept whole in :file:`LICENSE-PYTHON` and goes on applying to the parts that
come from Python.  The file :file:`NOTICE` says which terms cover what and
summarises the changes that were made to Python.  In an installed copy, the
:func:`license` function shows these texts, and the notices of the engine
that is compiled in (:file:`LICENSE-THIRD-PARTY`).

A program that is written for the distribution, or that imports :mod:`ophis`,
is not by that fact covered by the distribution's licence.  The model's weights
are not part of the distribution: the installer downloads them, and their
publishers' terms cover them.  :file:`NOTICE` names where they come from and
the licence their publishers state, which is the Apache License, Version 2.0.
