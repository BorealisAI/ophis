:mod:`!ophis` --- Resolving values and failures with a language model
=====================================================================

.. module:: ophis
   :synopsis: Resolve values and failing operations with an in-process
              language model (Ophis distribution only).

**Source code:** :file:`Lib/ophis/`

--------------

.. note::

   This page describes the Ophis distribution of CPython.  The :mod:`!ophis`
   package, the :keyword:`posit` expression and everything else on this page
   are not part of upstream CPython.  They are present only in an interpreter
   built from the Ophis fork.  See :ref:`using-ophis` for how to set the
   distribution up and what it supports.

The :mod:`!ophis` package is installed with the standard library of the Ophis
distribution.  It connects a running program to a small language model that
runs inside the same process.  The model can be asked for a value the program
cannot compute for itself (the :keyword:`posit` expression, described in
:ref:`posit`), and it can supply a value at an operation that is failing, so
that the program continues instead of raising an exception.  An outside
operator can do the same for a parked process (the
:ref:`workbench <ophis-workbench>`).

Importing :mod:`!ophis` has one side effect: it registers the function that
resolves :keyword:`posit` expressions.  It loads no model and reads no
option.  The model is loaded the first time something asks it a question.

The package has many modules.  This page documents the interface that a
program or an operator uses.  Modules and functions that are not described
here are internal and may change.


.. _ophis-posit:

Resolving a ``posit`` expression
--------------------------------

.. module:: ophis.substrate.volition
   :synopsis: The engine behind the posit expression.

A :keyword:`posit` expression asks for a value by stating an intent in words.
At run time the interpreter passes the intent, the values named in the
``given`` clause and the frame of the expression to the *resolver*, which is
registered by importing :mod:`!ophis`.  The resolver asks a *brain* for Python
code that computes the value, checks the code, runs it, checks the resulting
value against the contract, if there is one, records what happened, and returns
the value.  A posit that cannot be resolved raises an exception; there is no
fallback value.

The brain
^^^^^^^^^

A *brain* is an object with a :attr:`!name` attribute (a string) and a method
:meth:`!decide`.  The engine calls ``brain.decide(point)`` with a
:class:`!ophis.events.VolitionPoint` and expects a string of Python source in
return, or ``None`` or an empty string to decline this attempt.  A brain
without a :meth:`!decide` method makes every posit that reaches it raise
:exc:`VolitionError`.

The :class:`!VolitionPoint` has these attributes, all of which are strings or
dictionaries of strings except *contract* and *rejections*:

``intent``
   The intent, as a string.

``qualname``
   The qualified name of the code object that contains the posit.

``context``
   A dictionary that maps the name of each ``given`` premise to a rendering of
   its value.

``shapes``
   A dictionary that maps the name of each premise to a description of its
   structure (for example the fields of a dataclass, or the signature of a
   callable) instead of its value.

``local_vars``
   The local variables of the frame, as reprs shortened to a fixed length.

``contract``
   The contract (see below), as the object itself, or ``None``.

``rejections``
   A tuple with one pair ``(code, reason)`` for each earlier attempt at this
   same resolution whose code was refused, oldest first: the source that the
   brain returned, and why the engine refused it.  It is empty on the first
   attempt.  The reason is a sentence: that a check refused the code before it
   ran, the exception the code raised, that the value does not satisfy the
   contract, or, for a predicate, that it returned false or the exception it
   raised.  A brain may ignore it.

A brain may also define the optional methods ``bind_scope(namespace,
contract)`` and ``unbind_scope()``; if it does, the engine calls them around
each resolution, so that the brain can inspect the live objects that the code
will see.

The code the brain returns has one of two forms.  It is either a single
expression, which is evaluated, or a sequence of statements that binds the
final value to the name ``result``.  A statement block that does not bind
``result`` is rejected.  The block itself must make the binding: a variable
named ``result`` in the frame or among the premises can be read, as in
``result = result + 1``, but a block that leaves it as it was is rejected.
Statements may include ``def`` and ``class``.

The code is run with the globals and locals of the frame that holds the posit
and the ``given`` premises, in a namespace that is a best-effort deep copy of
them, so that code that changes an object changes a copy.  Classes are shared,
not copied.  The only built-in names that are available are ``abs``, ``all``,
``any``, ``bool``, ``dict``, ``enumerate``, ``float``, ``int``, ``len``,
``list``, ``max``, ``min``, ``range``, ``round``, ``set``, ``sorted``, ``str``,
``sum``, ``tuple`` and ``zip``.  The code is rejected before it runs if it
contains an import statement, any of the names ``eval``, ``exec``,
``compile``, ``__import__``, ``open``, ``input``, ``globals``, ``locals``,
``vars``, ``breakpoint``, ``exit`` or ``quit``, an attribute whose name begins
with two underscores, or a call of a method named ``format`` or
``format_map``.  The resolve hook (see :ref:`ophis-resolve`) is suspended while
the code runs.  An exception raised by the code rejects it.

.. warning::

   These checks catch the mistakes a model makes out of habit.  They are not a
   sandbox and do not make untrusted code safe to run.  The namespace includes
   the global names of the module that contains the posit, so the code can use
   anything that module has imported.

The *contract* is the annotation of an annotated assignment whose value is a
posit expression, as in ``rate: float = posit "..."``.  (See :ref:`posit` for
the exact rule.)  The value is accepted if:

* the contract is a type, and the value is an instance of it.  As a special
  case, ``float`` also accepts an :class:`int`, as a type checker does; the
  value is not converted, so the program may receive ``1`` where it asked for
  a float.  A :class:`bool` is the exception in the other direction: ``True``
  and ``False`` satisfy ``bool`` and never ``int`` or ``float``, because a
  model that answers ``True`` where a number was asked has not answered;
* the contract is a union such as ``int | None`` or ``Optional[int]``, and the
  value satisfies one of its members;
* the contract is a :data:`typing.Literal`, and the value equals one of its
  values and has the same type;
* the contract is a subscripted ``list``, ``set``, ``frozenset``, ``tuple`` or
  ``dict``, such as ``list[int]`` or ``dict[str, float]``, and the value is an
  instance of the container whose every element (or key and value) satisfies
  the argument.  An empty container is accepted.  ``tuple[int, str]`` fixes the
  length; ``tuple[int, ...]`` does not.  The arguments may themselves be any
  form in this list;
* the contract is :data:`typing.Annotated`, and the value satisfies its first
  argument; the metadata is ignored;
* the contract is another subscripted generic, such as ``Iterator[int]``, and
  the value is an instance of the unsubscripted class.  The arguments are not
  checked;
* the contract is a :class:`collections.abc.Callable` annotation such as
  ``Callable[[int], str]``, and the value is callable and could be called with
  that many positional arguments.  The argument and return types are not
  checked;
