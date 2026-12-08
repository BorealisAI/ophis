# Why the model is inside the runtime

This page holds the design argument behind Ophis. The
[README](../../README.rst) says what Ophis does and shows each tool at work;
this page says why it is built the way it is. Nothing here is a measurement:
it is argued from how the mechanisms work.

A model can already help with a running program from outside it: an agent
reads the logs and the source, or drives a debugger. Ophis asks what changes
when the model is on the inside. It makes three separate choices to find out,
and each can be accepted or refused without the others.

## 1. The interpreter calls out

The runtime harness starts from two points where the interpreter itself calls
out: the `posit` expression, where the program asks, and the resolve hook,
where an operation has failed. The table says what those two points provide.
It compares them with two setups that leave the interpreter unchanged: reading
the logs and the source, and driving a debugger built on CPython's standard
tracing interface, as `pdb` is.

| | Logs and source | A debugger on unchanged CPython | The Ophis hooks |
|---|---|---|---|
| The operands of the operation that failed, including temporaries that no name holds | no | no: it shows named variables, not the value stack | yes |
| Put a value where the failed operation's result would go, and continue in the middle of the expression | no | no: a jump restarts a whole statement and repeats its side effects | yes, at the failures the hook covers |
| Look for a handler on the stack before attempting recovery | no | partly, and only after the exception is raised | yes, before anyone is asked, by a rule of thumb with a known gap (see below) |
| Run code against the live names | no | yes, but the result stays in the debugger | yes, and the result becomes the program's value |
| Cost of the failure hook while nothing fails | none | a callback on lines or calls | one check, on the failing path only |

These come from the hooks and not from the model. The workbench hands the same
things to an operator outside the process, with no model at all.

The known gap: the rule that decides whether a handler will catch a failure
sees that a `try` has an `except` clause, a bare `except:` included, but it
does not compare exception types. A `KeyError` inside a `try` whose only
handler is `except ValueError:` is therefore left alone, although nothing will
catch it. The rule errs on the side of not healing.

Continuing a failed operation with a supplied value is not a new idea. Common
Lisp's condition system lets a handler resume at the point of failure through
a restart such as `use-value`, and Smalltalk has resumable exceptions. What
Ophis tries is who supplies the value.

## 2. The model is local

This experiment requires that a `posit` in a loop, or a hook on every uncaught
failure, work with no network, at no price per call, and with no local
variables (or the secrets among them) sent anywhere. That is a requirement of
the experiment and not a law: a runtime could make the same calls to a
service. It holds for the model that comes with Ophis. A model of your own put
in its place can do otherwise, and so can the program itself. The check on the
code the model writes forbids imports, but it is not a sandbox.

The model's weights are one pinned file with a checksum, so the model a
program meets tomorrow is the one it met today. That fixes the model and not
its answers, which still differ from run to run; replay is the tool for that.
A model that lives beside the program has to be small: this one is a 7.1 GB
file and wants 16 GB of memory.

## 3. The model is in the same process

With the model in the process, what the runtime knows reaches the model
through a function call, and what the runtime gives the model never leaves
the process. A
model in another process on the same machine would keep the data on the
machine too, with a protocol between the two. In the process is the
arrangement tried here; whether it is the best one is open.

## What it costs

The first price is capability. A small model is far less able than the large
ones behind a service, and that limits how useful anything here is today. The
asks the runtime makes are small in form: one value, of a known type, from a
little context. Small in form is not the same as easy. A single number can
take real knowledge to get right, and a wrong value can have the right type.
The bet is that models made more precise, or specialised for asks of this
kind, become good enough for some of them.

Capability is not the only price:

- **Memory.** The model sits beside the program: this one wants 16 GB.
- **Time.** Every ask takes time, and the first one loads the model, which
  takes tens of seconds.
- **One machine, one process.** The model and the program compete for the
  same machine. The engine is native code in the interpreter's own process,
  so a crash in the engine is a crash of the program, and the interpreter is
  tied to that engine.

This page gives no measurements of these.

## Why `posit` is syntax, and not a function

Much of what `posit` does could be a library call. What the syntax adds is
that each `posit` is a place in the source that a tool can find without
running the program, and that the annotation of the assignment is the
contract, with no second declaration. Those places are what sealing switches
off and what replay answers from a record. A library could offer part of this
with a decorator or a naming rule. Whether syntax is worth what it costs is
one of the open questions.