* the contract is any other callable, and calling it with the value returns a
  true value (a predicate); an exception from the predicate rejects the value;
* the contract is :data:`typing.Any`, which accepts every value.

A contract of which no part can be checked is a mistake in the program and is
not passed over.  A string annotation (``x: "int" = posit ...``, alone or
inside a container or a union), a type variable, a typing form with nothing to
check at run time such as ``Final[int]``, and an object that is neither a type
nor callable all make the posit raise :exc:`TypeError`.  The message names the
posit and the annotation, and it is raised before the brain is asked, in every
mode.

The engine asks the brain up to *max_attempts* times, which is 3 by default.
An attempt fails if the brain raises an exception or declines, or if its code
is rejected, raises, or yields a value that violates the contract.  An attempt
whose code was refused is not lost: the next attempt receives the code and the
reason in :attr:`!rejections`, and the default brain shows the last two to the
model with the instruction not to repeat them.  A predicate is called once for
each value.  After the last failure the engine raises :exc:`VolitionError`
whose message names the reason for the last failed attempt.

.. audit-event:: ophis.posit intent,code,value

The event is raised after the value has been accepted, with the intent, the
source of the code, and the value.  A resolution that is replayed from a
provenance log (see below) raises it too, with the code and the value of the
record.

The default brain and ``OPHIS_BRAIN``
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The first posit that is resolved while no engine is installed installs a
default one.  This is done at the first posit, not when :mod:`!ophis` is
imported.  The brain is chosen by the library option ``OPHIS_BRAIN`` (see
:ref:`ophis-runtime`, and :option:`-X ophis_brain <-X>`):

* If it is unset or empty, the brain loads the :ref:`runtime model
  <ophis-runtime>` on its first question and asks it for code in the prompt
  format of the model.  Constructing the brain loads nothing.
* If it is ``0``, there is no brain, and the engine is sealed (see below).
* Otherwise it must have the form ``module:callable``.  The module is
  imported, the attribute is looked up, and it is called with no arguments;
  the result is the brain.  This import and call are not sandboxed.

A value that does not have the form ``module:callable``, a module that cannot
be imported, a missing attribute, a factory that raises, and a result without
a :meth:`!decide` method all raise :exc:`VolitionError` that names the
variable and the reason.  The variable is read when the first posit is
resolved, so an invalid value does not prevent a program from starting.

.. function:: resolve_default_brain()

   Return the brain that ``OPHIS_BRAIN`` selects, as described above, or
   ``None`` if it is ``0``.  The variable is read at each call.

.. function:: install(brain, provenance=None, *, max_attempts=3, sealed=None)

   Make *brain* the brain that :keyword:`posit` expressions use, and register
   the interpreter's resolver.  Return the :class:`VolitionEngine` that was
   created.  *provenance* is a
   :class:`~ophis.substrate.provenance.ProvenanceLog`; if it is omitted, a new
   one is used.  If *sealed* is ``None``, it is read
   from the ``OPHIS_SEALED`` option when :func:`!install` is called (see below);
   otherwise a true or false value overrides the option.

.. function:: uninstall()

   Remove the installed engine and clear the interpreter's resolver.  After
   this, evaluating a :keyword:`posit` expression raises :exc:`RuntimeError`,
   because no resolver is registered, until :func:`install` or :func:`using`
   registers one again.

.. function:: using(brain=None, *, provenance=None, max_attempts=3, sealed=None)

   Return a context manager that installs an engine for the duration of a
   :keyword:`with` block and yields it.  On exit it restores the previously
   installed engine and the previous resolver, so that uses can be nested.
   If *brain* is ``None``, the brain that :func:`resolve_default_brain`
   returns is used, and if that is ``None`` (``OPHIS_BRAIN=0``), the engine is
   sealed.  The other arguments are those of :func:`install`.

   For example, this runs a posit against a fixed answer without loading a
   model::

      from ophis.substrate import volition

      class Fixed:
          name = "fixed"
          def decide(self, point):
              return "0.25"

      with volition.using(Fixed()):
          rate: float = posit "a discount rate"

   After the block, ``rate`` is ``0.25``.

.. class:: VolitionEngine

   The object that :func:`install` and :func:`using` return.  It has the
   attributes :attr:`!brain`, :attr:`!provenance` (a
   :class:`~ophis.substrate.provenance.ProvenanceLog`), :attr:`!max_attempts`
   and :attr:`!sealed`.

.. exception:: VolitionError

   A subclass of :exc:`RuntimeError`.  Raised when a posit cannot be resolved:
   after the attempts described above, when there is no :meth:`!decide`
   method, when ``OPHIS_BRAIN`` is invalid, or when a replay log has no record
   for the posit.

.. exception:: SealedVolitionError

   A subclass of :exc:`VolitionError`.  Raised instead of asking the brain
   when the engine is sealed.

Sealing
^^^^^^^

A sealed engine never asks the brain.  It is sealed when :func:`install` or
:func:`using` is given ``sealed=True``, when the ``OPHIS_SEALED`` option is
true and *sealed* was not given, or when ``OPHIS_BRAIN`` is ``0``.  Every
:keyword:`posit` expression reaches the same engine, so sealing it seals every
posit in the program.  A sealed engine still replays a record from a provenance
log in replay mode, if the log has one for the posit; for a posit that has no
record it raises :exc:`SealedVolitionError`.

The option ``OPHIS_SEALED`` is one of the two variables that are honoured even
when the interpreter is started with :option:`-E` or :option:`-I`.  See
:ref:`ophis-envvars`.

The option is read when the engine is installed, that is at the first posit or
at a call of :func:`install` or :func:`using`, and not at each posit; an
explicit ``sealed=False`` overrides it.  Code that already runs in the process
can install, replace or remove the resolver.  Sealing therefore protects
against the environment and the command line, not against code in the process.

Finding every posit
^^^^^^^^^^^^^^^^^^^

.. module:: ophis.tools.posit_sites
   :synopsis: List the posit expressions of a source file without running it.

Because every :keyword:`posit` expression is parsed into a call of one reserved
name, the posits of a module can be listed without running it, and the list is
complete.  These functions need the Ophis parser, because ``posit`` is a syntax
error elsewhere.

.. function:: find_posit_sites_in_file(path)

   Parse the file *path* and return a list of :class:`PositSite`, in source
   order.

.. function:: find_posit_sites_in_source(source, filename="<posit-walker>")

   The same for a string.

.. function:: find_posit_sites(tree)

   The same for an :class:`ast.AST` that has been parsed already.

.. class:: PositSite

   A frozen dataclass with the attributes :attr:`!lineno`, :attr:`!col_offset`,
   :attr:`!end_lineno` and :attr:`!end_col_offset` (the position),
   :attr:`!intent` (the text of the intent), :attr:`!intent_is_literal` (false
   if the intent is not a plain string literal, such as an f-string, in which
   case :attr:`!intent` is the unparsed expression), :attr:`!has_given`,
   :attr:`!given_names` (a tuple of the names of the premises),
   :attr:`!has_contract` and :attr:`!qualname` (of the enclosing code).

Provenance and replay
^^^^^^^^^^^^^^^^^^^^^

.. module:: ophis.substrate.provenance
   :synopsis: The record of posit resolutions.

.. class:: ProvenanceLog(records=None, *, replay=False)

   A log of the resolutions of one engine.  In the default *record* mode, the
   engine appends a :class:`ProvenanceRecord` to :attr:`!records` after each
   resolution.  If *replay* is true, the log is read instead: *records* are the
   resolutions to return, and the engine answers each posit from the next
   unused record for the same site without calling the brain.

   A site is the pair of the qualified name of the enclosing code and the
   intent.  The records of one site are used in the order in which they were
   recorded.  A record is used once.  A replay does not add records.  A posit
   that finds no unused record raises
   :exc:`~ophis.substrate.volition.VolitionError` (or
   :exc:`~ophis.substrate.volition.SealedVolitionError` if the engine is
   sealed).

   The log is held in memory.  The module does not write it to a file.

.. class:: ProvenanceRecord

   A dataclass with the attributes :attr:`!intent`, :attr:`!qualname`,
   :attr:`!context` (the premise renderings), :attr:`!code` (the source that
   the brain returned), :attr:`!value`, :attr:`!model` (the :attr:`!name` of the
   brain) and :attr:`!timestamp` (seconds since the epoch).

The following example records a resolution and then replays it.  The second
engine never asks its brain::

   from ophis.substrate import volition
   from ophis.substrate.provenance import ProvenanceLog

   class Fixed:
       name = "fixed"
       def decide(self, point):
           return "[1, 2]"

   log = ProvenanceLog()
   with volition.using(Fixed(), provenance=log):
       a = posit "a list" given 3

   replay = ProvenanceLog(log.records, replay=True)
   with volition.using(None, provenance=replay, sealed=True):
       b = posit "a list" given 3

Here ``a`` and ``b`` are both ``[1, 2]``.  The second block uses the default
brain, but a sealed engine does not ask it.


.. _ophis-resolve:

Resolving failing operations
----------------------------

.. module:: ophis.resolve
   :synopsis: The resolve hook and its handlers.

The interpreter calls a *resolve hook* when certain operations fail, if one is
installed.  The hook may supply a value to stand in for the operation's
result.  Execution then continues as if the operation had produced it.  If the
hook declines, the failure proceeds as in stock Python.  There is no hook by
default.  The hook belongs to the interpreter, not to a thread.

The hook is called at these operations.  Only these failures can be resolved.

.. list-table::
   :header-rows: 1
   :widths: 15 40 45

   * - ``op``
     - Failure
     - ``operands``
   * - ``"load_name"``
     - A name that is not defined, in a class body or at module level, a
       local variable that is unbound, or a free (closure) variable that is
       unbound.  For the first, *exception* is ``None``; for an unbound local
       it is the :exc:`UnboundLocalError`, and for an unbound free variable it
       is the :exc:`NameError`, already created.
     - ``(name,)``
   * - ``"load_global"``
     - A name that is not defined, in a function.  *exception* is ``None``.
     - ``(name,)``
   * - ``"load_attr"``
     - An :exc:`AttributeError` from a plain attribute load.  The attribute in
       a method call (``obj.name()``) is not resolved.
     - ``(owner, name)``
   * - ``"subscript"``
     - A missing key in a dictionary, or a :exc:`LookupError` or
       :exc:`TypeError` from a subscription.
     - ``(container, key)``
   * - ``"binary_op"``
     - A :exc:`TypeError` from an arithmetic or bitwise operator, including
       the augmented forms.
     - ``(left, right, symbol)``, where *symbol* is a string such as ``"+"``
       or ``"*="``
   * - ``"call"``
     - A :exc:`TypeError` from a call of a built-in function, of another C
       function, or of an object that is not callable, including calls with
       ``*args`` or ``**kwargs``.  A call of a Python function with the wrong
       arguments is not resolved, and neither is an exception of another
       type.
     - ``(callable, args, kwargs)`` as a tuple and a dictionary

A failure that happens while the hook itself is running is not passed to the
hook again.

.. class:: FailureContext

   A frozen dataclass that a handler receives, with the attributes:

   ``op``
      One of the strings in the first column of the table.

   ``frame``
      The frame object in which the operation failed.

   ``operands``
      A tuple, as in the table.

   ``exception``
      The exception that was raised.  It is ``None`` only for an undefined
      name at module level, in a class body or as a global (``"load_global"``);
      an unbound local or free variable, reported as ``"load_name"``, comes
      with its :exc:`UnboundLocalError` or :exc:`NameError`.

.. class:: Resolve(value)

   A handler returns ``Resolve(value)`` to resolve the failure.  *value*
   becomes the result of the operation.  It may be ``None``.

.. data:: Decline

   A handler returns this, or ``None``, or anything that is not a
   :class:`Resolve`, to decline.

.. function:: set_handler(handler, *, log=None)

   Install *handler*, a function of one :class:`FailureContext`, as the
   interpreter's resolve hook.  ``None`` removes the hook.  If *log* is a list,
   a :class:`Resolution` is appended to it for each failure that is resolved.
   Return the previous hook in the form in which the interpreter holds it, so
   that it can be restored.

   A handler that raises an exception (that is, a subclass of
   :exc:`Exception`) declines; the failure that was being resolved proceeds
   unchanged.  A handler can therefore not replace the program's exception
   with its own.

   Raises :exc:`RuntimeError` on an interpreter that lacks the hook, such as
   stock CPython.

.. function:: using(handler, *, log=None)

   Return a context manager that installs *handler* on entry and restores the
   previous hook on exit.  It yields the list of resolutions: *log*, or a new
   list.

.. function:: chain(*handlers)

   Return a handler that calls each of *handlers* in order and returns the
   first :class:`Resolve`.  A handler that declines or raises is skipped.
   ``None`` entries are ignored.

.. class:: Resolution

   A frozen dataclass that records one resolution.  Its attributes are
   :attr:`!op`, :attr:`!qualname`, :attr:`!filename`, :attr:`!lineno`,
   :attr:`!exception` (the type and message of the failure, or ``""`` if none),
   and :attr:`!value` (the :func:`repr` of the value, at most 200 characters).

.. function:: resolutions_to_jsonl(log, path)

   Append the resolutions in *log* to the file *path*, one JSON object per
   line.  The directory is created if it does not exist.

.. function:: would_be_caught(frame, *, boundary=None, boundary_offset=None)

   Return true if the failing operation in *frame* lies inside a :keyword:`try`
   statement with an :keyword:`except` clause, on the Python call chain from
   *frame* outward up to *boundary* (the whole chain if it is ``None``).  A
   ``with`` or ``finally`` block that only cleans up and re-raises does not
   count.  This reads the exception tables of the code objects and sees
   only Python frames; see :func:`caught_by_c_caller`.  A bare ``except:``
   clause and an ``except*`` clause count.  The type that a clause names is
   not compared with the failure: any ``except`` clause counts as catching.

.. function:: caught_by_c_caller(frame, exception, *, boundary=None)

   Return true if a C function lies between a frame on the chain and its Python
   caller *and* *exception* is an :exc:`AttributeError`, a :exc:`LookupError`
   or a :exc:`StopIteration`.  C functions such as :func:`hasattr` use these
   as signals and swallow them out of sight of the exception tables.  Only
   function bodies are considered: the body of a module or a class is always
   entered from C (by the import system, :mod:`runpy` or the class statement),
   and those callers do not swallow the exception.  So a program started with
   :program:`python -m module`, with :program:`python -m ophis.workbench run
   script.py` or with :func:`runpy.run_path` is handled the same as one run
   directly as a script.  Return false on a Python without the Ophis
   additions.

Here is a handler that resolves an undefined name and a missing dictionary key,
and declines everything else::

   from ophis.resolve import using, Resolve, Decline

   def handler(ctx):
       if ctx.op == "load_name" and ctx.operands == ("limit",):
           return Resolve(10)
       if ctx.op == "subscript":
           return Resolve(0)
       return Decline

   with using(handler) as log:
       print(limit + 1)        # 11
       print({"a": 1}["b"])    # 0

``log`` then holds two :class:`Resolution` records.


.. _ophis-live-heal:

Live healing
^^^^^^^^^^^^

.. module:: ophis.harness.apps.live_heal
   :synopsis: Resolve failures with a value from the model.

*Live healing* is a handler that asks the model for the value.  It heals the
instance of the failure, not its cause: the source is not changed.

.. function:: live_healing(model=None, *, persist=None, root=".", log=None)

   Return a context manager that installs a live-healing handler for the
   duration of a :keyword:`with` block and yields the list of
   :class:`~ophis.resolve.Resolution` records (*log*, or a new list).  *model*
   defaults to the runtime model.  Only a failure that would leave the block is
   healed; this is decided before the model is asked, and the handler declines
   if:

   * the failing frame is not on the call chain that starts at the block;
   * a C caller that swallows :exc:`AttributeError`, :exc:`LookupError` or
     :exc:`StopIteration` lies on the chain (see
     :func:`~ophis.resolve.caught_by_c_caller`);
   * a ``try`` statement with an ``except`` clause covers the operation inside
     the block, such as one that the program wrote itself (see
     :func:`~ophis.resolve.would_be_caught`).

   For example::

      from ophis.harness.apps.live_heal import live_healing

      def total(prices):
          return prices["tax"] + 1

      with live_healing() as log:
          print(total({"a": 1}))

   If the model answers ``7``, this prints ``8`` and ``log`` holds one record.
   If the model has no confident answer, or the answer does not fit, the
   :exc:`KeyError` propagates as usual.

   The model is asked to reply with a single Python literal (a number, string,
   list, tuple, dictionary, ``True`` or ``False``), or the word ``DECLINE``.
   The handler declines if the reply is not a literal, if it contains the word
   ``DECLINE`` anywhere, or if it is ``None``.  If the operands determine a
   type (a dictionary whose values all have one type, a sequence whose items
   do, or a binary operation on two operands of one type), a value of another
   type is declined; an :class:`int` is accepted where a :class:`float` is
   expected, and a :class:`bool` is not accepted for a number.

   If persistence is on (*persist* is true, or the ``OPHIS_PERSIST`` flag; see
   :ref:`ophis-persist`), the handler also asks the model once for a rewrite of
   the enclosing function, for module-level functions only, and *proposes* it:
   the proposal is written to :file:`.ophis/heals.jsonl` under *root*, and the
   source file is not changed.

.. function:: make_handler(model=None, *, persist=None, root=".", boundary=None)

   Return the handler that :func:`live_healing` installs, to install with
   :func:`ophis.resolve.set_handler` or to combine with
   :func:`ophis.resolve.chain`.  *boundary* is the frame at which healing stops
   being active; if it is ``None``, healing covers the whole stack, and the
   handler declines failures on any thread but the main thread.  The model is
   loaded only when a failure that would otherwise be uncaught occurs.

The switch :option:`-X ophis_live_heal <-X>` (or :envvar:`OPHIS_LIVE_HEAL`)
installs such a handler for the whole process at startup.


Smart errors
^^^^^^^^^^^^

.. module:: ophis.harness.apps.smart_errors
   :synopsis: Plain-language explanations of exceptions.

*Smart errors* explain an exception in plain language.  The model is run with
tools that read the live frames of the traceback: the local variables, the
call stack and the source.

.. function:: explain_exception(exc, *, model=None, memory=None)

   Return a string that explains the exception *exc*, which must still have
   its traceback.  *model* defaults to the runtime model.

.. exception:: SmartError

   An exception that wraps another.  The wrapped exception is the attribute
   :attr:`!original`.  The attribute :attr:`!explanation` is computed when it
   is first read, by calling :func:`explain_exception`, and not before; catching
   a :exc:`SmartError` costs nothing.

.. function:: smart_boundary(model=None, *, memory=None)

   Return a context manager.  An :exc:`Exception` that leaves the block is
   raised again as a :exc:`SmartError`, with the original as its cause.  A
   :exc:`SmartError` passes through unchanged.

.. function:: install_excepthook(model=None, *, exit_after=True)

   Replace :func:`sys.excepthook` so that an uncaught exception is printed as
   usual and then explained, below a line that reads ``--- ophis smart-error
   ---``.  The model is resolved when the hook runs.  By default the process
   then exits at once with status 1, without finalizing the interpreter; pass
   ``exit_after=False`` to let it terminate normally.

.. function:: enable_from_env(model=None)

   Call :func:`install_excepthook` if the ``SMART_ERRORS`` flag is true (see
   :func:`ophis.runtime.flag`), and return whether it did.

The switch :option:`-X ophis_smart_errors <-X>` (or
:envvar:`OPHIS_SMART_ERRORS`) installs the exception hook at startup.


.. _ophis-persist:

Persisting a heal
^^^^^^^^^^^^^^^^^

.. module:: ophis.heal
   :synopsis: Write a verified fix back to the source file.

By default healing leaves the source untouched.  If *persistence* is on, a fix
can be written back to the source file.  Persistence is controlled by the
flag ``OPHIS_PERSIST`` (see :ref:`ophis-runtime`).

.. function:: persisting(enabled=True)

   Return a context manager that turns persistence on (or off, if *enabled* is
   false) for a block.

.. function:: persistence_enabled(explicit=None)

   Return *explicit* if it is not ``None``, else the value of the
   ``OPHIS_PERSIST`` flag, including any :func:`persisting` block that is
   active.

.. function:: persist_source_fix(filename, qualname, new_source, *, orig_source, exc_type="", exc_message="", module="?", root=".", enabled=None, max_diff_lines=40, log_path=None, mode="apply")

   Replace one module-level function in *filename* by *new_source*.
   *orig_source* is the source of the function as it was when the fix was
   made; it is compared with the definition now in the file, ignoring
   indentation and surrounding blank lines.  Return a string that says what
   happened:

   ``"off"``
      Persistence is not enabled.

   ``"skipped"``
      The file does not exist, is not under *root*, or belongs to the Python
      distribution or to an installed package.  A file in the standard library,
      in a site directory, or under any :file:`site-packages` directory is
      never rewritten, even if *root* contains it.

   ``"held"``
      The change touches more than *max_diff_lines* lines, or the function in
      the file no longer matches *orig_source* because the file was edited
      after the fix was made.  (A fix that this process itself wrote earlier
      for the same function does not count as such an edit, so a second fix
      replaces the first.)  The fix is logged but not written, and with
      ``mode="propose"`` it is not proposed.

   ``"failed"``
      The rewrite could not be made or the result does not parse.  This
      includes a *qualname* that contains a dot: a method or a nested function
      is refused, and a module-level function with the same last name is left
      alone.

   ``"applied"``
      The file was rewritten.  Before it was written, the old file was copied
      to :file:`{file}.brk`, and the earlier backups were renamed
      :file:`{file}.brk.1`, :file:`{file}.brk.2` and so on.  A comment that
      starts with ``# ophis-heal`` is added above the function.

   ``"proposed"``
      Only with ``mode="propose"``: every check ran, and the diff was logged,
      but nothing was written.  This is the status for a fix that no one has
      run.

   Every outcome other than ``"off"`` and ``"skipped"`` is appended to
   :file:`.ophis/heals.jsonl` under *root* (or to *log_path*) as one JSON
   object with the keys ``timestamp``, ``qualname``, ``module``, ``status``,
   ``reason``, ``exc_type``, ``exc_message``, ``new_source`` and ``diff``.
   Logging is best effort and never raises.

.. function:: persist_heals(report, *, root=".", enabled=None, max_diff_lines=40, log_path=None)

   Persist the verified fixes of a healing run, *report*, as
   :func:`persist_source_fix` does for one.  Returns a
   :class:`PersistResult`.  It does nothing unless persistence is on and the
   run healed.

.. class:: PersistResult

   A dataclass with the lists :attr:`!persisted` (qualified names that were
   written), :attr:`!held` (not written because the change was too large, the
   source had changed since the fix was made, or the rewrite failed) and :attr:`!skipped` (not under the root, part of the
   distribution or an installed package, or with no source file).

A person reviews the result with the command :program:`python -m
ophis.heal.review` (see :ref:`ophis-cli`).


.. _ophis-runtime:

The runtime control surface
---------------------------

.. module:: ophis.runtime
   :synopsis: The model, flags and options of the Ophis runtime.

Every capability of the library is controlled in the same way.  The module
:mod:`ophis.runtime` holds the one model of the process and reads the flags
and options.

.. function:: use_model(model)

   Make *model* the model of the process.

.. function:: get_model()

   Return the model of the process.  If none has been set, one is built the
   first time this is called: a :class:`~ophis.harness.model.GemmaModel` of the
   file named by the ``OPHIS_MODEL`` option, or of the default file (see
   :ref:`ophis-models`).  The weights are loaded then, which takes some
   seconds.

.. function:: reset_model()

   Forget the model, so that the next :func:`get_model` builds one again.

.. function:: flag(name, default=False)

   Return a boolean option.  *name* is the part of the variable name after
   ``OPHIS_``, such as ``"PERSIST"``.  The sources, in order, are:

   1. A scoped override made by :func:`overriding`.
   2. For the four startup switches (``SMART_ERRORS``, ``LIVE_HEAL``,
      ``WORKBENCH`` and ``DISABLE_WORKBENCH``), the corresponding field of
      :data:`sys._ophis_config`.  Nothing after this point is consulted for
      them, so the environment is not read.
   3. The option ``-X ophis_<name>``: a bare option means true;
      otherwise ``1``, ``true``, ``yes`` and ``on``, in any letter case and
      with blanks around them, mean true, and anything else means false.
   4. The variable ``OPHIS_<NAME>``, read the same way, unless the interpreter
      was started with :option:`-E` or :option:`-I`.  (``SEALED`` is read
      anyway; see below.)
   5. *default*.

.. function:: option(name, default=None)

   Return a string option, such as ``"BRAIN"``.  The sources, in order, are a
   scoped override, the option ``-X ophis_<name>=VALUE``, the
   variable ``OPHIS_<NAME>`` unless :option:`-E` or :option:`-I` was given, and
   *default*.  A bare ``-X ophis_<name>`` has no value and raises
   :exc:`OptionError`, which names the option.

.. function:: overriding(name, value=True)

   Return a context manager that sets the flag or option *name* to *value* for
   a block, whatever the other sources say.  ``None`` makes it unset, so that
   the default is used.  A string given for a flag is read like a variable.
   The previous override, if any, is restored on exit.

   ::

      from ophis import runtime
      with runtime.overriding("PERSIST", True):
          assert runtime.flag("PERSIST")

.. exception:: OptionError

   A subclass of :exc:`RuntimeError`.

.. data:: FAIL_SAFE_OPTIONS

   A frozenset, which holds ``"SEALED"``.  The variable of an option in this
   set is read even if the interpreter was started with :option:`-E` or
   :option:`-I`, because ignoring it would silently run with less protection
   than was asked for.  The other such switch, ``OPHIS_DISABLE_WORKBENCH``, is
   read by the interpreter itself.

The options that the library reads this way are:

.. list-table::
   :header-rows: 1
   :widths: 25 12 63

   * - Variable
     - Kind
     - Meaning
   * - ``OPHIS_BRAIN``
     - string
     - The brain of the :keyword:`posit` expression (see :ref:`ophis-posit`).
   * - ``OPHIS_SEALED``
     - flag
     - Seal the posit engine.  Fail-safe.
   * - ``OPHIS_MODEL``
     - string
     - The path of one model file, in place of the default.
   * - ``OPHIS_MODELS_DIR``
     - string
     - The directory that holds model files (see :ref:`ophis-models`).
   * - ``OPHIS_PERSIST``
     - flag
     - Allow a verified fix to be written to the source.
   * - ``OPHIS_WORKBENCH_WAIT``
     - string
     - ``always`` to keep looking for a tool (see :ref:`ophis-workbench`).
   * - ``OPHIS_WORKBENCH_TIMEOUT``
     - string
     - Seconds that a parked failure waits.
   * - ``OPHIS_WORKBENCH_SOCKET``
     - string
     - The socket of the tool.
   * - ``OPHIS_WORKBENCH_FAILURES``
     - flag
     - Whether enabling the workbench hooks failures.  On by default.
   * - ``OPHIS_WORKBENCH_BREAKPOINT``
     - flag
     - Whether enabling the workbench hooks :func:`breakpoint`.  On by default.

The four startup switches are described in :ref:`using-on-envvars`.

.. currentmodule:: sys

.. data:: _ophis_config

   A read-only structure, set when the interpreter starts, with the boolean
   attributes :attr:`!smart_errors`, :attr:`!live_heal`, :attr:`!workbench` and
   :attr:`!disable_workbench`.  Changing :data:`os.environ` later does not
   change it.  See :ref:`ophis-startup-switches`.


.. _ophis-models:

Models
------

.. module:: ophis.models
   :synopsis: The catalog of models, and where their weights are kept.

The weights of the model are a file of several gigabytes and are not part of
the distribution.  One command, run once per installation, puts them in place
(see :ref:`ophis-cli`).  Nothing downloads implicitly: a model class that
is asked for weights that are not there raises :exc:`ModelNotInstalled`, whose
message names the command.  Nothing in the library uses the network at run
time.

.. class:: CatalogEntry

   A frozen dataclass that describes a model the library can run: :attr:`!name`,
   :attr:`!filename`, :attr:`!url` (pinned to one revision), :attr:`!sha256`
   and :attr:`!size` of the whole file, :attr:`!min_memory` (the bytes of memory
   below which it is not worth trying), :attr:`!n_ctx` (the default context
   size in tokens), :attr:`!prompt_format` and :attr:`!description`.

.. data:: CATALOG

   A dictionary from name to :class:`CatalogEntry`.  It holds one entry,
   ``"gemma-4-12b"``: Gemma-4-12B, instruction tuned, 4-bit quantized
   (``Q4_K_M``), about 7.1 GB, with a context size of 16384 tokens, which needs
   at least 16 GiB of memory.

.. data:: DEFAULT_MODEL

   The name of the default entry, ``"gemma-4-12b"``.

.. function:: models_dir()

   Return the directory that holds the weights, as a :class:`pathlib.Path`.
   The first of these that applies is used:

   1. The ``OPHIS_MODELS_DIR`` option, if it is set and not empty.
   2. :file:`{sys.base_prefix}/share/ophis/models`, which every virtual
      environment made from the installation shares, if it exists or can be
      created.
   3. If the installation is not writable, a directory of the user:
      :file:`~/Library/Application Support/ophis/models`
      on macOS, :file:`%LOCALAPPDATA%\\ophis\\models` on Windows, and
      :file:`$XDG_DATA_HOME/ophis/models` (or
      :file:`~/.local/share/ophis/models`) elsewhere.

.. function:: installed_path(entry)

   Return where the file of *entry* is, or would be, installed.

.. function:: default_model_path()

   Return the path of the file that the model classes use: the ``OPHIS_MODEL``
   option, if set, else the file of the default entry.

.. function:: require_installed(path)

   Return *path* as a :class:`~pathlib.Path`, or raise
   :exc:`ModelNotInstalled` if it is not a file.

.. function:: verify(path, entry, progress=None)

   Raise :exc:`ChecksumError` unless *path* has the size and the SHA-256 of
   *entry*.  *progress*, if given, is called with the number of bytes read and
   the total as they are read.

.. function:: is_verified(entry, path, progress=None)

   Return true if *path* is the file that *entry* describes, by checksum.  A
   note that :func:`record_verified` left next to the file (its name has
   ``.verified`` added) is trusted for as long as the size and the
   modification time of the file are unchanged.  Otherwise the file is hashed.

.. function:: record_verified(entry, path)

   Write that note.

.. function:: sha256_file(path, progress=None)

   Return the SHA-256 of a file as hexadecimal.

.. function:: download(entry, dest_dir, *, progress=None, retries=5, backoff=2.0, timeout=60.0)

   Download *entry* into *dest_dir* and return the path.  This is the one
   function in the library that uses the network, and the only caller in the
   library is the setup command.  The bytes are written to a file with
   ``.part`` added, which a later call resumes.  The finished file is checked
   and only then renamed.  A dropped connection is retried *retries* times,
   with a wait of *backoff* seconds longer each time.

.. function:: total_memory()

   Return the physical memory in bytes, or ``None`` if the platform cannot say.

.. exception:: ModelNotInstalled

   A subclass of :exc:`FileNotFoundError`.

.. exception:: ChecksumError

   A subclass of :exc:`OSError`.

The model classes
^^^^^^^^^^^^^^^^^

A model is any object with the method that a capability needs.  The
:keyword:`posit` brain, live healing and the proposals of rewrites call
``model.chat(messages)``, where *messages* is a list of dictionaries with the
keys ``"role"`` and ``"content"`` (the chat format), and expect a string.  The
explanations of smart errors and the other capabilities that call tools use
:meth:`!step` as well.

.. module:: ophis.harness.model
   :synopsis: The model that serves the whole runtime.

.. class:: GemmaModel(model_path=None, n_ctx=16384)

   Gemma-4-12B, run inside this process by the engine.  *model_path* defaults to
   :func:`ophis.models.default_model_path`.  The weights are loaded by the
   constructor, which raises :exc:`~ophis.models.ModelNotInstalled` if the file
   is not there.  This is the class that :func:`ophis.runtime.get_model` builds.

   .. method:: chat(messages, max_tokens=1024, temperature=0.4)

      Return the reply to a conversation, as a string.

   .. method:: close()

      Free the model.

The class :class:`!ophis.brains.model.LocalModel` has the constructor
``LocalModel(path, n_ctx=8192)`` and the same :meth:`!chat` method, with the
default temperature 0.2.  The class :class:`!ophis.harness.model.ScriptedModel`
takes a list of steps and a ``chat_reply`` and is meant for tests.


.. _ophis-workbench:

The workbench
-------------

.. module:: ophis.workbench
   :synopsis: Let an outside operator answer for a parked process.

The *workbench* lets an operator outside the process, which may be a person or
an agent, answer for a process that is *parked*.  A process parks at a call of
:func:`breakpoint` or at a failing operation that nothing in the program
would catch.  While it is parked its thread waits.  The operator reads the
frames, evaluates expressions in them, replaces functions, and then releases
the process with a value for the failing operation, or lets it continue.

Nothing in the process listens.  The tool that the operator uses (a separate
program) creates a Unix socket.  When the process parks, it connects out to
that socket, says hello, and answers requests, one JSON object per line, until
it is released.  The connection exists only while the process is parked.

The process connects only to a socket whose directory and file belong to its
own user and are not writable by anyone else.  After it has connected, it
checks that the process at the other end belongs to its user as well.  Where
the platform offers no such check, it does not connect.

.. function:: enable(*, breakpoint_hook=None, failures=None)

   Install the workbench's hook for :func:`breakpoint`
   (:func:`sys.breakpointhook`) and its failure handler.  *breakpoint_hook* and
   *failures* default to the flags ``OPHIS_WORKBENCH_BREAKPOINT`` and
   ``OPHIS_WORKBENCH_FAILURES``, both on.  The failure handler is installed
   only if the interpreter has the resolve hook, and runs ahead of a handler
   that was already installed.  Nothing starts listening and no thread is
   created.  A call while the workbench is already enabled changes nothing; if
   it disagrees about the arguments, a line on standard error says so.

   Raises :exc:`WorkbenchDisabled` if the workbench has been ruled out (see
   below).

.. function:: disable()

   Undo :func:`enable`, removing only what it installed.  A process that is
   parked is not released.

.. function:: enabled()

   Return true if :func:`enable` has been called and not undone.

.. function:: breakpointhook(*args, **kwargs)

   The hook that :func:`enable` installs.  It parks the caller of
   :func:`breakpoint` until the operator releases it with ``"continue"``; a
   breakpoint has no timeout.  If no tool is listening, the call behaves as
   :func:`breakpoint` would without the workbench: a previously installed hook
   runs, or else :mod:`pdb` if standard input is a terminal, or else one line on
   standard error is printed and the program goes on.  A call inside an
   operation of the workbench itself does not park.

.. function:: make_handler(*, timeout=None, wait=None, boundary=None)

   Return the failure handler.  It parks only on the main thread; on any other
   thread, it declines.  It does not park a failure that the program would
   catch itself, or that a C caller would swallow (the same test as for live
   healing).  If no tool is listening, the failure is declined at once, so
   that the original exception is raised.  A failure that is not released
   within the timeout is declined (see ``OPHIS_WORKBENCH_TIMEOUT``).

.. function:: current()

   Return the session that is parked now, or ``None``.

.. exception:: WorkbenchDisabled

   A subclass of :exc:`RuntimeError`.  Raised when something would switch the
   workbench on or park the process while it is ruled out.

Switching it on
^^^^^^^^^^^^^^^

Any of these installs the same hooks:

* :option:`-X ophis_workbench <-X>` or :envvar:`OPHIS_WORKBENCH`.  The
  interpreter does this at startup.  The program need not import anything.
* A call of :func:`enable`.
* :program:`python -m ophis.workbench run script.py` (see :ref:`ophis-cli`).

The settings are the options ``OPHIS_WORKBENCH_SOCKET``,
``OPHIS_WORKBENCH_WAIT``, ``OPHIS_WORKBENCH_TIMEOUT``,
``OPHIS_WORKBENCH_FAILURES`` and ``OPHIS_WORKBENCH_BREAKPOINT``, read as
described in :ref:`ophis-runtime`:

* The socket is the value of ``OPHIS_WORKBENCH_SOCKET``, made absolute against
  the current directory, or else :file:`.ophis/workbench.sock` under the
  directory in which the workbench was enabled.  If that path is too long for a
  Unix socket (103 bytes on macOS and the BSDs, 107 elsewhere), the socket is
  :file:`ophis-{uid}/{digest}.sock` under the temporary directory, where
  *digest* is the first 16 hexadecimal digits of the SHA-256 of the absolute
  directory, and under :file:`/tmp` if that is too long as well.  A path that
  is too long and was set explicitly is reported on standard error, and the
  process carries on without parking.
* ``OPHIS_WORKBENCH_WAIT`` is ``connected`` by default: a process whose
  socket has no listener goes on at once.  The value ``always`` makes it
  keep looking for the tool, every quarter of a second, until the timeout for a
  failure and without a limit for a breakpoint.
* ``OPHIS_WORKBENCH_TIMEOUT`` is the number of seconds that a parked failure
  waits, counted from the moment the process begins to park.  The default is
  300.  A value that is not a number means 300.

Ruling it out
^^^^^^^^^^^^^

The workbench can be made impossible to use.  The test is made every time the
process is about to park, and in :func:`enable`.  There are three switches:

* The variable :envvar:`OPHIS_DISABLE_WORKBENCH`.  Unset, empty, or only
  blanks, or ``0``, ``false``, ``no`` or ``off`` (in any case, with blanks
  around it ignored), it does not disable the workbench; any other value does.
  It is honoured even under :option:`-E` and :option:`-I`.
* The option :option:`-X ophis_disable_workbench <-X>`.
* A build made without the workbench (see :option:`--without-ophis-workbench`).
  Importing :mod:`!ophis.workbench` then raises :exc:`ImportError`, whose
  message says that the package is not part of this Python.

The first two are read once, when the interpreter starts, and are kept in
:data:`sys._ophis_config`.  Code in the process cannot undo them by changing
:data:`os.environ`.  They protect against the environment, the command line and
library code that uses the workbench.  They do not protect against arbitrary
code that already runs in the process, which can replace any Python object.
When the workbench is ruled out, :func:`enable` and the parking functions raise
:exc:`WorkbenchDisabled`; a hook that is already installed treats a breakpoint
as an ordinary one and declines failures.

The channel
^^^^^^^^^^^

When the process parks it sends one line, a JSON object::

   {"type": "hello", "protocol": 1, "pid": 4242, "kind": "failure",
    "qualname": "work", "file": "/path/prog.py", "line": 4}

where *kind* is ``"breakpoint"`` or ``"failure"``.  The tool then sends
requests, each a line with an ``id``, an ``op`` and an object ``args``.  The
process answers each with a line that has the same ``id`` and either
``result`` or ``error``::

   {"id": 3, "op": "evaluate", "args": {"frame_index": 0, "expr": "d"}}
   {"id": 3, "result": {"ok": true, "value": "{'a': 1}"}}

Requests are served concurrently, so that ``finish`` can arrive while ``rerun``
is still running.  An operation that cannot be carried out returns an object
with ``"ok": false`` and an ``error``, or the reply has an ``error`` instead
of a ``result``.  The operations are:

``status``
   The kind, the seconds parked, the innermost frame, its current source line,
   and for a failure the operation, its operands and the exception.

``frames``
   The frames from the parked one outward, each with ``index``, ``qualname``,
   ``file`` and ``line``.  Index 0 is the parked frame.

``locals`` (``frame_index=0``)
   The local variables of a frame, as renderings.

``source`` (``qualname=None``, ``frame_index=None``)
   The source of a function.

``evaluate`` (``frame_index``, ``expr``)
   Evaluate an expression in a frame, with its globals and locals.

``swap`` (``qualname``, ``new_source``)
   Replace a function in memory.  The new source must pass the same checks
   that a healing patch passes.

``revert``
   Undo the last ``swap`` of this session.

``rerun`` (``frame_index=0``, ``args=None``)
   Call the function of a frame again with the current values of its
   arguments, optionally overridden by expressions.  The side effects of the
   function happen again; every reply carries a warning that says so.

``persist`` (``qualname``, ``new_source``)
   Write a function to its source file, through the checks and the backups
   described in :ref:`ophis-persist`, with the current directory of the process
   as the root.  The reply has a ``status``: one of the statuses of
   :func:`~ophis.heal.persist_source_fix`, or ``"rejected"`` if the new source
   fails the checks that ``swap`` applies, or ``"skipped"`` if the module is not
   imported or the source cannot be located.  The ``OPHIS_PERSIST`` flag is not
   consulted; nothing is written without an explicit ``persist`` request.

``finish`` (``action``, ``value=None``)
   Release the process.  For a breakpoint, *action* is ``"continue"``.  For a
   failure it is ``"resolve"``, with *value* an expression that is evaluated
   in the parked frame and becomes the result of the failing operation, or
   ``"decline"``, which lets the original exception be raised.  After a
   ``finish`` the process closes the connection.

``evaluate``, ``swap`` and ``finish`` with a value run code in the process.  The
permissions of the socket are the only boundary.  If the tool goes away
while the process is parked, a breakpoint continues and a failure is
declined.  Only one session is open at a time; a second thread that parks
waits for the first.

The workbench uses worker threads only while a session is open.  A child
created by :func:`os.fork` begins unparked.

.. audit-event:: ophis.workbench.connect path

The event is raised before the process connects to the socket at *path*.  If an
audit hook raises an exception, the process does not connect and carries on as
if nobody were listening.

.. audit-event:: ophis.workbench.request op

The event is raised after a request has been read and before it is carried out,
with the name of the operation.  If an audit hook raises an exception, the
request is refused and the reply is an error.


.. _ophis-cli:

Command lines
-------------

Installing the model
^^^^^^^^^^^^^^^^^^^^

.. code-block:: none

   python -m ophis.setup [model] [--list] [--from FILE [--link] [--no-verify]]
                         [--force] [--models-dir DIR]

Install the model weights.  Run it once per Python installation.  With no
argument it downloads the recommended model (``gemma-4-12b``), resumes if it
is interrupted, checks the SHA-256 of the file, and only then puts the file in
:func:`ophis.models.models_dir`.  If the file is there and correct, nothing is
done.

``--list``
   Show the memory of the machine, the models directory, and for each model
   whether it is installed.  An existing file is checked by checksum.

``--from FILE``
   Use a file you already have instead of downloading.  The file is copied and
   checked, unless ``--link`` makes a symbolic link instead, or ``--no-verify``
   skips the checksum.

``--force``
   Install even if the file is already there.

``--models-dir DIR``
   Install in *DIR* instead of the default directory.

The command returns 0 on success.  It returns 1 on a checksum failure, on a
failed download, and when the machine has less memory than the smallest model
needs (it then names the model, so that it can be installed anyway by
naming it).  If the machine has less memory than a model that was asked for
needs, it warns and goes on.


Checking an installation
^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: none

   python -m ophis.doctor [--json] [--verify] [--run]

A read-only health check.  It reports, in this order, ``version``,
``platform``, ``memory``, ``engine``, ``gpu``, ``model``, ``workbench``,
``path`` and ``settings`` (every ``OPHIS_*`` variable that is set), each as
``ok``, ``warn`` or ``fail`` with a detail and, when something is wrong, a
fix.  A missing model, a missing Metal device, less than 16 GiB of memory
and an ``ophis`` that is not on :envvar:`PATH` are warnings; an engine that
cannot be imported or a model file of the wrong size are failures.

``--json``
   Print one object instead of text: ``ok``, ``ophis_version``,
   ``python_version``, ``prefix`` and ``checks``, a list of objects with
   ``name``, ``status``, ``detail`` and ``fix``.

``--verify``
   Also compute the SHA-256 of the model file (it reads about 7 GB).

``--run``
   Also resolve one real ``posit``, which loads the model, and report it as
   a ``posit`` check.  Without this option the model is never loaded.

The command returns 0 when no check failed and 1 otherwise.


Running a script under the workbench
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: none

   python -m ophis.workbench run script.py [args ...]

Enable the workbench and run *script.py* as :mod:`__main__`, with *args* in
:data:`sys.argv`.  The directory of the script is put at the front of
:data:`sys.path`.  If the workbench is ruled out, a line on standard error says
that it is not enabled, and the script runs without it.  Without arguments the
command prints its usage and exits with status 2.


Reviewing persisted fixes
^^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: none

   python -m ophis.heal.review [command] [file] [--root DIR]

Review the fixes that were written to source (see :ref:`ophis-persist`).
*command* is one of:

``list`` (the default)
   List the files under *root* (default :file:`.`) that have a backup, and the
   contents of :file:`.ophis/heals.jsonl`.

``proposals``
   Show the diff of every logged fix whose status is ``proposed``.

``diff`` *file*
   Show the diffs of the heals of a file, newest first.

``revert`` *file*
   Undo the latest heal of a file.

``keep`` *file*
   Accept the heals of a file, by removing its :file:`.brk` backups.


The supervised session
^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: none

   python -m ophis.repl module [--entry NAME] [--brain rule|llm] [--model PATH]

An interactive session that runs the application *module* under supervision.
The commands, which the program lists when it starts, are ``run``, ``stats``,
``why``, ``ask``, ``history``, ``rollback`` and ``quit``.  Unless ``--brain
rule`` is given, the session loads the model into the process.  This page does
not document the supervision API that the session uses.


What this page does not describe
--------------------------------

The package has other modules, which are not documented here: the supervision
of an application with re-running healing (:mod:`!ophis.supervisor` and
:mod:`!ophis.substrate`), the agent harness and its tools and applications
other than those above (:mod:`!ophis.harness`), the renderer of the prompt
format (:mod:`!ophis.gemma`), the rule-based brain, and the helper modules.
The hooks that the interpreter exposes in :mod:`sys` (names that begin with
``_ophis_``) are the registration points that the package itself uses.
